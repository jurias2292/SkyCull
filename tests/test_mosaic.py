"""Unit and UI tests for FOV-aware multi-panel mosaic clustering and per-panel baselines."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from astropy.io import fits
from PySide6.QtWidgets import QApplication

from skycull.app import bootstrap_services
from skycull.core.analyzer import (
    angular_separation_deg,
    assign_mosaic_panels,
    compute_relative_cloud_scores,
    evaluate_thresholds,
    format_filter_exposure_group,
    format_target_with_panel,
)
from skycull.core.exporter import compute_integration_stats, format_session_summary, format_social_summary
from skycull.core.fits_parser import (
    compute_fov_deg,
    parse_dec_deg,
    parse_fits_header,
    parse_ra_deg,
)
from skycull.core.models import FrameRecord, ThresholdConfig
from skycull.db.database import Database
from skycull.db.schema import CURRENT_SCHEMA_VERSION
from skycull.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_parse_radec_fov_and_header_fallbacks(tmp_path: Path) -> None:
    """Verify decimal RA/DEC, sexagesimal OBJCTRA/OBJCTDEC, CRVAL1/CRVAL2 fallback, and FOV math."""
    assert parse_ra_deg(10.6847) == pytest.approx(10.6847)
    assert parse_ra_deg("00 42 44.33") == pytest.approx((42 / 60 + 44.33 / 3600) * 15.0, abs=1e-4)
    assert parse_dec_deg("+41 16 09.0") == pytest.approx(41.0 + 16 / 60 + 9 / 3600, abs=1e-4)
    assert parse_dec_deg("-05:23:28") == pytest.approx(-(5.0 + 23 / 60 + 28 / 3600), abs=1e-4)

    # Seestar S50 Pro style decimal RA/DEC + FOV from FOCALLEN, XPIXSZ/YPIXSZ, NAXIS1/NAXIS2
    p1 = tmp_path / "Light_M 31_20.0s_LP_20261227-200100.fit"
    hdu1 = fits.PrimaryHDU(np.zeros((1920, 1080), dtype=np.uint16))
    hdu1.header["OBJECT"] = "M 31"
    hdu1.header["IMAGETYP"] = "Light"
    hdu1.header["RA"] = 10.6847
    hdu1.header["DEC"] = 41.2687
    hdu1.header["FOCALLEN"] = 250.0
    hdu1.header["XPIXSZ"] = 2.9
    hdu1.header["YPIXSZ"] = 2.9
    hdu1.writeto(p1, overwrite=True)

    hdr1 = parse_fits_header(p1)
    assert hdr1.ra_deg == pytest.approx(10.6847)
    assert hdr1.dec_deg == pytest.approx(41.2687)
    assert hdr1.fov_w_deg == pytest.approx(0.7178, abs=0.01)
    assert hdr1.fov_h_deg == pytest.approx(1.2760, abs=0.01)

    # OBJCTRA/OBJCTDEC sexagesimal fallback
    p2 = tmp_path / "Light_M31_objct.fit"
    hdu2 = fits.PrimaryHDU(np.zeros((64, 64), dtype=np.uint16))
    hdu2.header["OBJECT"] = "M 31"
    hdu2.header["OBJCTRA"] = "00 42 44.33"
    hdu2.header["OBJCTDEC"] = "+41 16 09.0"
    hdu2.writeto(p2, overwrite=True)
    hdr2 = parse_fits_header(p2)
    assert hdr2.ra_deg == pytest.approx(10.6847, abs=0.005)
    assert hdr2.dec_deg == pytest.approx(41.2692, abs=0.005)

    # CRVAL1/CRVAL2 fallback
    p3 = tmp_path / "Light_M31_wcs.fit"
    hdu3 = fits.PrimaryHDU(np.zeros((64, 64), dtype=np.uint16))
    hdu3.header["OBJECT"] = "M 31"
    hdu3.header["CRVAL1"] = 11.45
    hdu3.header["CRVAL2"] = 41.80
    hdu3.writeto(p3, overwrite=True)
    hdr3 = parse_fits_header(p3)
    assert hdr3.ra_deg == pytest.approx(11.45)
    assert hdr3.dec_deg == pytest.approx(41.80)

    # Exact spherical separation across RA 0/360 boundary
    assert angular_separation_deg(359.95, 10.0, 0.05, 10.0) == pytest.approx(
        0.1 * np.cos(np.radians(10.0)), abs=1e-4
    )
    assert compute_fov_deg(1080, 1920, 2.9, 2.9, 250.0)[0] == pytest.approx(0.7178, abs=0.01)


def test_seestar_m31_mosaic_clustering_and_independent_per_panel_baselines() -> None:
    """Seestar M31 2-panel mosaic (all OBJECT='M 31') clusters by RA/DEC and evaluates each panel independently."""
    frames: list[FrameRecord] = []

    # Panel 1: Bright M31 Galactic Core (median ~2200 ADU, bg_peak_sigma ~4.6, ~360 stars)
    # 6 good core frames with realistic ~0.015° dithering + 1 clouded/obstructed core frame
    for i in range(6):
        frames.append(
            FrameRecord(
                id=i + 1,
                file_path=f"/m31/Light_M 31_20.0s_LP_20261227-200{i}00.fit",
                file_name=f"Light_M 31_20.0s_LP_20261227-200{i}00.fit",
                frame_type="LIGHT",
                target_name="M 31",
                filter_name="LP",
                exposure_s=20.0,
                date_obs=f"2026-12-27T20:0{i}:00",
                ra_deg=10.684 + (i % 3) * 0.008,
                dec_deg=41.268 + (i // 3) * 0.008,
                fov_w_deg=0.72,
                fov_h_deg=1.28,
                star_count=355 + i * 3,
                median_adu=2180.0 + i * 12.0,
                bg_rms=32.0,
                bg_spatial_std=40.0,
                bg_peak_sigma=4.6 + (i % 2) * 0.15,
                fwhm_px=2.9,
                eccentricity=0.36,
            )
        )
    bad_core = FrameRecord(
        id=7,
        file_path="/m31/Light_M 31_20.0s_LP_20261227-200900.fit",
        file_name="Light_M 31_20.0s_LP_20261227-200900.fit",
        frame_type="LIGHT",
        target_name="M 31",
        filter_name="LP",
        exposure_s=20.0,
        date_obs="2026-12-27T20:09:00",
        ra_deg=10.685,
        dec_deg=41.269,
        fov_w_deg=0.72,
        fov_h_deg=1.28,
        star_count=120,
        median_adu=3400.0,
        bg_rms=55.0,
        bg_spatial_std=95.0,
        bg_peak_sigma=8.8,  # +4.2σ above Panel 1 baseline!
        fwhm_px=3.1,
        eccentricity=0.38,
    )
    frames.append(bad_core)

    # Panel 2: Faint M31 Outer Disk (median ~860 ADU, bg_peak_sigma ~1.1, ~180 stars)
    # 6 good outer-disk frames ~0.75° away from core + 1 obstructed outer-disk frame
    for i in range(6):
        frames.append(
            FrameRecord(
                id=10 + i,
                file_path=f"/m31/Light_M 31_20.0s_LP_20261227-210{i}00.fit",
                file_name=f"Light_M 31_20.0s_LP_20261227-210{i}00.fit",
                frame_type="LIGHT",
                target_name="M 31",
                filter_name="LP",
                exposure_s=20.0,
                date_obs=f"2026-12-27T21:0{i}:00",
                ra_deg=11.450 + (i % 3) * 0.008,
                dec_deg=41.800 + (i // 3) * 0.008,
                fov_w_deg=0.72,
                fov_h_deg=1.28,
                star_count=178 + i * 2,
                median_adu=850.0 + i * 8.0,
                bg_rms=16.0,
                bg_spatial_std=10.0,
                bg_peak_sigma=1.1 + (i % 2) * 0.1,
                fwhm_px=2.8,
                eccentricity=0.34,
            )
        )
    bad_outer = FrameRecord(
        id=17,
        file_path="/m31/Light_M 31_20.0s_LP_20261227-210900.fit",
        file_name="Light_M 31_20.0s_LP_20261227-210900.fit",
        frame_type="LIGHT",
        target_name="M 31",
        filter_name="LP",
        exposure_s=20.0,
        date_obs="2026-12-27T21:09:00",
        ra_deg=11.452,
        dec_deg=41.802,
        fov_w_deg=0.72,
        fov_h_deg=1.28,
        star_count=175,
        median_adu=875.0,
        bg_rms=17.0,
        bg_spatial_std=25.0,
        bg_peak_sigma=4.1,  # +3.0σ above Panel 2 baseline (even though < Panel 1's 4.6σ!)
        fwhm_px=2.9,
        eccentricity=0.35,
    )
    frames.append(bad_outer)

    compute_relative_cloud_scores(frames)
    eff = evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))

    # Exactly 2 panels detected cleanly
    assert all(f.mosaic_panel == "Panel 1" for f in frames[:7])
    assert all(f.mosaic_panel == "Panel 2" for f in frames[7:])
    assert format_target_with_panel(frames[0]) == "M 31 — Panel 1"
    assert format_target_with_panel(frames[7]) == "M 31 — Panel 2"
    assert "Panel 1 · LP 20s" in eff.group_thresholds
    assert "Panel 2 · LP 20s" in eff.group_thresholds

    # Per-panel independent baselines:
    # - All 6 good bright core frames ACCEPTED (not flagged against darker outer disk!)
    # - All 6 good outer disk frames ACCEPTED (not flagged for fewer stars than bright core!)
    # - Both bad frames REJECTED against their own panel's baseline!
    assert all(f.status == "ACCEPTED" for f in frames[:6])
    assert bad_core.status == "REJECTED"
    assert all(f.status == "ACCEPTED" for f in frames[7:13])
    assert bad_outer.status == "REJECTED"
    assert any("obstruction" in r.lower() for r in bad_outer.reject_reasons)


def test_single_panel_has_no_panel_label_and_fallback_tags_only_when_coords_absent() -> None:
    """Single-panel target stays clean (no 'Panel 1'); fallback tags work only without RA/DEC."""
    # 1. Single-panel target crossing RA 0°/360° boundary stays 1 panel (empty mosaic_panel)
    single = [
        FrameRecord(
            id=i,
            file_name=f"Light_NGC7822_{i}.fit",
            target_name="NGC 7822",
            filter_name="LP",
            exposure_s=30.0,
            ra_deg=359.98 if i % 2 == 0 else 0.01,
            dec_deg=67.15,
            fov_w_deg=1.5,
            fov_h_deg=2.5,
            star_count=300,
            median_adu=1000.0,
            bg_rms=15.0,
            status="ACCEPTED",
        )
        for i in range(4)
    ]
    assert assign_mosaic_panels(single) == {}
    assert all(f.mosaic_panel == "" for f in single)
    assert format_target_with_panel(single[0]) == "NGC 7822"
    assert format_filter_exposure_group(single[0]) == "LP 30s"

    stats_single = compute_integration_stats(single)
    assert stats_single.per_panel == []
    assert "Panel" not in format_session_summary(single)

    # 2. Fallback to filename/folder tags ONLY when coordinates are absent
    no_coords = [
        FrameRecord(
            id=1,
            file_path="/data/M31/Panel_1/sub_01.fit",
            file_name="sub_01.fit",
            target_name="M 31",
            filter_name="L",
            exposure_s=60.0,
        ),
        FrameRecord(
            id=2,
            file_path="/data/M31/Panel_2/sub_02.fit",
            file_name="sub_02.fit",
            target_name="M 31",
            filter_name="L",
            exposure_s=60.0,
        ),
        FrameRecord(
            id=3,
            file_path="/data/M31/M31_P2_03.fit",
            file_name="M31_P2_03.fit",
            target_name="M 31",
            filter_name="L",
            exposure_s=60.0,
        ),
    ]
    detected = assign_mosaic_panels(no_coords)
    assert detected == {"M 31": 2}
    assert no_coords[0].mosaic_panel == "Panel 1"
    assert no_coords[1].mosaic_panel == "Panel 2"
    assert no_coords[2].mosaic_panel == "Panel 2"

    # 3. Coordinates take priority over folder/filename tags: if all frames have same RA/DEC, stay 1 panel!
    coords_override = [
        FrameRecord(
            id=1,
            file_path="/data/M31/Panel_1/sub_01.fit",
            file_name="sub_01.fit",
            target_name="M 31",
            ra_deg=10.68,
            dec_deg=41.27,
        ),
        FrameRecord(
            id=2,
            file_path="/data/M31/Panel_2/sub_02.fit",
            file_name="sub_02.fit",
            target_name="M 31",
            ra_deg=10.69,
            dec_deg=41.28,
        ),
    ]
    assert assign_mosaic_panels(coords_override) == {}
    assert all(f.mosaic_panel == "" for f in coords_override)


def test_mosaic_ui_carousel_filter_summary_and_sqlite_v8_roundtrip(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Multi-panel mosaic displays cleanly in inspector, filmstrip filter, summary, and SQLite v8."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    assert db.get_schema_version() == CURRENT_SCHEMA_VERSION == 11

    session = db.create_session(name="M 31 Mosaic", target_name="M 31")
    night_id = db.upsert_session_night(session.id, "2026-12-27")  # type: ignore[arg-type]

    frames = [
        FrameRecord(
            session_id=session.id,
            night_id=night_id,
            file_path=str(tmp_path / f"M31_core_{i}.fit"),
            file_name=f"M31_core_{i}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=20.0,
            obs_night="2026-12-27",
            date_obs=f"2026-12-27T20:0{i}:00",
            ra_deg=10.684,
            dec_deg=41.268,
            fov_w_deg=0.72,
            fov_h_deg=1.28,
            star_count=350,
            median_adu=2100.0,
            bg_rms=30.0,
            status="ACCEPTED",
        )
        for i in range(2)
    ] + [
        FrameRecord(
            session_id=session.id,
            night_id=night_id,
            file_path=str(tmp_path / f"M31_outer_{i}.fit"),
            file_name=f"M31_outer_{i}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=20.0,
            obs_night="2026-12-27",
            date_obs=f"2026-12-27T21:0{i}:00",
            ra_deg=11.450,
            dec_deg=41.800,
            fov_w_deg=0.72,
            fov_h_deg=1.28,
            star_count=180,
            median_adu=860.0,
            bg_rms=15.0,
            status="ACCEPTED",
        )
        for i in range(2)
    ]

    compute_relative_cloud_scores(frames)
    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))
    db.upsert_frames(frames)

    reloaded = db.list_frames(session.id)  # type: ignore[arg-type]
    assert [f.mosaic_panel for f in reloaded] == ["Panel 1", "Panel 1", "Panel 2", "Panel 2"]
    assert reloaded[0].ra_deg == pytest.approx(10.684)
    assert reloaded[0].fov_w_deg == pytest.approx(0.72)

    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.load_frames(reloaded)

    # Inspector displays "M 31 — Panel 1"
    assert window.center_panel._metric_labels["target"].text() == "M 31 — Panel 1"
    # Carousel panel filter is visible and filters cleanly to Panel 2 only
    assert window.filmstrip_panel.panel_filter_combo.isHidden() is False
    assert len(window.filmstrip_panel._cards) == 4
    first_card = next(iter(window.filmstrip_panel._cards.values()))
    assert first_card.panel_badge.isHidden() is False
    assert first_card.panel_badge.text() == "Panel 1"

    idx_p2 = window.filmstrip_panel.panel_filter_combo.findText("M 31 — Panel 2")
    assert idx_p2 > 0
    window.filmstrip_panel.panel_filter_combo.setCurrentIndex(idx_p2)
    assert len(window.filmstrip_panel._cards) == 2

    # Session summaries list both panels cleanly
    summary_txt = format_session_summary(reloaded)
    assert "Integration by Mosaic Panel:" in summary_txt
    assert "M 31 — Panel 1:" in summary_txt
    assert "M 31 — Panel 2:" in summary_txt
    social_txt = format_social_summary(reloaded)
    assert "M 31 — Panel 1" in social_txt and "M 31 — Panel 2" in social_txt
    window.close()


def test_multi_night_eqmode0_mosaic_avoids_over_splitting() -> None:
    """Multi-night Seestar EQMODE=0 mosaic with dithers & re-center scatter stays in 2 stable panels."""
    rng = np.random.default_rng(42)
    frames: list[FrameRecord] = []
    fid = 1

    # 3 nights x 2 real mosaic panels (45 frames per panel per night = 270 frames)
    # with realistic ±0.12° cross-night re-center + dithering variation, plus 3 stray slew frames
    panel_centers = [(10.68, 41.27), (11.55, 41.85)]
    nights = ["2026-12-24", "2026-12-25", "2026-12-26"]
    for n_idx, night in enumerate(nights):
        night_shift_ra = (n_idx - 1) * 0.08
        night_shift_dec = (n_idx - 1) * 0.06
        for p_idx, (base_ra, base_dec) in enumerate(panel_centers):
            for k in range(30):
                frames.append(
                    FrameRecord(
                        id=fid,
                        file_name=f"Light_M 31_20.0s_LP_{night}_{p_idx}_{k:03d}.fit",
                        frame_type="LIGHT",
                        target_name="M 31",
                        filter_name="LP",
                        exposure_s=20.0,
                        obs_night=night,
                        date_obs=f"{night}T2{p_idx}:{k:02d}:00",
                        ra_deg=base_ra + night_shift_ra + float(rng.uniform(-0.07, 0.07)),
                        dec_deg=base_dec + night_shift_dec + float(rng.uniform(-0.06, 0.06)),
                        fov_w_deg=0.72,
                        fov_h_deg=1.28,
                        star_count=320 if p_idx == 0 else 190,
                        median_adu=2100.0 if p_idx == 0 else 900.0,
                        bg_rms=28.0 if p_idx == 0 else 15.0,
                    )
                )
                fid += 1

    # Add 2 stray intermediate slew/re-center frames between panels
    for s_idx in range(2):
        frames.append(
            FrameRecord(
                id=fid,
                file_name=f"Light_M 31_stray_{s_idx}.fit",
                frame_type="LIGHT",
                target_name="M 31",
                filter_name="LP",
                exposure_s=20.0,
                obs_night="2026-12-25",
                date_obs=f"2026-12-25T23:5{s_idx}:00",
                ra_deg=11.00 + s_idx * 0.02,
                dec_deg=41.50,
                fov_w_deg=0.72,
                fov_h_deg=1.28,
                star_count=260,
                median_adu=1500.0,
                bg_rms=22.0,
            )
        )
        fid += 1

    detected = assign_mosaic_panels(frames)
    assert detected == {"M 31": 2}
    panels = {f.mosaic_panel for f in frames}
    assert panels == {"Panel 1", "Panel 2"}


def test_per_night_drift_trendline_tolerates_moonrise_and_flags_cloud_spikes() -> None:
    """Per-night clear-sky trendline keeps smooth moonrise/dome drift accepted while catching clouds."""
    frames: list[FrameRecord] = []
    fid = 1

    # Night 1: sky median smoothly rises 800 -> 1500 ADU (moonrise), frame #10 has sudden cloud spike
    for i in range(20):
        med = 800.0 + i * 36.0
        rms = 14.0 + i * 0.4
        stars = 360 - i * 2  # gentle altitude extinction
        if i == 10:
            med += 750.0
            rms += 22.0
            stars = 140
        frames.append(
            FrameRecord(
                id=fid,
                file_name=f"Light_M31_N1_{i:02d}.fit",
                frame_type="LIGHT",
                target_name="M 31",
                filter_name="LP",
                exposure_s=20.0,
                obs_night="2026-12-24",
                date_obs=f"2026-12-24T21:{i:02d}:00",
                star_count=stars,
                median_adu=med,
                bg_rms=rms,
                bg_peak_sigma=1.2,
                fwhm_px=2.8,
                eccentricity=0.35,
            )
        )
        fid += 1

    # Night 2: higher overall light-pollution baseline (1700 -> 2150 ADU), frame #12 has cloud spike
    for i in range(20):
        med = 1700.0 + i * 24.0
        rms = 24.0 + i * 0.3
        stars = 320 - i
        if i == 12:
            med += 900.0
            rms += 26.0
            stars = 110
        frames.append(
            FrameRecord(
                id=fid,
                file_name=f"Light_M31_N2_{i:02d}.fit",
                frame_type="LIGHT",
                target_name="M 31",
                filter_name="LP",
                exposure_s=20.0,
                obs_night="2026-12-25",
                date_obs=f"2026-12-25T21:{i:02d}:00",
                star_count=stars,
                median_adu=med,
                bg_rms=rms,
                bg_peak_sigma=1.2,
                fwhm_px=2.8,
                eccentricity=0.35,
            )
        )
        fid += 1

    cfg = ThresholdConfig(auto_mode=True, drift_compensation=True, sigma_multiplier=2.5)
    compute_relative_cloud_scores(frames, drift_compensation=True)
    evaluate_thresholds(frames, cfg)

    # Both sudden cloud spikes MUST be rejected
    assert frames[10].status == "REJECTED"
    assert frames[32].status == "REJECTED"

    # Smooth moonrise & multi-night baseline frames must remain accepted with low cloud scores
    clean_frames = [f for idx, f in enumerate(frames) if idx not in (10, 32)]
    assert all(f.status == "ACCEPTED" for f in clean_frames)
    assert max(f.faint_cloud_score or 0.0 for f in clean_frames) < 0.8


def test_satellite_trail_detector_and_optional_unchecked_toggle(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Trail detector catches straight streaks, ignores galaxy cores/stars, and only rejects when checked."""
    from skycull.core.analyzer import detect_satellite_trail

    rng = np.random.default_rng(7)
    h, w = 256, 256
    bg_rms = 12.0

    # 1. Clean starry field + bright extended M31-like galaxy core -> NO false positive
    clean = rng.normal(0.0, bg_rms, size=(h, w)).astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    clean += 900.0 * np.exp(-((xx - 128) ** 2 / (2 * 24.0 ** 2) + (yy - 128) ** 2 / (2 * 14.0 ** 2)))
    for sx, sy in [(30, 40), (80, 200), (210, 50), (190, 210), (50, 120), (220, 140)]:
        clean += 600.0 * np.exp(-((xx - sx) ** 2 + (yy - sy) ** 2) / (2 * 1.5 ** 2))
    assert detect_satellite_trail(clean, bg_rms) is False

    # 2. Same field WITH a thin straight diagonal satellite trail -> DETECTED
    trailed = clean.copy()
    for t in range(30, 225):
        tx = t
        ty = int(round(40 + 0.65 * (t - 30)))
        if 1 <= ty < h - 1:
            trailed[ty, tx] += 180.0
            trailed[ty - 1, tx] += 60.0
    assert detect_satellite_trail(trailed, bg_rms) is True

    # 3. UI & threshold toggle behavior: unchecked by default -> trailed frame stays ACCEPTED with NO banner
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    assert window.left_panel.reject_satellites_chk.isChecked() is False
    assert "pixel-rejection stacking" in window.left_panel.reject_satellites_chk.toolTip().lower()

    frames = [
        FrameRecord(
            id=i,
            file_name=f"Light_M31_{i}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=20.0,
            star_count=300,
            median_adu=1000.0,
            bg_rms=15.0,
            fwhm_px=2.8,
            eccentricity=0.35,
            has_satellite_trail=(i == 2),
            status="ACCEPTED",
        )
        for i in range(1, 5)
    ]
    window.load_frames(frames)
    window._on_thresholds_changed(window.left_panel.current_thresholds())

    # Unchecked: trailed frame #2 stays ACCEPTED and has NO yellow carousel banner
    assert window._frames_by_id[2].status == "ACCEPTED"
    assert window.filmstrip_panel._cards[2].reason_badge.isHidden() is True
    assert window.filmstrip_panel._cards[2].elongated_badge.isHidden() is True

    # Checked: trailed frame #2 becomes REJECTED with yellow "Satellite Trail" banner
    window.left_panel.reject_satellites_chk.setChecked(True)
    assert window._frames_by_id[2].status == "REJECTED"
    assert window.filmstrip_panel._cards[2].reason_badge.isHidden() is False
    assert window.filmstrip_panel._cards[2].reason_badge.text() == "Satellite Trail"

    # Unchecking clears the yellow carousel banner immediately (no stale warning badges)
    window.left_panel.reject_satellites_chk.setChecked(False)
    assert window._frames_by_id[2].status == "ACCEPTED"
    assert window.filmstrip_panel._cards[2].reason_badge.isHidden() is True
    assert window.filmstrip_panel._cards[2].elongated_badge.isHidden() is True
    window.close()


