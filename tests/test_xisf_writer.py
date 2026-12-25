"""Unit tests for the pure-Python XISF 1.0 monolithic writer and reader."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
from astropy.io import fits

from skycull.core.xisf_writer import (
    XISF_BLOCK_ALIGN,
    XISF_SIGNATURE,
    convert_fits_to_xisf,
    read_xisf_file,
)


def test_convert_uint16_bayer_fits_to_xisf_preserves_pixels_and_headers(tmp_path: Path) -> None:
    rng = np.random.default_rng(42)
    # Unsigned 16-bit calibration frame (stored by astropy using BITPIX=16, BZERO=32768)
    data = rng.integers(1000, 55000, size=(48, 64), dtype=np.uint16)
    src = tmp_path / "Flat_LP_20261222.fits"
    hdu = fits.PrimaryHDU(data)
    hdu.header["IMAGETYP"] = ("FLAT", "Frame type")
    hdu.header["FILTER"] = ("LP", "Filter wheel position")
    hdu.header["EXPTIME"] = (0.25, "Exposure in seconds")
    hdu.header["GAIN"] = (200, "Camera gain")
    hdu.header["CCD-TEMP"] = (-10.5, "Sensor temperature C")
    hdu.header["BAYERPAT"] = ("GRBG", "Bayer mosaic pattern")
    hdu.header["DATE-OBS"] = ("2026-12-22T23:15:00", "Observation UTC")
    hdu.writeto(src, overwrite=True)

    dst = tmp_path / "out" / "Flat_LP_20261222.xisf"
    result_path = convert_fits_to_xisf(src, dst)
    assert result_path == dst.resolve()
    assert dst.is_file()
    assert src.is_file()  # Non-destructive: source FITS untouched

    # Verify binary XISF 1.0 signature & 4096-byte aligned attachment offset
    raw_bytes = dst.read_bytes()
    assert raw_bytes[:8] == XISF_SIGNATURE
    header_len, reserved = struct.unpack_from("<II", raw_bytes, 8)
    assert header_len > 0 and reserved == 0

    arr_back, attrs, keywords = read_xisf_file(dst)
    assert attrs["geometry"] == "64:48:1"
    assert attrs["sampleFormat"] == "UInt16"
    assert attrs["colorSpace"] == "Gray"
    assert attrs["byteOrder"] == "little"
    loc_parts = attrs["location"].split(":")
    assert loc_parts[0] == "attachment"
    assert int(loc_parts[1]) % XISF_BLOCK_ALIGN == 0
    assert int(loc_parts[2]) == data.nbytes

    assert arr_back.dtype == np.dtype("<u2")
    assert arr_back.shape == (48, 64)
    assert np.array_equal(arr_back, data)

    # Verify FITS header keywords preserved inside XISF XML
    assert keywords["IMAGETYP"] == "'FLAT'"
    assert keywords["FILTER"] == "'LP'"
    assert float(keywords["EXPTIME"]) == 0.25
    assert int(keywords["GAIN"]) == 200
    assert float(keywords["CCD-TEMP"]) == -10.5
    assert keywords["BAYERPAT"] == "'GRBG'"
    assert keywords["DATE-OBS"] == "'2026-12-22T23:15:00'"


def test_convert_float32_and_rgb_and_signed_int16_fits_to_xisf(tmp_path: Path) -> None:
    rng = np.random.default_rng(123)

    # 1. Float32 2D calibration frame
    f32_data = rng.uniform(0.0, 1.0, size=(32, 40)).astype(np.float32)
    f32_src = tmp_path / "master_dark.fits"
    fits.PrimaryHDU(f32_data).writeto(f32_src, overwrite=True)
    f32_dst = tmp_path / "master_dark.xisf"
    convert_fits_to_xisf(f32_src, f32_dst)
    arr_f32, attrs_f32, _kw = read_xisf_file(f32_dst)
    assert attrs_f32["geometry"] == "40:32:1"
    assert attrs_f32["sampleFormat"] == "Float32"
    assert attrs_f32["bounds"] == "0:1"
    assert np.allclose(arr_f32, f32_data, atol=0.0)

    # 2. 3D RGB cube (3, H, W)
    rgb_data = rng.integers(0, 60000, size=(3, 24, 36), dtype=np.uint16)
    rgb_src = tmp_path / "flat_rgb.fits"
    fits.PrimaryHDU(rgb_data).writeto(rgb_src, overwrite=True)
    rgb_dst = tmp_path / "flat_rgb.xisf"
    convert_fits_to_xisf(rgb_src, rgb_dst)
    arr_rgb, attrs_rgb, _kw = read_xisf_file(rgb_dst)
    assert attrs_rgb["geometry"] == "36:24:3"
    assert attrs_rgb["colorSpace"] == "RGB"
    assert attrs_rgb["sampleFormat"] == "UInt16"
    assert np.array_equal(arr_rgb, rgb_data)

    # 3. Signed int16 containing negative pixels -> lossless Float32 (XISF has no signed Int16)
    neg_data = np.array([[-120, 0, 15], [400, -5, 1024]], dtype=np.int16)
    neg_src = tmp_path / "bias_signed.fits"
    fits.PrimaryHDU(neg_data).writeto(neg_src, overwrite=True)
    neg_dst = tmp_path / "bias_signed.xisf"
    convert_fits_to_xisf(neg_src, neg_dst)
    arr_neg, attrs_neg, _kw = read_xisf_file(neg_dst)
    assert attrs_neg["sampleFormat"] == "Float32"
    assert np.array_equal(arr_neg, neg_data.astype(np.float32))
