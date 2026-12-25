"""Unit tests for SEP analysis, faint-cloud scoring, and Auto vs. Manual threshold evaluation."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from astropy.io import fits

from skycull.core.analyzer import (
    analyze_fits_file,
    compute_relative_cloud_scores,
    evaluate_thresholds,
)
from skycull.core.fits_parser import discover_fits_files
from skycull.core.models import ThresholdConfig

TEST_SAMPLES_DIR = Path(__file__).resolve().parents[1] / "test_samples"


def _analyze_seestar_batch():
    files = [
        p for p in discover_fits_files([TEST_SAMPLES_DIR]) if "SH2-273" in p.name
    ]
    frames = []
    for path in files:
        record, _raw = analyze_fits_file(path)
        frames.append(record)
    compute_relative_cloud_scores(frames)
    return frames


def test_seestar_samples_separate_good_medium_and_heavy_clouds() -> None:
    frames = _analyze_seestar_batch()
    assert len(frames) >= 10
    assert all(f.frame_type == "LIGHT" for f in frames)
    assert all(f.obs_night == "2026-12-22" for f in frames)

    by_name = {f.file_name: f for f in frames}

    # Good clear frames (~21:42–21:47): high star count, low median, very low cloud score
    good_names = [
        "Light_SH2-273_60.0s_LP_20261222-214227.fit",
        "Light_SH2-273_60.0s_LP_20261222-214556.fit",
        "Light_SH2-273_60.0s_LP_20261222-214657.fit",
        "Light_SH2-273_60.0s_LP_20261222-214758.fit",
    ]
    # Medium partial-cloud frames
    medium_names = [
        "Light_SH2-273_60.0s_LP_20261222-231038.fit",
        "Light_SH2-273_60.0s_LP_20261222-230205.fit",
        "Light_SH2-273_60.0s_LP_20261222-230421.fit",
        "Light_SH2-273_60.0s_LP_20261222-230522.fit",
    ]
    # Heavy cloud frames
    bad_names = [
        "Light_SH2-273_60.0s_LP_20261222-230723.fit",
        "Light_SH2-273_60.0s_LP_20261222-231858.fit",
    ]

    max_good_cloud = max(by_name[n].faint_cloud_score for n in good_names)
    min_med_cloud = min(by_name[n].faint_cloud_score for n in medium_names)
    max_med_cloud = max(by_name[n].faint_cloud_score for n in medium_names)
    min_bad_cloud = min(by_name[n].faint_cloud_score for n in bad_names)

    # Strict separation: good < medium < bad
    assert max_good_cloud < 0.8
    assert min_med_cloud > 1.2
    assert max_med_cloud < min_bad_cloud
    assert min_bad_cloud > 8.0

    # Verify FWHM, HFR, and eccentricity are populated and physically sane on good frames
    for name in good_names:
        frame = by_name[name]
        assert frame.star_count is not None and frame.star_count > 700
        assert frame.fwhm_px is not None and 2.0 < frame.fwhm_px < 6.0
        assert frame.hfr_px is not None and 1.0 < frame.hfr_px < 4.0
        assert frame.eccentricity is not None and 0.0 <= frame.eccentricity <= 1.0


def test_auto_and_manual_threshold_flagging_on_seestar_samples() -> None:
    frames = _analyze_seestar_batch()
    by_name = {f.file_name: f for f in frames}

    # Auto mode (MAD/IQR)
    auto_eff = evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))
    assert auto_eff.auto_mode is True
    # All 4 clear frames must pass in Auto mode
    for suffix in ("214227", "214556", "214657", "214758"):
        frame = by_name[f"Light_SH2-273_60.0s_LP_20261222-{suffix}.fit"]
        assert frame.status == "ACCEPTED"
        assert frame.reject_reasons == []

    # All 6 cloudy frames (partial clouds including 230205 & 231038 + heavy clouds) must be rejected in Auto mode
    for suffix in ("230205", "230421", "230522", "230723", "231038", "231858"):
        frame = by_name[f"Light_SH2-273_60.0s_LP_20261222-{suffix}.fit"]
        assert frame.status == "REJECTED"
        assert len(frame.reject_reasons) >= 1

    # Strict Manual mode (max_faint_cloud=1.2): keeps ONLY the 4 good clear frames
    strict_cfg = ThresholdConfig(
        auto_mode=False,
        min_star_count=500,
        max_median_adu=5500.0,
        max_fwhm_px=5.0,
        max_eccentricity=0.70,
        max_faint_cloud=1.2,
    )
    evaluate_thresholds(frames, strict_cfg)
    accepted_strict = [f.file_name for f in frames if f.status == "ACCEPTED"]
    assert len(accepted_strict) == 4

    # All-clear subset must have zero false rejections in Auto mode
    clear_only = [
        by_name[f"Light_SH2-273_60.0s_LP_20261222-{suffix}.fit"]
        for suffix in ("214227", "214556", "214657", "214758")
    ]
    for f in clear_only:
        f.status_locked = False
    compute_relative_cloud_scores(clear_only)
    evaluate_thresholds(clear_only, ThresholdConfig(auto_mode=True))
    assert all(f.status == "ACCEPTED" for f in clear_only)

    # Permissive Manual mode (max_faint_cloud=7.0): keeps good + partial clouds, rejects only heavy clouds
    permissive_cfg = ThresholdConfig(
        auto_mode=False,
        min_star_count=400,
        max_median_adu=6000.0,
        max_fwhm_px=5.0,
        max_eccentricity=0.70,
        max_faint_cloud=7.0,
    )
    evaluate_thresholds(frames, permissive_cfg)
    rejected_perm = [f.file_name for f in frames if f.status == "REJECTED"]
    assert set(rejected_perm) == {
        "Light_SH2-273_60.0s_LP_20261222-230723.fit",
        "Light_SH2-273_60.0s_LP_20261222-231858.fit",
    }

    # Manual lock prevents threshold re-evaluation from overwriting user's override
    heavy = by_name["Light_SH2-273_60.0s_LP_20261222-231858.fit"]
    heavy.status = "ACCEPTED"
    heavy.status_locked = True
    evaluate_thresholds(frames, strict_cfg, respect_locked=True)
    assert heavy.status == "ACCEPTED"


def test_mixed_targets_and_balcony_beam_onset_detection() -> None:
    """Verify mixed-target isolation (IC 405 30s + SH2-273 60s) and early balcony-beam rejection."""
    ic405_subset_names = [
        # Clear IC 405 frames (Dec 7 & Dec 8)
        "Light_IC 405_30.0s_LP_20261207-202845.fit",
        "Light_IC 405_30.0s_LP_20261207-203521.fit",
        "Light_IC 405_30.0s_LP_20261207-204158.fit",
        "Light_IC 405_30.0s_LP_20261207-204241.fit",  # #195: last clean frame before beam
        "Light_IC 405_30.0s_LP_20261208-203312.fit",
        "Light_IC 405_30.0s_LP_20261208-203917.fit",
        # Early scattered-light haze frames
        "Light_IC 405_30.0s_LP_20261207-185206.fit",
        "Light_IC 405_30.0s_LP_20261207-190243.fit",
        # Star-trailed / shake frames
        "Light_IC 405_30.0s_LP_20261207-192327.fit",
        "Light_IC 405_30.0s_LP_20261208-202318.fit",
        # Balcony roof beam onset (#196, #197, #198) + full beam (#199, #204, #207)
        "Light_IC 405_30.0s_LP_20261207-204325.fit",  # #196: exact beam onset
        "Light_IC 405_30.0s_LP_20261207-204410.fit",  # #197
        "Light_IC 405_30.0s_LP_20261207-204441.fit",  # #198
        "Light_IC 405_30.0s_LP_20261207-204528.fit",  # #199
        "Light_IC 405_30.0s_LP_20261207-205002.fit",  # #207
    ]
    ic_paths = [TEST_SAMPLES_DIR / name for name in ic405_subset_names]
    if not all(p.is_file() for p in ic_paths):
        return  # Optional extended local dataset

    sh2_paths = [p for p in discover_fits_files([TEST_SAMPLES_DIR]) if "SH2-273" in p.name]
    frames = [analyze_fits_file(p)[0] for p in (*sh2_paths, *ic_paths)]
    compute_relative_cloud_scores(frames)
    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))

    by_name = {f.file_name: f for f in frames}

    # Mixed-target isolation: SH2-273 60s frames must NOT be falsely rejected by IC 405 30s median
    sh2_accepted = [f.file_name for f in frames if f.target_name == "SH2-273" and f.status == "ACCEPTED"]
    assert len(sh2_accepted) == 4

    # Last clean frame before beam (#195) must pass
    assert by_name["Light_IC 405_30.0s_LP_20261207-204241.fit"].status == "ACCEPTED"
    assert by_name["Light_IC 405_30.0s_LP_20261207-202845.fit"].status == "ACCEPTED"
    assert by_name["Light_IC 405_30.0s_LP_20261208-203312.fit"].status == "ACCEPTED"

    # All balcony roof beam frames including early onset (#196, #197, #198) must be rejected with obstruction flag
    for beam_name in (
        "Light_IC 405_30.0s_LP_20261207-204325.fit",
        "Light_IC 405_30.0s_LP_20261207-204410.fit",
        "Light_IC 405_30.0s_LP_20261207-204441.fit",
        "Light_IC 405_30.0s_LP_20261207-204528.fit",
        "Light_IC 405_30.0s_LP_20261207-205002.fit",
    ):
        frame = by_name[beam_name]
        assert frame.status == "REJECTED", f"Expected beam frame {beam_name} to be REJECTED"
        assert any("obstruction" in r.lower() for r in frame.reject_reasons)

    # Scattered-light haze & star-trailed frames must be rejected
    for bad_name in (
        "Light_IC 405_30.0s_LP_20261207-185206.fit",
        "Light_IC 405_30.0s_LP_20261207-190243.fit",
        "Light_IC 405_30.0s_LP_20261207-192327.fit",
        "Light_IC 405_30.0s_LP_20261208-202318.fit",
    ):
        assert by_name[bad_name].status == "REJECTED"


def test_m42_bright_nebula_and_dithering_avoid_false_rejections() -> None:
    """Verify bright extended M42 nebulosity + dithering do not false-trigger border obstruction or Low stars."""
    m42_paths = sorted(
        p for p in discover_fits_files([TEST_SAMPLES_DIR]) if "M 42" in p.name or "M42" in p.name
    )
    if len(m42_paths) < 10:
        return  # Optional local M42 fixture subset

    frames = [analyze_fits_file(p)[0] for p in m42_paths]
    compute_relative_cloud_scores(frames)
    eff = evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))

    # Adaptive faint-cloud cutoff adapts above the old fixed 1.20 floor on wider-variance M42 data
    assert eff.max_faint_cloud >= 1.50

    # Good higher-altitude centered & dithered M42 frames (20:53 - 21:26) must all be ACCEPTED
    # with clean border bg_peak_sigma (< 1.5 sigma) and zero false obstruction / Low stars flags
    good_m42 = [f for f in frames if "-205" in f.file_name or "-212" in f.file_name]
    assert len(good_m42) >= 10
    for frame in good_m42:
        assert frame.status == "ACCEPTED", f"False reject on good M42 frame {frame.file_name}: {frame.reject_reasons}"
        assert frame.bg_peak_sigma is not None and frame.bg_peak_sigma < 1.5
        assert not any("obstruction" in r.lower() for r in frame.reject_reasons)


def test_flat_frame_is_never_culled_for_zero_stars(tmp_path: Path) -> None:
    flat_img = np.full((128, 128), 28000, dtype=np.uint16)
    flat_path = tmp_path / "Flat_LP_0001.fits"
    hdu = fits.PrimaryHDU(flat_img)
    hdu.header["IMAGETYP"] = "Flat Field"
    hdu.header["FILTER"] = "LP"
    hdu.header["EXPTIME"] = 0.5
    hdu.writeto(flat_path)

    record, _raw = analyze_fits_file(flat_path)
    assert record.frame_type == "FLAT"
    assert record.status == "ACCEPTED"

    evaluate_thresholds([record], ThresholdConfig(auto_mode=False, min_star_count=100))
    assert record.status == "ACCEPTED"


def test_per_group_filter_exposure_auto_and_scoped_manual_thresholds() -> None:
    """Verify (FILTER, round(EXPTIME)) independent Auto thresholds and group-scoped Manual overrides."""
    from skycull.core.models import FrameRecord

    frames: list[FrameRecord] = []
    # Group 1: L 30s (exposures 29.8..30.2 round to 30s) -> high stars (~900), brighter sky (~3200)
    for i, exp in enumerate((29.9, 30.0, 30.1, 30.0, 29.8), start=1):
        frames.append(
            FrameRecord(
                id=i,
                file_name=f"L_30s_{i:02d}.fit",
                target_name="NGC 6992",
                filter_name="L",
                exposure_s=exp,
                star_count=900 + i * 5,
                median_adu=3200.0 + i * 10.0,
                bg_rms=45.0,
                fwhm_px=3.1,
                eccentricity=0.38,
                date_obs=f"2026-12-24T21:0{i}:00",
            )
        )
    # 1 bad L 30s outlier (cloudy)
    frames.append(
        FrameRecord(
            id=6,
            file_name="L_30s_bad.fit",
            target_name="NGC 6992",
            filter_name="L",
            exposure_s=30.0,
            star_count=140,
            median_adu=6200.0,
            bg_rms=130.0,
            fwhm_px=5.8,
            eccentricity=0.45,
            date_obs="2026-12-24T21:06:00",
        )
    )

    # Group 2: Ha 180s (exposures 179.9..180.2 round to 180s) -> fewer stars (~180), darker sky (~900)
    for i, exp in enumerate((179.9, 180.0, 180.2, 180.0, 179.8), start=1):
        frames.append(
            FrameRecord(
                id=10 + i,
                file_name=f"Ha_180s_{i:02d}.fit",
                target_name="NGC 6992",
                filter_name="Ha",
                exposure_s=exp,
                star_count=180 + i * 2,
                median_adu=900.0 + i * 8.0,
                bg_rms=18.0,
                fwhm_px=3.2,
                eccentricity=0.40,
                date_obs=f"2026-12-24T22:0{i}:00",
            )
        )
    # 1 bad Ha 180s outlier (low stars + high median)
    frames.append(
        FrameRecord(
            id=16,
            file_name="Ha_180s_bad.fit",
            target_name="NGC 6992",
            filter_name="Ha",
            exposure_s=180.0,
            star_count=40,
            median_adu=2400.0,
            bg_rms=70.0,
            fwhm_px=5.5,
            eccentricity=0.44,
            date_obs="2026-12-24T22:06:00",
        )
    )

    compute_relative_cloud_scores(frames)
    eff = evaluate_thresholds(frames, ThresholdConfig(auto_mode=True, sigma_multiplier=2.5))

    assert set(eff.group_thresholds.keys()) == {"L 30s", "Ha 180s"}
    l_eff = eff.group_thresholds["L 30s"]
    ha_eff = eff.group_thresholds["Ha 180s"]
    assert l_eff.min_star_count > ha_eff.min_star_count
    assert l_eff.max_median_adu > ha_eff.max_median_adu

    by_name = {f.file_name: f for f in frames}
    for i in range(1, 6):
        assert by_name[f"L_30s_{i:02d}.fit"].status == "ACCEPTED"
        assert by_name[f"Ha_180s_{i:02d}.fit"].status == "ACCEPTED"
    assert by_name["L_30s_bad.fit"].status == "REJECTED"
    assert by_name["Ha_180s_bad.fit"].status == "REJECTED"

    # Manual override scoped ONLY to Ha 180s leaves L 30s statuses untouched
    scoped_manual = ThresholdConfig(
        auto_mode=False,
        min_star_count=500,  # would reject all Ha 180s, not L 30s
        max_median_adu=10000.0,
        max_fwhm_px=10.0,
        max_eccentricity=0.95,
        max_faint_cloud=10.0,
        target_group_key="Ha 180s",
    )
    evaluate_thresholds(frames, scoped_manual)
    assert all(by_name[f"Ha_180s_{i:02d}.fit"].status == "REJECTED" for i in range(1, 6))
    # L_30s_bad remained REJECTED because manual scope only touched Ha 180s
    assert by_name["L_30s_bad.fit"].status == "REJECTED"
    assert by_name["L_30s_01.fit"].status == "ACCEPTED"


def test_sigma_multiplier_scales_cutoffs_monotonically() -> None:
    """Verify Strict (1.5σ) < Balanced (2.5σ) < Lenient (3.5σ) scaling on MAD/IQR thresholds."""
    from skycull.core.analyzer import compute_auto_thresholds
    from skycull.core.models import FrameRecord

    frames = [
        FrameRecord(
            id=i,
            file_name=f"frame_{i:02d}.fit",
            target_name="M31",
            filter_name="L",
            exposure_s=60.0,
            star_count=600 + (i % 5) * 15,
            median_adu=2000.0 + (i % 5) * 60.0,
            bg_rms=30.0 + (i % 4) * 2.0,
            fwhm_px=3.0 + (i % 5) * 0.12,
            eccentricity=0.36 + (i % 5) * 0.03,
            faint_cloud_score=0.10 + (i % 5) * 0.08,
        )
        for i in range(1, 13)
    ]

    strict = compute_auto_thresholds(frames, ThresholdConfig(auto_mode=True, sigma_multiplier=1.5))
    balanced = compute_auto_thresholds(frames, ThresholdConfig(auto_mode=True, sigma_multiplier=2.5))
    lenient = compute_auto_thresholds(frames, ThresholdConfig(auto_mode=True, sigma_multiplier=3.5))

    assert strict.min_star_count >= balanced.min_star_count >= lenient.min_star_count
    assert strict.max_median_adu <= balanced.max_median_adu <= lenient.max_median_adu
    assert strict.max_fwhm_px <= balanced.max_fwhm_px <= lenient.max_fwhm_px
    assert strict.max_eccentricity <= balanced.max_eccentricity <= lenient.max_eccentricity
    assert strict.max_faint_cloud <= balanced.max_faint_cloud <= lenient.max_faint_cloud
    # Strictly different values between Strict and Lenient
    assert strict.max_median_adu < lenient.max_median_adu
    assert strict.max_fwhm_px < lenient.max_fwhm_px
    assert strict.max_faint_cloud < lenient.max_faint_cloud


def test_elongation_flag_catches_threshold_and_group_spike() -> None:
    """Verify Elongated badge flag triggers on tracking/wind eccentricity spikes even with sharp FWHM."""
    from skycull.core.models import FrameRecord

    frames = [
        FrameRecord(
            id=i,
            file_name=f"round_{i:02d}.fit",
            target_name="M51",
            filter_name="L",
            exposure_s=120.0,
            star_count=450,
            median_adu=1800.0,
            bg_rms=24.0,
            fwhm_px=3.0,
            eccentricity=0.35 + (i % 3) * 0.02,
        )
        for i in range(1, 9)
    ]
    wind_gust = FrameRecord(
        id=9,
        file_name="wind_gust.fit",
        target_name="M51",
        filter_name="L",
        exposure_s=120.0,
        star_count=440,
        median_adu=1810.0,
        bg_rms=24.5,
        fwhm_px=3.15,  # FWHM still looks acceptable
        eccentricity=0.69,  # sharp eccentricity spike from wind gust
    )
    frames.append(wind_gust)

    compute_relative_cloud_scores(frames)
    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True, sigma_multiplier=2.5))

    assert all(f.is_elongated is False for f in frames[:-1])
    assert wind_gust.is_elongated is True
    assert wind_gust.status == "REJECTED"


def test_rolling_median_drift_compensation_tolerates_gradual_drift_and_rejects_cloud_spike() -> None:
    """Gradual horizon brightness drift passes with rolling median while a sudden cloud spike is rejected."""
    from skycull.core.models import FrameRecord

    # 15 chronological frames with smooth linear sky-brightness drift (2200 -> 4300 ADU)
    frames: list[FrameRecord] = []
    for idx in range(15):
        hour = 21 + (idx * 10) // 60
        minute = (idx * 10) % 60
        drift_med = 2200.0 + idx * 150.0  # smooth +150 ADU per 10 min as target sets
        drift_rms = 28.0 + idx * 1.2
        is_cloud_spike = idx == 7
        frames.append(
            FrameRecord(
                id=idx + 1,
                file_name=f"drift_{idx:02d}.fit",
                target_name="M33",
                filter_name="LP",
                exposure_s=60.0,
                star_count=480 if is_cloud_spike else 800,
                median_adu=(drift_med + 1600.0) if is_cloud_spike else drift_med,
                bg_rms=(drift_rms + 35.0) if is_cloud_spike else drift_rms,
                fwhm_px=3.2,
                eccentricity=0.38,
                date_obs=f"2026-12-24T{hour:02d}:{minute:02d}:00",
            )
        )

    # Without drift compensation: late high-drift clear frames get falsely rejected
    compute_relative_cloud_scores(frames, drift_compensation=False)
    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True, drift_compensation=False))
    assert frames[-1].status == "REJECTED"

    # With rolling-median drift compensation: all 14 clear drifting frames PASS, only cloud spike REJECTED
    for f in frames:
        f.status_locked = False
    compute_relative_cloud_scores(frames, drift_compensation=True, drift_window=9)
    evaluate_thresholds(
        frames,
        ThresholdConfig(auto_mode=True, drift_compensation=True, drift_window=9),
    )

    for idx, frame in enumerate(frames):
        if idx == 7:
            assert frame.status == "REJECTED", "Sudden cloud spike should be rejected"
        else:
            assert frame.status == "ACCEPTED", (
                f"Clear drifting frame #{idx} ({frame.median_adu} ADU) falsely rejected: {frame.reject_reasons}"
            )


def test_undersampled_widefield_bayer_and_oversampled_mono_sensors() -> None:
    """Verify star detection works cleanly on both undersampled wide-field Bayer and oversampled mono frames."""
    from skycull.core.analyzer import analyze_image_array

    rng = np.random.default_rng(99)

    # 1. Undersampled wide-field OSC/Bayer (e.g. 3.76 um on 135 mm lens, pinpoint stars ~1.5-2.0 px FWHM)
    wide_bayer = rng.normal(1200.0, 18.0, size=(256, 256)).astype(np.float32)
    yy, xx = np.mgrid[0:256, 0:256]
    for cy in range(28, 230, 32):
        for cx in range(28, 230, 32):
            wide_bayer += 4500.0 * np.exp(-0.5 * ((xx - cx) ** 2 + (yy - cy) ** 2) / (1.05 ** 2))
    wide_metrics = analyze_image_array(wide_bayer, bayer_pattern="RGGB")
    assert wide_metrics.star_count >= 35
    assert wide_metrics.fwhm_px is not None and wide_metrics.fwhm_px > 1.0

    # 2. Oversampled long-focal-length mono (e.g. 3.76 um on 2000 mm SCT, larger 7-8 px FWHM stars)
    over_mono = rng.normal(900.0, 15.0, size=(256, 256)).astype(np.float32)
    for cy in range(36, 225, 48):
        for cx in range(36, 225, 48):
            over_mono += 3500.0 * np.exp(-0.5 * ((xx - cx) ** 2 + (yy - cy) ** 2) / (3.1 ** 2))
    over_metrics = analyze_image_array(over_mono, bayer_pattern=None)
    assert over_metrics.star_count >= 12
    assert over_metrics.fwhm_px is not None and 5.5 <= over_metrics.fwhm_px <= 9.5