def test_native_windows_multi_folder_picker_and_multi_folder_drag_and_drop(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify native OS folder dialogs (zero DontUseNativeDialog) and multi-folder drag-and-drop."""
    import sys

    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    from skycull.ui.panels.left_intake import StagingQueueWidget
    from skycull.utils import native_dialogs

    # 1. Confirm DontUseNativeDialog is never used in intake, export, or native_dialogs
    root = Path(__file__).resolve().parents[1]
    for rel in (
        "skycull/ui/panels/left_intake.py",
        "skycull/ui/panels/right_export.py",
        "skycull/utils/native_dialogs.py",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "QFileDialog.Option.DontUseNativeDialog" not in text
        assert "Option.DontUseNativeDialog" not in text

    # 2. On Windows, verify COM IFileOpenDialog initializes with PICKFOLDERS | ALLOWMULTISELECT
    if sys.platform == "win32":
        import ctypes

        dlg_ptr, should_uninit = native_dialogs._create_windows_file_open_dialog(
            "Select Folders", str(tmp_path)
        )
        assert dlg_ptr.value
        try:
            opts = ctypes.c_uint32(0)
            hr = native_dialogs._vtable_call(
                dlg_ptr,
                10,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_uint32)],
                ctypes.byref(opts),
            )
            assert hr >= 0
            assert opts.value & native_dialogs._FOS_PICKFOLDERS
            assert opts.value & native_dialogs._FOS_ALLOWMULTISELECT
        finally:
            native_dialogs._com_release(dlg_ptr)
            if should_uninit:
                ctypes.windll.ole32.CoUninitialize()

    # 3. Simulate drag-and-drop of 2 nested folders + 1 standalone .xisf file + 1 duplicate
    dir_a = tmp_path / "Night1"
    dir_b = tmp_path / "Night2" / "Sub"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    f1 = dir_a / "a1.fit"
    f2 = dir_a / "a2.fits"
    f3 = dir_b / "b1.fit"
    f4 = tmp_path / "extra.xisf"
    for p in (f1, f2, f3, f4):
        p.write_bytes(b"stub")

    queue = StagingQueueWidget(kind_label="Lights", compact=False)
    mime = QMimeData()
    mime.setUrls([
        QUrl.fromLocalFile(str(dir_a)),
        QUrl.fromLocalFile(str(tmp_path / "Night2")),
        QUrl.fromLocalFile(str(f4)),
        QUrl.fromLocalFile(str(f1)),  # duplicate of file already inside dir_a
    ])
    drop_evt = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    queue.dropEvent(drop_evt)
    assert drop_evt.isAccepted() is True
    assert queue.file_count() == 4
    staged = set(queue.staged_file_paths())
    assert staged == {str(p.resolve()) for p in (f1, f2, f3, f4)}


def test_session_saver_persists_appends_and_reloads_all_sources_and_migrates_v11(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Multi-source sessions save all attached Light/Cal sources, append cleanly, and restore every source on reload."""
    import sqlite3

    from PySide6.QtCore import QEventLoop, QTimer

    # Helper to create synthetic FITS frames with realistic stars
    def _write_light(path: Path, target: str, obs_date: str) -> None:
        rng = np.random.default_rng(abs(hash(path.name)) % (2**32))
        img = rng.normal(1000.0, 12.0, size=(128, 128)).astype(np.float32)
        yy, xx = np.mgrid[0:128, 0:128]
        for sx, sy in [(25, 25), (60, 40), (95, 30), (35, 90), (85, 85), (64, 70)]:
            img += 1200.0 * np.exp(-((xx - sx) ** 2 + (yy - sy) ** 2) / (2 * 1.4**2))
        hdu = fits.PrimaryHDU(np.clip(img, 0, 65535).astype(np.uint16))
        hdu.header["OBJECT"] = target
        hdu.header["IMAGETYP"] = "Light"
        hdu.header["FILTER"] = "LP"
        hdu.header["EXPTIME"] = 30.0
        hdu.header["DATE-OBS"] = obs_date
        hdu.writeto(path, overwrite=True)

    def _write_flat(path: Path) -> None:
        hdu = fits.PrimaryHDU(np.full((64, 64), 20000, dtype=np.uint16))
        hdu.header["IMAGETYP"] = "Flat"
        hdu.header["FILTER"] = "LP"
        hdu.header["EXPTIME"] = 1.0
        hdu.header["DATE-OBS"] = "2026-12-25T23:00:00"
        hdu.writeto(path, overwrite=True)

    night1 = tmp_path / "Night_1"
    night2 = tmp_path / "Night_2"
    night3 = tmp_path / "Night_3"
    flats_dir = tmp_path / "Flats_LP"
    for d in (night1, night2, night3, flats_dir):
        d.mkdir(parents=True)

    _write_light(night1 / "Light_M31_n1_01.fit", "M 31", "2026-12-24T22:00:00")
    _write_light(night2 / "Light_M31_n2_01.fit", "M 31", "2026-12-25T22:00:00")
    _write_light(night3 / "Light_M31_n3_01.fit", "M 31", "2026-12-26T22:00:00")
    _write_flat(flats_dir / "Flat_LP_01.fit")

    paths, db, store = bootstrap_services(base_dir=tmp_path / "app_data")
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True

    def _wait_worker() -> None:
        loop = QEventLoop()
        assert window._worker is not None
        window._worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()

    # 1. Stage 2 Light folders + 1 Flats folder and scan
    window.left_panel.add_origin_paths([night1, night2])
    window.left_panel.add_calibration_paths("FLAT", [flats_dir])
    window._on_scan_requested()
    _wait_worker()

    assert window._active_session is not None and window._active_session.id is not None
    sid = window._active_session.id
    saved = db.get_session(sid)
    assert saved is not None
    assert saved.source_paths == [str(night1.resolve()), str(night2.resolve())]
    assert saved.calibration_sources == {"FLAT": [str(flats_dir.resolve())]}
    assert len(db.list_frames(sid)) == 3  # 2 lights + 1 flat

    # 2. Append a 3rd Light folder to the active session
    window.left_panel.clear_lights_origin()
    window.left_panel.add_origin_paths([night3])
    window.left_panel.append_session_chk.setChecked(True)
    window._on_scan_requested()
    _wait_worker()

    saved_after = db.get_session(sid)
    assert saved_after is not None
    assert saved_after.source_paths == [
        str(night1.resolve()),
        str(night2.resolve()),
        str(night3.resolve()),
    ]
    assert saved_after.calibration_sources == {"FLAT": [str(flats_dir.resolve())]}
    assert len(db.list_frames(sid)) == 4  # 3 lights + 1 flat
    # Staging queue immediately reflects all 3 attached folders after append
    assert window.left_panel.staged_light_source_paths() == [
        str(night1.resolve()),
        str(night2.resolve()),
        str(night3.resolve()),
    ]

    # 3. Reset UI and reload saved session -> ALL 3 Light folders + Flats folder restored!
    window.reset_session()
    assert window.left_panel.staged_light_source_paths() == []
    assert window.load_saved_session(sid) is True
    assert window.left_panel.staged_light_source_paths() == [
        str(night1.resolve()),
        str(night2.resolve()),
        str(night3.resolve()),
    ]
    assert window.left_panel.staged_calibration_source_paths() == {
        "FLAT": [str(flats_dir.resolve())]
    }
    assert len(window._frames) == 4
    window.close()

    # 4. Verify v10 -> v11 additive migration backfills sources_json from origin_dir + session_nights
    legacy_db_path = tmp_path / "legacy_v10.db"
    conn = sqlite3.connect(legacy_db_path)
    conn.execute("PRAGMA user_version = 10")
    conn.execute(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            target_name TEXT DEFAULT '',
            origin_dir TEXT DEFAULT '',
            destination_dir TEXT DEFAULT '',
            equipment_profile TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE session_nights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            obs_date TEXT NOT NULL,
            source_dir TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        "INSERT INTO sessions (id, name, origin_dir, created_at, updated_at) VALUES (1, 'Old M31', ?, '2026-12-24', '2026-12-25')",
        (str(night1),),
    )
    conn.execute(
        "INSERT INTO session_nights (session_id, obs_date, source_dir) VALUES (1, '2026-12-24', ?)",
        (str(night1),),
    )
    conn.execute(
        "INSERT INTO session_nights (session_id, obs_date, source_dir) VALUES (1, '2026-12-25', ?)",
        (str(night2),),
    )
    conn.commit()
    conn.close()

    migrated_db = Database(legacy_db_path)
    assert migrated_db.initialize() == 11
    migrated_session = migrated_db.get_session(1)
    assert migrated_session is not None
    assert migrated_session.source_paths == [str(night1), str(night2)]
