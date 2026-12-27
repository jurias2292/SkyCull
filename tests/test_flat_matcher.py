"""Unit tests for Smart Flat-to-Light matching using embedded FITS/XISF optical metadata."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from astropy.io import fits

from skycull.core.exporter import plan_calibration_organization
from skycull.core.fits_parser import parse_fits_header
from skycull.core.flat_matcher import (
    canonical_filter_key,
    match_biases_to_lights,
    match_calibration_to_lights,
    match_darks_to_lights,
    match_flats_to_lights,
    reset_calibration_matches,
    reset_flat_matches,
)
from skycull.core.models import FrameRecord, ThresholdConfig
from skycull.core.worker import FitsAnalysisWorker, recommended_analysis_workers


def test_parse_asiair_style_master_flat_headers(tmp_path: Path) -> None:
    """Verify FOCALLEN, INSTRUME, ROTATOR, FOCUSPOS, XBINNING, and DATE-OBS parse cleanly."""
    path = tmp_path / "MasterFlat_Stack5_1.1s_Bin1_585MM_H_gain202_20260819-005343_-9.6C.fit"
    hdu = fits.PrimaryHDU(np.full((32, 48), 14000, dtype=np.uint16))
    hdu.header["IMAGETYP"] = "Flat"
    hdu.header["INSTRUME"] = "ZWO ASI585MM Air"
    hdu.header["TELESCOP"] = "ZWO AM3N"
    hdu.header["FOCALLEN"] = 384
    hdu.header["XPIXSZ"] = 2.9
    hdu.header["XBINNING"] = 1
    hdu.header["FILTER"] = "H"
    hdu.header["GAIN"] = 202
    hdu.header["ROTATOR"] = 122
    hdu.header["FOCUSPOS"] = 4251
    hdu.header["DATE-OBS"] = "2026-08-19T04:53:39.074161"
    hdu.writeto(path, overwrite=True)

    hdr = parse_fits_header(path)
    assert hdr.frame_type == "FLAT"
    assert hdr.camera_name == "ZWO ASI585MM Air"
    assert hdr.focal_length_mm == 384.0
    assert hdr.rotator_deg == 122.0
    assert hdr.focus_pos == 4251
    assert hdr.binning == 1
    assert hdr.filter_name == "H"
    assert hdr.obs_night == "2026-08-18"  # 04:53 AM falls on prior night under 12:00 noon cutoff


def test_smart_flat_matcher_separates_scopes_cameras_filters_rotators_and_dates(
    tmp_path: Path,
) -> None:
    """Shared ASIAIR Flats folder with multiple scopes/filters/dates matches only the 5 correct M33 flats."""
    assert canonical_filter_key("H") == canonical_filter_key("Ha") == "HA"
    assert canonical_filter_key("O") == canonical_filter_key("OIII") == "OIII"

    # Loaded M33 Lights: 5 filters (L, R, G, B, Ha), ASI585MM Air, 384mm scope, Rot 122 deg, 2026-08-18
    lights = [
        FrameRecord(
            id=i,
            file_path=str(tmp_path / f"Light_M33_{flt}.fit"),
            file_name=f"Light_M33_{flt}.fit",
            frame_type="LIGHT",
            target_name="M33",
            filter_name=flt,
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            bayer_pattern="",
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            rotator_deg=122.0,
            gain=202.0,
            focus_pos=4250,
            status="ACCEPTED",
        )
        for i, flt in enumerate(("L", "R", "G", "B", "Ha"), start=1)
    ]

    # 5 GOOD flats (note 'H' alias matches 'Ha' Light!)
    good_flats = [
        FrameRecord(
            id=10 + i,
            file_path=str(tmp_path / f"MasterFlat_384_{flt}_20260818.fit"),
            file_name=f"MasterFlat_384_{flt}_20260818.fit",
            frame_type="FLAT",
            filter_name=flt,
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            bayer_pattern="",
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            rotator_deg=122.0,
            gain=202.0,
            focus_pos=4251,
            status="ACCEPTED",
        )
        for i, flt in enumerate(("L", "R", "G", "B", "H"), start=1)
    ]

    # 5 BAD flats from the same shared ASIAIR folder:
    wrong_scope = FrameRecord(
        id=21,
        file_path=str(tmp_path / "MasterFlat_714mm_H_20260818.fit"),
        file_name="MasterFlat_714mm_H_20260818.fit",
        frame_type="FLAT",
        filter_name="H",
        obs_night="2026-08-18",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        focal_length_mm=714.0,  # Different telescope!
        rotator_deg=122.0,
        status="ACCEPTED",
    )
    wrong_camera = FrameRecord(
        id=22,
        file_path=str(tmp_path / "MasterFlat_2600MC_L_20260818.fit"),
        file_name="MasterFlat_2600MC_L_20260818.fit",
        frame_type="FLAT",
        filter_name="L",
        obs_night="2026-08-18",
        width=6248,
        height=4176,
        binning=1,
        bayer_pattern="RGGB",
        camera_name="ZWO ASI2600MC Pro",
        focal_length_mm=384.0,
        status="ACCEPTED",
    )
    unused_filter = FrameRecord(
        id=23,
        file_path=str(tmp_path / "MasterFlat_384_O_20260818.fit"),
        file_name="MasterFlat_384_O_20260818.fit",
        frame_type="FLAT",
        filter_name="O",  # Not used by M33 Lights
        obs_night="2026-08-18",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        focal_length_mm=384.0,
        rotator_deg=122.0,
        status="ACCEPTED",
    )
    older_night = FrameRecord(
        id=24,
        file_path=str(tmp_path / "MasterFlat_384_H_20260704.fit"),
        file_name="MasterFlat_384_H_20260704.fit",
        frame_type="FLAT",
        filter_name="H",
        obs_night="2026-07-04",  # 45 days earlier
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        focal_length_mm=384.0,
        rotator_deg=122.0,
        status="ACCEPTED",
    )
    wrong_rotator = FrameRecord(
        id=25,
        file_path=str(tmp_path / "MasterFlat_384_H_20260818_rot25.fit"),
        file_name="MasterFlat_384_H_20260818_rot25.fit",
        frame_type="FLAT",
        filter_name="H",
        obs_night="2026-08-18",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        focal_length_mm=384.0,
        rotator_deg=25.0,  # Different camera rotation angle!
        status="ACCEPTED",
    )

    all_frames = lights + good_flats + [wrong_scope, wrong_camera, unused_filter, older_night, wrong_rotator]
    summary = match_flats_to_lights(all_frames)

    assert summary.total_flats == 10
    assert summary.matched_flats == 5
    assert summary.unmatched_flats == 5
    assert summary.missing_filters == []

    for gf in good_flats:
        assert gf.status == "ACCEPTED"
        assert gf.match_note.startswith("Matched:")
        assert "384mm" in gf.match_note

    assert wrong_scope.status == "REJECTED" and "focal length" in wrong_scope.reject_reasons[0]
    assert wrong_camera.status == "REJECTED" and "sensor size" in wrong_camera.reject_reasons[0]
    assert unused_filter.status == "REJECTED" and "not used" in unused_filter.reject_reasons[0]
    assert older_night.status == "REJECTED" and "superseded" in older_night.reject_reasons[0]
    assert wrong_rotator.status == "REJECTED" and "superseded" in wrong_rotator.reject_reasons[0]

    # Export planner includes ONLY the 5 matched flats and excludes all 5 rejected flats
    plan = plan_calibration_organization(all_frames, destination_dir=tmp_path / "dest")
    assert len(plan) == 5
    assert {p.source.name for p in plan} == {gf.file_name for gf in good_flats}

    # Disabling Smart Flat Match restores unlocked flats cleanly
    reset_flat_matches(all_frames)
    assert all(f.status == "ACCEPTED" and f.match_note == "" for f in all_frames if f.frame_type == "FLAT")


def test_smart_calibration_matcher_matches_darks_and_biases_with_flats(tmp_path: Path) -> None:
    """Unified Auto-match Calibration Frames matches Flats, Darks (multi-exposure/temp/gain), and Bias."""
    # Multi-exposure session: 30s L + 180s Ha lights on ASI585MM Air, Gain 202, Offset 50, -10°C
    lights = [
        FrameRecord(
            id=1,
            file_path=str(tmp_path / "Light_M33_L_30s.fit"),
            file_name="Light_M33_L_30s.fit",
            frame_type="LIGHT",
            target_name="M33",
            filter_name="L",
            exposure_s=30.0,
            gain=202.0,
            offset_val=50.0,
            sensor_temp_c=-10.0,
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_path=str(tmp_path / "Light_M33_Ha_180s.fit"),
            file_name="Light_M33_Ha_180s.fit",
            frame_type="LIGHT",
            target_name="M33",
            filter_name="Ha",
            exposure_s=180.0,
            gain=202.0,
            offset_val=50.0,
            sensor_temp_c=-10.0,
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            status="ACCEPTED",
        ),
    ]

    # Candidate Darks (note: Dark library has different focal length / no filter and still matches!)
    good_dark_30s = FrameRecord(
        id=10,
        file_path=str(tmp_path / "MasterDark_30s_G202_-10C_20260801.fit"),
        file_name="MasterDark_30s_G202_-10C_20260801.fit",
        frame_type="DARK",
        exposure_s=30.0,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=-9.8,
        obs_night="2026-08-01",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        focal_length_mm=714.0,  # Different scope should NOT reject a Dark!
        status="ACCEPTED",
    )
    good_dark_180s = FrameRecord(
        id=11,
        file_path=str(tmp_path / "MasterDark_180s_G202_-10C_20260801.fit"),
        file_name="MasterDark_180s_G202_-10C_20260801.fit",
        frame_type="DARK",
        exposure_s=180.0,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=-10.2,
        obs_night="2026-08-01",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )
    wrong_exp_dark = FrameRecord(
        id=12,
        file_path=str(tmp_path / "MasterDark_300s_G202_-10C.fit"),
        file_name="MasterDark_300s_G202_-10C.fit",
        frame_type="DARK",
        exposure_s=300.0,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=-10.0,
        obs_night="2026-08-01",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )
    wrong_gain_dark = FrameRecord(
        id=13,
        file_path=str(tmp_path / "MasterDark_30s_G0_-10C.fit"),
        file_name="MasterDark_30s_G0_-10C.fit",
        frame_type="DARK",
        exposure_s=30.0,
        gain=0.0,
        offset_val=50.0,
        sensor_temp_c=-10.0,
        obs_night="2026-08-01",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )
    warm_superseded_dark = FrameRecord(
        id=14,
        file_path=str(tmp_path / "MasterDark_30s_G202_0C_20260801.fit"),
        file_name="MasterDark_30s_G202_0C_20260801.fit",
        frame_type="DARK",
        exposure_s=30.0,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=0.0,  # 10°C away vs -9.8°C
        obs_night="2026-08-01",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )

    # Candidate Biases
    good_bias = FrameRecord(
        id=20,
        file_path=str(tmp_path / "MasterBias_585MM_G202_20260810.fit"),
        file_name="MasterBias_585MM_G202_20260810.fit",
        frame_type="BIAS",
        exposure_s=0.001,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=-10.0,
        obs_night="2026-08-10",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )
    older_bias = FrameRecord(
        id=21,
        file_path=str(tmp_path / "MasterBias_585MM_G202_20250115.fit"),
        file_name="MasterBias_585MM_G202_20250115.fit",
        frame_type="BIAS",
        exposure_s=0.001,
        gain=202.0,
        offset_val=50.0,
        sensor_temp_c=-10.0,
        obs_night="2025-01-15",
        width=3840,
        height=2160,
        binning=1,
        camera_name="ZWO ASI585MM Air",
        status="ACCEPTED",
    )
    wrong_cam_bias = FrameRecord(
        id=22,
        file_path=str(tmp_path / "MasterBias_2600MC_G100_20260810.fit"),
        file_name="MasterBias_2600MC_G100_20260810.fit",
        frame_type="BIAS",
        exposure_s=0.001,
        gain=100.0,
        offset_val=50.0,
        obs_night="2026-08-10",
        width=6248,
        height=4176,
        binning=1,
        bayer_pattern="RGGB",
        camera_name="ZWO ASI2600MC Pro",
        status="ACCEPTED",
    )

    all_frames = (
        lights
        + [good_dark_30s, good_dark_180s, wrong_exp_dark, wrong_gain_dark, warm_superseded_dark]
        + [good_bias, older_bias, wrong_cam_bias]
    )
    summary = match_calibration_to_lights(all_frames)

    assert summary.darks.total_darks == 5
    assert summary.darks.matched_darks == 2
    assert summary.darks.unmatched_darks == 3
    assert summary.darks.matched_exposures == ["180s", "30s"]
    assert summary.darks.missing_exposures == []
    assert good_dark_30s.status == "ACCEPTED" and good_dark_30s.match_note.startswith("Matched Dark:")
    assert good_dark_180s.status == "ACCEPTED" and good_dark_180s.match_note.startswith("Matched Dark:")
    assert wrong_exp_dark.status == "REJECTED" and "exposure" in wrong_exp_dark.reject_reasons[0]
    assert wrong_gain_dark.status == "REJECTED" and "gain" in wrong_gain_dark.reject_reasons[0]
    assert warm_superseded_dark.status == "REJECTED" and "superseded" in warm_superseded_dark.reject_reasons[0]

    assert summary.biases.total_biases == 3
    assert summary.biases.matched_biases == 1
    assert summary.biases.unmatched_biases == 2
    assert good_bias.status == "ACCEPTED" and good_bias.match_note.startswith("Matched Bias:")
    assert older_bias.status == "REJECTED" and "superseded" in older_bias.reject_reasons[0]
    assert wrong_cam_bias.status == "REJECTED" and "sensor size" in wrong_cam_bias.reject_reasons[0]

    # Export planner excludes rejected Darks and Bias automatically
    plan = plan_calibration_organization(all_frames, destination_dir=tmp_path / "dest")
    assert {p.source.name for p in plan} == {
        good_dark_30s.file_name,
        good_dark_180s.file_name,
        good_bias.file_name,
    }

    # Resetting calibration matches restores unlocked Flats, Darks, and Bias cleanly
    reset_calibration_matches(all_frames)
    assert all(
        f.status == "ACCEPTED" and f.match_note == ""
        for f in all_frames
        if f.frame_type in ("FLAT", "DARK", "BIAS")
    )


def _write_synthetic_star_fits(path: Path, seed: int, exposure_s: float = 30.0) -> None:
    rng = np.random.default_rng(seed)
    img = rng.normal(loc=500.0, scale=12.0, size=(128, 128)).astype(np.float32)
    yy, xx = np.mgrid[0:128, 0:128]
    for cx, cy, amp in [(28, 30, 4500.0), (64, 60, 5200.0), (96, 40, 4100.0), (45, 95, 4800.0), (90, 92, 5000.0)]:
        img += amp * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * 1.6 ** 2))
    hdu = fits.PrimaryHDU(np.clip(img, 0, 65535).astype(np.uint16))
    hdu.header["IMAGETYP"] = "Light"
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "L"
    hdu.header["EXPTIME"] = exposure_s
    hdu.header["GAIN"] = 100
    hdu.header["INSTRUME"] = "ZWO ASI585MM Air"
    hdu.header["DATE-OBS"] = f"2026-12-20T22:0{seed % 10}:00"
    hdu.writeto(path, overwrite=True)


def test_multicore_worker_matches_single_thread_deterministically(tmp_path: Path) -> None:
    """Multi-core ThreadPoolExecutor analysis produces identical ordered metrics to single-threaded execution."""
    assert 1 <= recommended_analysis_workers(100) <= 8
    assert recommended_analysis_workers(2) <= 2
    assert recommended_analysis_workers(10, requested=4) == 4

    lights_dir = tmp_path / "lights"
    lights_dir.mkdir()
    for i in range(6):
        _write_synthetic_star_fits(lights_dir / f"Light_M42_{i:02d}.fit", seed=100 + i)

    results_1: list[FrameRecord] = []
    w1 = FitsAnalysisWorker(
        input_paths=[lights_dir],
        db_path=tmp_path / "db1.db",
        session_name="SeqTest",
        origin_dir=str(lights_dir),
        destination_dir="",
        equipment_profile="Test",
        threshold_config=ThresholdConfig(auto_mode=True),
        max_workers=1,
    )
    w1.finished_batch.connect(lambda _s, frames, _t, _e: results_1.extend(frames))
    w1.run()
    assert w1.workers_used == 1
    assert len(results_1) == 6

    results_4: list[FrameRecord] = []
    w4 = FitsAnalysisWorker(
        input_paths=[lights_dir],
        db_path=tmp_path / "db4.db",
        session_name="ParTest",
        origin_dir=str(lights_dir),
        destination_dir="",
        equipment_profile="Test",
        threshold_config=ThresholdConfig(auto_mode=True),
        max_workers=4,
    )
    w4.finished_batch.connect(lambda _s, frames, _t, _e: results_4.extend(frames))
    w4.run()
    assert w4.workers_used == 4
    assert len(results_4) == 6

    assert [f.file_name for f in results_4] == [f.file_name for f in results_1]
    assert [f.star_count for f in results_4] == [f.star_count for f in results_1]
    assert [f.median_adu for f in results_4] == [f.median_adu for f in results_1]
    assert [f.status for f in results_4] == [f.status for f in results_1]
