"""Unit tests for batch rename, collision handling, Copy/Move, flat organizer, CSV, and summaries."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from skycull.core.exporter import (
    compute_integration_stats,
    execute_transfers,
    export_metrics_csv,
    format_astrobin_summary,
    format_session_summary,
    format_social_summary,
    organize_calibration_frames,
    organize_flats,
    plan_batch_rename,
    plan_calibration_organization,
    plan_flat_organization,
    render_rename_filename,
)
from skycull.core.models import EquipmentProfile, FrameRecord, SessionRecord


def _make_dummy_fits(path: Path, payload: bytes = b"SIMPLE  = T") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _sample_frames(src_dir: Path) -> list[FrameRecord]:
    f1 = _make_dummy_fits(src_dir / "Light_SH2-273_60s_001.fit", b"frame-1")
    f2 = _make_dummy_fits(src_dir / "Light_SH2-273_60s_002.fit", b"frame-2")
    f3 = _make_dummy_fits(src_dir / "Light_SH2-273_60s_003.fit", b"frame-3-rejected")
    return [
        FrameRecord(
            id=1,
            file_path=str(f1),
            file_name=f1.name,
            frame_type="LIGHT",
            target_name="SH2-273",
            filter_name="LP",
            exposure_s=60.0,
            gain=200.0,
            offset_val=1112.0,
            sensor_temp_c=16.5,
            date_obs="2026-12-23T02:41:17",
            obs_night="2026-12-22",
            star_count=818,
            median_adu=3640.3,
            bg_rms=116.95,
            fwhm_px=3.50,
            hfr_px=1.77,
            eccentricity=0.41,
            faint_cloud_score=0.01,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_path=str(f2),
            file_name=f2.name,
            frame_type="LIGHT",
            target_name="SH2-273",
            filter_name="LP",
            exposure_s=60.0,
            gain=200.0,
            offset_val=1112.0,
            sensor_temp_c=16.4,
            date_obs="2026-12-23T02:45:47",
            obs_night="2026-12-22",
            star_count=824,
            median_adu=3628.4,
            bg_rms=116.53,
            fwhm_px=3.49,
            hfr_px=1.78,
            eccentricity=0.38,
            faint_cloud_score=0.00,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=3,
            file_path=str(f3),
            file_name=f3.name,
            frame_type="LIGHT",
            target_name="SH2-273",
            filter_name="LP",
            exposure_s=60.0,
            gain=200.0,
            offset_val=1112.0,
            sensor_temp_c=17.3,
            date_obs="2026-12-23T04:17:48",
            obs_night="2026-12-22",
            star_count=72,
            median_adu=16080.6,
            bg_rms=311.82,
            fwhm_px=3.25,
            hfr_px=1.65,
            eccentricity=0.46,
            faint_cloud_score=24.19,
            status="REJECTED",
            reject_reasons=["Low stars (72 < 262)", "Faint cloud (24.19 > 1.20)"],
        ),
    ]


def test_rename_pattern_resolution_and_sanitization() -> None:
    frame = FrameRecord(
        file_name="raw_sub.fit",
        target_name="M42 / Orion: Core*",
        filter_name="Ha 3nm",
        exposure_s=300.0,
        obs_night="2026-12-22",
    )
    rendered = render_rename_filename(
        frame,
        pattern="{target}_{filter}_{exptime}s_{date}_{seq:03d}",
        seq=7,
    )
    # Illegal Windows chars sanitized, underscore runs collapsed, source .fit extension preserved
    assert rendered == "M42_Orion_Core_Ha_3nm_300s_2026-12-22_007.fit"
    assert "/" not in rendered and ":" not in rendered and "*" not in rendered

    # Explicit .fits suffix in pattern is respected
    rendered_fits = render_rename_filename(
        frame,
        pattern="{target}_{exposure}s_{seq:04d}.fits",
        seq=2,
    )
    assert rendered_fits.endswith("_300s_0002.fits")


def test_collision_handling_never_overwrites_existing_or_duplicate_targets(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    frames = _sample_frames(src_dir)

    # Pre-populate a colliding file at destination
    existing_dest = _make_dummy_fits(dst_dir / "SH2-273_LP_60s.fit", b"DO-NOT-OVERWRITE")

    # Pattern without {seq} forces BOTH existing-file collision and intra-batch collision
    plan = plan_batch_rename(
        frames,
        destination_dir=dst_dir,
        pattern="{target}_{filter}_{exptime}s",
        only_accepted=True,
    )
    assert len(plan) == 2
    assert plan[0].destination.name == "SH2-273_LP_60s_1.fit"
    assert plan[0].collision_adjusted is True
    assert plan[1].destination.name == "SH2-273_LP_60s_2.fit"
    assert plan[1].collision_adjusted is True

    result = execute_transfers(plan, mode="COPY", manifest_dir=tmp_path / "logs")
    assert result.completed == 2
    assert existing_dest.read_bytes() == b"DO-NOT-OVERWRITE"
    assert (dst_dir / "SH2-273_LP_60s_1.fit").read_bytes() == b"frame-1"
    assert (dst_dir / "SH2-273_LP_60s_2.fit").read_bytes() == b"frame-2"


def test_copy_and_move_non_destructive_checks_and_manifest(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    copy_dst = tmp_path / "copy_out"
    move_dst = tmp_path / "move_out"
    logs_dir = tmp_path / "logs"

    frames = _sample_frames(src_dir)
    plan_copy = plan_batch_rename(
        frames,
        destination_dir=copy_dst,
        pattern="{target}_{filter}_{exptime}s_{date}_{seq:03d}",
        only_accepted=True,
    )
    assert len(plan_copy) == 2  # Rejected frame #3 excluded

    # COPY mode: originals stay untouched, copies created, manifest written
    copy_res = execute_transfers(plan_copy, mode="COPY", manifest_dir=logs_dir, operation="batch_rename")
    assert copy_res.completed == 2
    assert copy_res.errors == []
    assert copy_res.manifest_path is not None and copy_res.manifest_path.is_file()
    manifest_data = json.loads(copy_res.manifest_path.read_text(encoding="utf-8"))
    assert manifest_data["mode"] == "COPY"
    assert manifest_data["completed_count"] == 2
    # Originals remain intact
    for item in plan_copy:
        assert item.source.is_file()
        assert item.destination.is_file()

    # Rejected frame was never touched
    assert Path(frames[2].file_path).is_file()

    # MOVE mode on accepted frames: moves to destination without deleting rejected frame
    plan_move = plan_batch_rename(
        frames,
        destination_dir=move_dst,
        pattern="{target}_{filter}_{exptime}s_{date}_{seq:03d}",
        only_accepted=True,
    )
    move_res = execute_transfers(plan_move, mode="MOVE", manifest_dir=logs_dir, operation="batch_rename")
    assert move_res.completed == 2
    assert move_res.errors == []
    for item in plan_move:
        assert not item.source.exists()
        assert item.destination.is_file()
    # Rejected original remains untouched in origin
    assert Path(frames[2].file_path).is_file()


def test_zero_flat_organizer_gracefully_no_ops(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    frames = _sample_frames(src_dir)  # 0 FLAT frames

    assert plan_flat_organization(frames, destination_dir=dst_dir) == []
    result = organize_flats(frames, destination_dir=dst_dir, mode="COPY", manifest_dir=tmp_path / "logs")
    assert result.total_planned == 0
    assert result.completed == 0
    assert result.errors == []
    assert "0 flats" in result.message
    assert not dst_dir.exists()


def test_flat_organizer_routes_flats_into_filter_and_night_subfolders(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    flat_lp = _make_dummy_fits(src_dir / "Flat_LP_001.fit", b"flat-lp")
    flat_ha = _make_dummy_fits(src_dir / "Flat_Ha_001.fit", b"flat-ha")

    frames = _sample_frames(src_dir) + [
        FrameRecord(
            id=10,
            file_path=str(flat_lp),
            file_name=flat_lp.name,
            frame_type="FLAT",
            filter_name="LP",
            obs_night="2026-12-22",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=11,
            file_path=str(flat_ha),
            file_name=flat_ha.name,
            frame_type="FLAT",
            filter_name="Ha",
            obs_night="2026-12-23",
            status="ACCEPTED",
        ),
    ]

    result = organize_flats(
        frames,
        destination_dir=dst_dir,
        subfolder_pattern="Flats/{obs_night}/{filter}",
        mode="COPY",
        manifest_dir=tmp_path / "logs",
    )
    assert result.completed == 2
    assert (dst_dir / "Flats" / "2026-12-22" / "LP" / "Flat_LP_001.fit").read_bytes() == b"flat-lp"
    assert (dst_dir / "Flats" / "2026-12-23" / "Ha" / "Flat_Ha_001.fit").read_bytes() == b"flat-ha"
    # Originals preserved in COPY mode
    assert flat_lp.is_file() and flat_ha.is_file()


def test_calibration_organizer_supports_flats_darks_biases_and_zero_noop(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"

    # Zero calibration frames -> graceful no-op
    lights_only = _sample_frames(src_dir)
    assert plan_calibration_organization(lights_only, destination_dir=dst_dir) == []
    noop = organize_calibration_frames(lights_only, destination_dir=dst_dir, mode="COPY")
    assert noop.completed == 0
    assert "0 flats, 0 darks, 0 biases" in noop.message

    flat_f = _make_dummy_fits(src_dir / "Flat_LP_001.fit", b"flat")
    dark_f = _make_dummy_fits(src_dir / "Dark_60s_001.fit", b"dark")
    bias_f = _make_dummy_fits(src_dir / "Bias_001.fit", b"bias")

    cal_frames = lights_only + [
        FrameRecord(id=20, file_path=str(flat_f), file_name=flat_f.name, frame_type="FLAT", filter_name="LP", obs_night="2026-12-22"),
        FrameRecord(id=21, file_path=str(dark_f), file_name=dark_f.name, frame_type="DARK", filter_name="", obs_night="2026-12-22"),
        FrameRecord(id=22, file_path=str(bias_f), file_name=bias_f.name, frame_type="BIAS", filter_name="", obs_night="2026-12-22"),
    ]
    res = organize_calibration_frames(
        cal_frames,
        destination_dir=dst_dir,
        mode="COPY",
        manifest_dir=tmp_path / "logs",
    )
    assert res.completed == 3
    assert (dst_dir / "Flats" / "Flat_LP_001.fit").read_bytes() == b"flat"
    assert (dst_dir / "Darks" / "Dark_60s_001.fit").read_bytes() == b"dark"
    assert (dst_dir / "Bias" / "Bias_001.fit").read_bytes() == b"bias"
    assert "Target:" in format_session_summary(cal_frames)


def test_calibration_organizer_converts_fits_to_xisf_non_destructively(tmp_path: Path) -> None:
    import numpy as np
    from astropy.io import fits
    from skycull.core.xisf_writer import read_xisf_file

    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    src_dir.mkdir(parents=True, exist_ok=True)

    flat_arr = np.full((16, 24), 12345, dtype=np.uint16)
    flat_path = src_dir / "Flat_LP_001.fit"
    hdu = fits.PrimaryHDU(flat_arr)
    hdu.header["FILTER"] = "LP"
    hdu.header["IMAGETYP"] = "FLAT"
    hdu.writeto(flat_path, overwrite=True)

    frames = [
        FrameRecord(
            id=30,
            file_path=str(flat_path),
            file_name=flat_path.name,
            frame_type="FLAT",
            filter_name="LP",
            obs_night="2026-12-22",
            status="ACCEPTED",
        )
    ]

    plan = plan_calibration_organization(frames, destination_dir=dst_dir, convert_to_xisf=True)
    assert len(plan) == 1
    assert plan[0].destination == (dst_dir / "Flats" / "Flat_LP_001.xisf").resolve()
    assert plan[0].convert_to_xisf is True

    # Even if MOVE mode is passed, XISF conversion never deletes original raw FITS
    res = organize_calibration_frames(
        frames,
        destination_dir=dst_dir,
        mode="MOVE",
        manifest_dir=tmp_path / "logs",
        convert_to_xisf=True,
    )
    assert res.completed == 1
    assert flat_path.is_file()
    out_xisf = dst_dir / "Flats" / "Flat_LP_001.xisf"
    assert out_xisf.is_file()
    arr_back, attrs, kw = read_xisf_file(out_xisf)
    assert attrs["geometry"] == "24:16:1"
    assert np.array_equal(arr_back, flat_arr)
    assert kw["FILTER"] == "'LP'"


def test_xisf_calibration_files_copy_and_move_without_reconversion(tmp_path: Path) -> None:
    import numpy as np
    from astropy.io import fits
    from skycull.core.xisf_writer import convert_fits_to_xisf, read_xisf_file

    src_dir = tmp_path / "origin_xisf"
    dst_copy = tmp_path / "dest_copy"
    dst_move = tmp_path / "dest_move"
    src_dir.mkdir(parents=True, exist_ok=True)

    arr = np.full((16, 20), 9876, dtype=np.uint16)
    tmp_fits = tmp_path / "tmp_cal.fits"
    hdu = fits.PrimaryHDU(arr)
    hdu.header["TELESCOP"] = "Askar FRA400"
    hdu.writeto(tmp_fits, overwrite=True)

    flat_xisf = convert_fits_to_xisf(tmp_fits, src_dir / "MasterFlat_Ha.xisf")
    dark_xisf = convert_fits_to_xisf(tmp_fits, src_dir / "MasterDark_60s.xisf")

    frames = [
        FrameRecord(
            id=40,
            file_path=str(flat_xisf),
            file_name=flat_xisf.name,
            frame_type="FLAT",
            filter_name="Ha",
            telescope_name="Askar FRA400",
            obs_night="2026-12-24",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=41,
            file_path=str(dark_xisf),
            file_name=dark_xisf.name,
            frame_type="DARK",
            filter_name="",
            telescope_name="Askar FRA400",
            obs_night="2026-12-24",
            status="ACCEPTED",
        ),
    ]

    # Even with convert_to_xisf=True, existing .xisf files are NOT re-converted; they copy/move directly
    plan = plan_calibration_organization(
        frames,
        destination_dir=dst_copy,
        convert_to_xisf=True,
        telescope_name="ZWO Seestar S30 Pro",
        include_telescope_in_name=True,
    )
    assert len(plan) == 2
    assert all(p.convert_to_xisf is False for p in plan)
    assert plan[0].destination == (dst_copy / "Flats" / "ZWO_Seestar_S30_Pro_MasterFlat_Ha.xisf").resolve()
    assert plan[1].destination == (dst_copy / "Darks" / "ZWO_Seestar_S30_Pro_MasterDark_60s.xisf").resolve()

    copy_res = execute_transfers(plan, mode="COPY", manifest_dir=tmp_path / "logs")
    assert copy_res.completed == 2
    assert flat_xisf.is_file() and dark_xisf.is_file()
    copied_arr, _, _ = read_xisf_file(dst_copy / "Flats" / "ZWO_Seestar_S30_Pro_MasterFlat_Ha.xisf")
    assert np.array_equal(copied_arr, arr)

    # Move mode actually relocates the .xisf calibration files
    move_plan = plan_calibration_organization(frames, destination_dir=dst_move)
    move_res = execute_transfers(move_plan, mode="MOVE")
    assert move_res.completed == 2
    assert not flat_xisf.exists() and not dark_xisf.exists()
    assert (dst_move / "Flats" / "MasterFlat_Ha.xisf").is_file()
    assert (dst_move / "Darks" / "MasterDark_60s.xisf").is_file()


def test_telescope_token_for_lights_and_calibration_renaming(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    light_path = _make_dummy_fits(src_dir / "Light_M42_30s.fit", b"light")
    flat_path = _make_dummy_fits(src_dir / "Flat_LP_001.fit", b"flat")

    light = FrameRecord(
        id=1,
        file_path=str(light_path),
        file_name=light_path.name,
        frame_type="LIGHT",
        target_name="M 42",
        filter_name="LP",
        telescope_name="Header Scope 80/480",
        exposure_s=30.0,
        obs_night="2026-12-24",
        status="ACCEPTED",
    )
    flat = FrameRecord(
        id=2,
        file_path=str(flat_path),
        file_name=flat_path.name,
        frame_type="FLAT",
        filter_name="LP",
        telescope_name="Header Scope 80/480",
        obs_night="2026-12-24",
        status="ACCEPTED",
    )

    # 1. Lights custom rename pattern with {telescope} prefers Equipment Profile (sanitized for Windows)
    name_profile = render_rename_filename(
        light,
        pattern="{telescope}_{target}_{filter}_{seq:03d}",
        seq=1,
        telescope_name="ZWO Seestar: S30/Pro",
    )
    assert name_profile == "ZWO_Seestar_S30_Pro_M_42_LP_001.fit"

    # 2. Lights fallback to FITS TELESCOP header when profile telescope is empty
    name_fallback = render_rename_filename(
        light,
        pattern="{telescope}_{target}_{seq:03d}",
        seq=2,
        telescope_name="",
    )
    assert name_fallback == "Header_Scope_80_480_M_42_002.fit"

    # 3. Lights Keep original filenames + include_telescope=True prefixes telescope cleanly
    plan_keep = plan_batch_rename(
        [light],
        destination_dir=dst_dir,
        keep_original_names=True,
        auto_sort_subfolders=True,
        telescope_name="Seestar S30 Pro",
        include_telescope=True,
    )
    assert plan_keep[0].destination == (dst_dir / "Lights" / "Seestar_S30_Pro_Light_M42_30s.fit").resolve()

    # 4. Calibration {telescope} subfolder + filename prefix fallback to TELESCOP header
    cal_plan = plan_calibration_organization(
        [flat],
        destination_dir=dst_dir,
        subfolder_pattern="{type}/{telescope}",
        telescope_name="",
        include_telescope_in_name=True,
    )
    assert cal_plan[0].destination == (
        dst_dir / "Flats" / "Header_Scope_80_480" / "Header_Scope_80_480_Flat_LP_001.fit"
    ).resolve()


def test_keep_original_filenames_rejected_filter_and_auto_sort_subfolders(tmp_path: Path) -> None:
    src_dir = tmp_path / "origin"
    dst_dir = tmp_path / "dest"
    frames = _sample_frames(src_dir)  # 2 accepted lights + 1 rejected light, 0 flats/darks/bias

    # Keep original filenames + ALL (accepted + rejected) + auto_sort into Destination/Lights/
    plan_all = plan_batch_rename(
        frames,
        destination_dir=dst_dir,
        keep_original_names=True,
        status_filter="ALL",
        auto_sort_subfolders=True,
    )
    assert len(plan_all) == 3
    assert all(t.destination.parent == (dst_dir / "Lights").resolve() for t in plan_all)
    assert [t.destination.name for t in plan_all] == [f.file_name for f in frames]

    res = execute_transfers(plan_all, mode="COPY", manifest_dir=tmp_path / "logs")
    assert res.completed == 3
    assert (dst_dir / "Lights").is_dir()
    # Subfolders for absent types must NOT be created
    assert not (dst_dir / "Flats").exists()
    assert not (dst_dir / "Darks").exists()
    assert not (dst_dir / "Bias").exists()

    # Rejected Only filter selects only rejected frame
    plan_rej = plan_batch_rename(
        frames,
        destination_dir=tmp_path / "dest_rej",
        keep_original_names=True,
        status_filter="REJECTED",
        auto_sort_subfolders=True,
    )
    assert len(plan_rej) == 1
    assert plan_rej[0].destination.name == frames[2].file_name


def test_csv_export_includes_all_frames_and_session_night_summaries(tmp_path: Path) -> None:
    from skycull.core.exporter import summary_csv_path_for

    frames = _sample_frames(tmp_path / "origin")
    session = SessionRecord(name="SH2-273 Session", target_name="SH2-273")
    csv_path = export_metrics_csv(frames, tmp_path / "exports" / "sh2_273.csv", session=session)

    assert csv_path.is_file()
    rows = list(csv.reader(csv_path.open("r", encoding="utf-8")))
    # Strictly tabular: ONLY header + 3 frame rows (no non-numeric footer rows in main CSV!)
    assert len(rows) == 4
    assert rows[0][0] == "file_name"
    assert "faint_cloud_score" in rows[0]
    assert "quality_score" in rows[0]
    assert "bg_noise_patchiness" in rows[0]
    assert not any(r and r[0] == "SESSION_NIGHT_SUMMARY" for r in rows)

    frame_rows = rows[1:4]
    statuses = [r[rows[0].index("status")] for r in frame_rows]
    assert statuses == ["ACCEPTED", "ACCEPTED", "REJECTED"]

    # Every numeric column parses cleanly as float across all rows
    for col in ("exposure_s", "gain", "star_count", "median_adu", "bg_rms", "fwhm_px", "faint_cloud_score"):
        idx = rows[0].index(col)
        for r in frame_rows:
            if r[idx] != "":
                float(r[idx])

    # Companion *_summary.csv contains clean tabular per-night summary
    sum_path = summary_csv_path_for(csv_path)
    assert sum_path.is_file()
    sum_rows = list(csv.reader(sum_path.open("r", encoding="utf-8")))
    assert sum_rows[0][0] == "obs_night"
    assert "median_quality_score" in sum_rows[0]
    summary_data = sum_rows[1]
    assert summary_data[0] == "2026-12-22"
    assert summary_data[1] == "LP"
    assert summary_data[2] == "3"  # total_lights
    assert summary_data[3] == "2"  # accepted_lights
    assert summary_data[4] == "1"  # rejected_lights
    assert float(summary_data[5]) == pytest.approx(120.0)


def test_astrobin_and_social_integration_math_multi_night_multi_filter() -> None:
    frames = [
        # Night 1: 4 x 300s Ha accepted (1200s = 20m)
        *[
            FrameRecord(
                target_name="NGC 7000",
                filter_name="Ha",
                exposure_s=300.0,
                obs_night="2026-12-21",
                status="ACCEPTED",
            )
            for _ in range(4)
        ],
        # Night 2: 6 x 300s OIII accepted (1800s = 30m) + 2 rejected OIII
        *[
            FrameRecord(
                target_name="NGC 7000",
                filter_name="OIII",
                exposure_s=300.0,
                obs_night="2026-12-23",
                status="ACCEPTED",
            )
            for _ in range(6)
        ],
        *[
            FrameRecord(
                target_name="NGC 7000",
                filter_name="OIII",
                exposure_s=300.0,
                obs_night="2026-12-23",
                status="REJECTED",
            )
            for _ in range(2)
        ],
    ]
    profile = EquipmentProfile(
        name="Seestar S30 Pro",
        telescope="ZWO Seestar S30 Pro",
        camera="IMX585",
        mount="EQ Mode",
        filters="LP Dual-Band",
        focal_length_mm="160",
    )

    stats = compute_integration_stats(frames)
    assert stats.target_name == "NGC 7000"
    assert stats.accepted_lights == 10
    assert stats.rejected_lights == 2
    assert stats.total_seconds == pytest.approx(3000.0)  # 50 min = 0.8333h
    assert stats.total_hours == pytest.approx(3000.0 / 3600.0)
    assert stats.date_range_str == "2026-12-21 to 2026-12-23 (2 nights)"

    astrobin = format_astrobin_summary(frames, profile=profile)
    assert "Target: NGC 7000" in astrobin
    assert "2026-12-21 to 2026-12-23 (2 nights)" in astrobin
    assert "50m (0.83h)" in astrobin
    assert "10 accepted / 2 rejected" in astrobin
    assert "Ha: 4 × 300s (20m (0.33h))" in astrobin
    assert "OIII: 6 × 300s (30m (0.50h))" in astrobin
    assert "ZWO Seestar S30 Pro" in astrobin
    assert "Focal Length: 160 mm" in astrobin

    social = format_social_summary(frames, profile=profile)
    assert "NGC 7000" in social
    assert "50m (0.83h)" in social
    assert "10 kept / 2 culled" in social
    assert "ZWO Seestar S30 Pro" in social
