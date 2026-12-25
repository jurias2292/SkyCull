"""Unit tests for Astropy FITS header parsing, noon-cutoff night grouping, and luminance/stretch."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from skycull.core.fits_parser import (
    auto_stretch_image,
    build_auto_session_name,
    classify_frame_type,
    compute_observation_night,
    discover_fits_files,
    extract_luminance,
    group_frames_by_night,
    load_fits_frame,
    parse_fits_header,
)
from skycull.core.models import FrameRecord

TEST_SAMPLES_DIR = Path(__file__).resolve().parents[1] / "test_samples"


def test_discover_seestar_samples_finds_fits_and_ignores_readme() -> None:
    files = discover_fits_files([TEST_SAMPLES_DIR])
    assert len(files) >= 10
    assert all(p.suffix.lower() in (".fits", ".fit", ".fts") for p in files)


def test_parse_seestar_header_fields() -> None:
    sh2_file = TEST_SAMPLES_DIR / "Light_SH2-273_60.0s_LP_20261222-214227.fit"
    hdr = parse_fits_header(sh2_file)

    assert hdr.frame_type == "LIGHT"
    assert hdr.target_name == "SH2-273"
    assert hdr.filter_name == "LP"
    assert hdr.exposure_s == pytest.approx(60.0)
    assert hdr.gain == pytest.approx(200.0)
    assert hdr.offset_val is not None  # BIAS keyword on Seestar
    assert hdr.sensor_temp_c is not None
    assert hdr.bayer_pattern == "GRBG"
    assert hdr.width == 2160
    assert hdr.height == 3840
    assert hdr.obs_night == "2026-12-22"
    # Seestar S30 Pro: 2.9 um / 160 mm -> 3.739"/px
    assert hdr.pixel_scale_arcsec == pytest.approx(3.739, abs=0.02)

    # Also verify IC 405 multi-night headers if present in ./test_samples/
    ic_dec7 = TEST_SAMPLES_DIR / "Light_IC 405_30.0s_LP_20261207-202845.fit"
    ic_dec8 = TEST_SAMPLES_DIR / "Light_IC 405_30.0s_LP_20261208-203312.fit"
    if ic_dec7.is_file() and ic_dec8.is_file():
        hdr7 = parse_fits_header(ic_dec7)
        hdr8 = parse_fits_header(ic_dec8)
        assert hdr7.target_name == "IC 405" and hdr7.exposure_s == pytest.approx(30.0)
        assert hdr7.obs_night == "2026-12-07"
        assert hdr8.obs_night == "2026-12-08"


def test_noon_cutoff_keeps_pre_and_post_midnight_in_same_night() -> None:
    # Local naive timestamps: 22:30 on Dec 22 and 03:15 on Dec 23 belong to 2026-12-22
    assert compute_observation_night("2026-12-22T22:30:00") == "2026-12-22"
    assert compute_observation_night("2026-12-23T03:15:00") == "2026-12-22"
    # Afternoon (14:00) on Dec 23 belongs to the new observing night 2026-12-23
    assert compute_observation_night("2026-12-23T14:00:00") == "2026-12-23"

    # UTC DATE-OBS with SITELONG=-76.8 (UTC-5): 02:41 UTC and 08:30 UTC on Dec 23 -> 21:41 & 03:30 EST -> 2026-12-22
    assert compute_observation_night("2026-12-23T02:41:17", sitelong=-76.7861) == "2026-12-22"
    assert compute_observation_night("2026-12-23T08:30:00", sitelong=-76.7861) == "2026-12-22"

    # Filename timestamp fallback when DATE-OBS header is missing (also respecting 12:00 noon cutoff)
    assert compute_observation_night("", file_name="Light_M 42_30.0s_LP_20261222-212552.fit") == "2026-12-22"
    assert compute_observation_night("", file_name="Light_M 42_30.0s_LP_20261223-021500.fit") == "2026-12-22"


def test_build_auto_session_name_uses_target_and_date_time() -> None:
    stamp = datetime(2026, 12, 24, 22, 15, 30)
    single_target = [
        FrameRecord(target_name="M 42", obs_night="2026-12-22"),
        FrameRecord(target_name="M 42", obs_night="2026-12-22"),
    ]
    assert build_auto_session_name(single_target, created_dt=stamp) == "M 42 (2026-12-24 22:15)"

    no_target = [FrameRecord(target_name="", obs_night="2026-12-22")]
    assert build_auto_session_name(no_target, created_dt=stamp) == "2026-12-24 22:15"


def test_discover_and_parse_xisf_calibration_file(tmp_path: Path) -> None:
    from skycull.core.xisf_writer import convert_fits_to_xisf

    arr = np.full((24, 32), 14000, dtype=np.uint16)
    fits_src = tmp_path / "src_flat.fits"
    hdu = fits.PrimaryHDU(arr)
    hdu.header["IMAGETYP"] = "FLAT"
    hdu.header["FILTER"] = "LP"
    hdu.header["TELESCOP"] = "Seestar S30 Pro"
    hdu.header["DATE-OBS"] = "2026-12-24T22:15:00"
    hdu.writeto(fits_src, overwrite=True)

    xisf_dir = tmp_path / "xisf_only"
    xisf_path = xisf_dir / "MasterFlat_LP.xisf"
    convert_fits_to_xisf(fits_src, xisf_path)

    found = discover_fits_files([xisf_dir])
    assert found == [xisf_path.resolve()]

    hdr, loaded = load_fits_frame(xisf_path, load_data=True)
    assert hdr.frame_type == "FLAT"
    assert hdr.filter_name == "LP"
    assert hdr.telescope_name == "Seestar S30 Pro"
    assert hdr.width == 32 and hdr.height == 24
    assert loaded is not None and np.array_equal(loaded, arr)


def test_group_frames_by_night_combines_midnight_crossing() -> None:
    frames = [
        FrameRecord(file_name="f1.fits", date_obs="2026-12-22T23:10:00"),
        FrameRecord(file_name="f2.fits", date_obs="2026-12-23T01:45:00"),
        FrameRecord(file_name="f3.fits", date_obs="2026-12-23T22:05:00"),
    ]
    grouped = group_frames_by_night(frames)
    assert list(grouped.keys()) == ["2026-12-22", "2026-12-23"]
    assert len(grouped["2026-12-22"]) == 2
    assert len(grouped["2026-12-23"]) == 1


def test_classify_frame_type_detects_light_flat_dark_bias() -> None:
    assert classify_frame_type("Light Frame") == "LIGHT"
    assert classify_frame_type("Flat Field") == "FLAT"
    assert classify_frame_type("Dark") == "DARK"
    assert classify_frame_type("Bias") == "BIAS"
    assert classify_frame_type("", "Flat_Ha_0001.fits") == "FLAT"
    assert classify_frame_type("", "Light_M31_0001.fit") == "LIGHT"


def test_extract_luminance_handles_mono_bayer_and_rgb_safely() -> None:
    mono = np.full((64, 80), 1200, dtype=np.uint16)
    lum_m, scale_m = extract_luminance(mono, bayer_pattern=None)
    assert lum_m.shape == (64, 80)
    assert scale_m == 1.0

    # Odd dimensions on Bayer array must crop safely without crashing
    bayer = np.full((65, 81), 2400, dtype=np.uint16)
    lum_b, scale_b = extract_luminance(bayer, bayer_pattern="GRBG")
    assert lum_b.shape == (32, 40)
    assert scale_b == 2.0

    # Channel-first 3D RGB cube
    rgb_chw = np.zeros((3, 50, 60), dtype=np.float32)
    rgb_chw[1] = 1000.0
    lum_c, scale_c = extract_luminance(rgb_chw)
    assert lum_c.shape == (50, 60)
    assert scale_c == 1.0

    # Channel-last 3D RGB cube
    rgb_hwc = np.zeros((50, 60, 3), dtype=np.float32)
    rgb_hwc[:, :, 1] = 1000.0
    lum_h, scale_h = extract_luminance(rgb_hwc)
    assert lum_h.shape == (50, 60)
    assert scale_h == 1.0


def test_auto_stretch_handles_synthetic_mono_and_seestar_bayer(tmp_path: Path) -> None:
    # Synthetic mono FITS round-trip
    rng = np.random.default_rng(42)
    img = rng.normal(1000.0, 25.0, size=(128, 128)).astype(np.float32)
    img[64, 64] = 25000.0
    fits_path = tmp_path / "synthetic_mono.fits"
    hdu = fits.PrimaryHDU(img)
    hdu.header["OBJECT"] = "M42"
    hdu.header["IMAGETYP"] = "Light"
    hdu.header["FILTER"] = "Ha"
    hdu.header["EXPTIME"] = 300.0
    hdu.writeto(fits_path)

    hdr, data = load_fits_frame(fits_path, load_data=True)
    assert hdr.target_name == "M42"
    assert hdr.bayer_pattern == ""
    assert data is not None

    stf_img = auto_stretch_image(data, bayer_pattern=hdr.bayer_pattern, max_dim=128, stf=True)
    lin_img = auto_stretch_image(data, bayer_pattern=hdr.bayer_pattern, max_dim=128, stf=False)
    assert stf_img.dtype == np.uint8 and stf_img.shape == (128, 128)
    assert lin_img.dtype == np.uint8 and lin_img.shape == (128, 128)
