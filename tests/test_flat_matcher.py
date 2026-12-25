"""Unit tests for Smart Flat-to-Light matching using embedded FITS/XISF optical metadata."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from astropy.io import fits

from skycull.core.exporter import plan_calibration_organization
from skycull.core.fits_parser import parse_fits_header
from skycull.core.flat_matcher import (
    canonical_filter_key,
    match_flats_to_lights,
    reset_flat_matches,
)
from skycull.core.models import FrameRecord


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
