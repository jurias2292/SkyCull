"""Tests for SQLite ./data/skycull.db initialization, schema versioning, migrations, and CRUD."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from skycull.core.models import FrameRecord
from skycull.db.database import Database
from skycull.db.schema import CURRENT_SCHEMA_VERSION, _migrate_v1_initial, apply_migrations


def test_database_initializes_schema_and_user_version(tmp_path: Path) -> None:
    db = Database(tmp_path / "data" / "skycull.db")
    version = db.initialize()

    assert version == CURRENT_SCHEMA_VERSION
    assert db.get_schema_version() == CURRENT_SCHEMA_VERSION
    assert db.db_path.exists()

    with db.connect() as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        frame_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(frames);").fetchall()
        }
    assert {
        "schema_migrations",
        "sessions",
        "session_nights",
        "frames",
        "app_settings",
        "session_goals",
    }.issubset(tables)
    assert {
        "obs_night",
        "bayer_pattern",
        "bg_spatial_std",
        "bg_peak_sigma",
        "telescope_name",
        "pixel_scale_arcsec",
        "camera_name",
        "focal_length_mm",
        "rotator_deg",
        "focus_pos",
        "binning",
    }.issubset(frame_cols)


def test_migrations_upgrade_v1_database_without_data_loss(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "legacy_v1.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            _migrate_v1_initial(conn)
            conn.execute(
                "INSERT INTO sessions (name, created_at, updated_at) VALUES (?, ?, ?)",
                ("Legacy Night", "2026-12-20T00:00:00Z", "2026-12-20T00:00:00Z"),
            )
            conn.execute("PRAGMA user_version = 1;")
    finally:
        conn.close()

    db = Database(db_path)
    assert db.initialize() == CURRENT_SCHEMA_VERSION
    sessions = db.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].name == "Legacy Night"


def test_migrations_are_idempotent_and_preserve_data(tmp_path: Path) -> None:
    db = Database(tmp_path / "data" / "skycull.db")
    db.initialize()
    created = db.create_session(name="NGC7000 Multi-Night", target_name="NGC 7000")
    db.set_setting("default_mode", "COPY")

    assert db.initialize() == CURRENT_SCHEMA_VERSION
    sessions = db.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].id == created.id
    assert db.get_setting("default_mode") == "COPY"


def test_session_nights_and_frames_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "data" / "skycull.db")
    db.initialize()
    session = db.create_session(name="SH2-273 Session", target_name="SH2-273")
    night_id = db.upsert_session_night(session.id, "2026-12-22", source_dir="test_samples")
    # Calling upsert again returns same night ID
    assert db.upsert_session_night(session.id, "2026-12-22", source_dir="test_samples") == night_id

    frame = FrameRecord(
        session_id=session.id,
        night_id=night_id,
        file_path="test_samples/sample.fit",
        file_name="sample.fit",
        frame_type="LIGHT",
        target_name="SH2-273",
        filter_name="LP",
        telescope_name="ZWO Seestar S30 Pro",
        exposure_s=60.0,
        obs_night="2026-12-22",
        bayer_pattern="GRBG",
        star_count=800,
        median_adu=3640.0,
        bg_rms=117.0,
        bg_spatial_std=17.5,
        bg_peak_sigma=0.42,
        fwhm_px=3.5,
        hfr_px=1.75,
        eccentricity=0.4,
        faint_cloud_score=0.05,
        status="ACCEPTED",
    )
    persisted = db.upsert_frames([frame])
    assert persisted[0].id is not None

    persisted[0].status = "REJECTED"
    persisted[0].status_locked = True
    persisted[0].reject_reasons = ["Manual test override"]
    db.update_frame_statuses(persisted)

    loaded = db.list_frames(session.id)
    assert len(loaded) == 1
    assert loaded[0].obs_night == "2026-12-22"
    assert loaded[0].bayer_pattern == "GRBG"
    assert loaded[0].telescope_name == "ZWO Seestar S30 Pro"
    assert loaded[0].bg_peak_sigma == pytest.approx(0.42)
    assert loaded[0].status == "REJECTED"
    assert loaded[0].status_locked is True
    assert loaded[0].reject_reasons == ["Manual test override"]
    assert len(db.list_session_nights(session.id)) == 1

    # Session goals persistence + cascade delete verification
    db.upsert_session_goal(session.id, "LP", goal_frames=120, goal_hours=2.0, goal_unit="FRAMES")
    db.upsert_session_goal(session.id, "Ha", goal_frames=60, goal_hours=5.0, goal_unit="HOURS")
    goals = db.list_session_goals(session.id)
    assert goals["LP"]["goal_frames"] == 120
    assert goals["Ha"]["goal_hours"] == pytest.approx(5.0)
    assert goals["Ha"]["goal_unit"] == "HOURS"

    # Session summary + cascade delete verification
    summaries = db.list_session_summaries()
    assert len(summaries) == 1
    assert summaries[0]["id"] == session.id
    assert summaries[0]["rejected_lights"] == 1
    assert summaries[0]["obs_nights"] == ["2026-12-22"]

    assert db.delete_session(session.id) is True
    assert db.get_session(session.id) is None
    assert db.list_frames(session.id) == []
    assert db.list_session_nights(session.id) == []
    assert db.list_session_goals(session.id) == {}


def test_newer_schema_version_raises_clear_error(tmp_path: Path) -> None:
    db_path = tmp_path / "future.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION + 5};")
        conn.commit()
        with pytest.raises(RuntimeError, match="newer than supported"):
            apply_migrations(conn)
    finally:
        conn.close()
