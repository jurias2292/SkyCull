"""Versioned SQLite schema migrations using PRAGMA user_version."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone

CURRENT_SCHEMA_VERSION = 11

MigrationFn = Callable[[sqlite3.Connection], None]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _migrate_v1_initial(conn: sqlite3.Connection) -> None:
    """Create initial SkyCull tables for sessions, nights, frames, and app settings."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            target_name TEXT NOT NULL DEFAULT '',
            origin_dir TEXT NOT NULL DEFAULT '',
            destination_dir TEXT NOT NULL DEFAULT '',
            equipment_profile TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS session_nights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            obs_date TEXT NOT NULL,
            source_dir TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            UNIQUE (session_id, obs_date, source_dir)
        );

        CREATE TABLE IF NOT EXISTS frames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            night_id INTEGER,
            file_path TEXT NOT NULL,
            file_name TEXT NOT NULL,
            frame_type TEXT NOT NULL DEFAULT 'LIGHT',
            target_name TEXT NOT NULL DEFAULT '',
            filter_name TEXT NOT NULL DEFAULT '',
            exposure_s REAL,
            gain REAL,
            offset_val REAL,
            sensor_temp_c REAL,
            date_obs TEXT NOT NULL DEFAULT '',
            width INTEGER,
            height INTEGER,
            star_count INTEGER,
            median_adu REAL,
            bg_rms REAL,
            fwhm_px REAL,
            hfr_px REAL,
            eccentricity REAL,
            faint_cloud_score REAL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            status_locked INTEGER NOT NULL DEFAULT 0,
            reject_reasons TEXT NOT NULL DEFAULT '[]',
            analyzed_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (night_id) REFERENCES session_nights(id) ON DELETE SET NULL,
            UNIQUE (session_id, file_path)
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_session_nights_session
            ON session_nights(session_id);
        CREATE INDEX IF NOT EXISTS idx_frames_session
            ON frames(session_id);
        CREATE INDEX IF NOT EXISTS idx_frames_status
            ON frames(status);
        CREATE INDEX IF NOT EXISTS idx_frames_filter
            ON frames(filter_name);
        """
    )


def _migrate_v2_frame_analysis_columns(conn: sqlite3.Connection) -> None:
    """Add obs_night, bayer_pattern, and bg_spatial_std columns to frames idempotently."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    additions = (
        ("obs_night", "TEXT NOT NULL DEFAULT ''"),
        ("bayer_pattern", "TEXT NOT NULL DEFAULT ''"),
        ("bg_spatial_std", "REAL"),
    )
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE frames ADD COLUMN {col_name} {col_def};")

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_frames_obs_night ON frames(obs_night);"
    )


def _migrate_v3_bg_peak_sigma(conn: sqlite3.Connection) -> None:
    """Add bg_peak_sigma column to frames idempotently for obstruction/beam detection."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    if "bg_peak_sigma" not in existing_cols:
        conn.execute("ALTER TABLE frames ADD COLUMN bg_peak_sigma REAL;")


def _migrate_v4_session_goals(conn: sqlite3.Connection) -> None:
    """Create session_goals table for per-session per-filter acquisition goals."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS session_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            filter_name TEXT NOT NULL,
            goal_frames INTEGER NOT NULL DEFAULT 60,
            goal_hours REAL NOT NULL DEFAULT 2.0,
            goal_unit TEXT NOT NULL DEFAULT 'FRAMES',
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            UNIQUE (session_id, filter_name)
        );
        CREATE INDEX IF NOT EXISTS idx_session_goals_session
            ON session_goals(session_id);
        """
    )


def _migrate_v5_telescope_name(conn: sqlite3.Connection) -> None:
    """Add telescope_name column to frames idempotently for {telescope} rename fallback."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    if "telescope_name" not in existing_cols:
        conn.execute("ALTER TABLE frames ADD COLUMN telescope_name TEXT NOT NULL DEFAULT '';")


def _migrate_v6_pixel_scale_arcsec(conn: sqlite3.Connection) -> None:
    """Add pixel_scale_arcsec column to frames idempotently for multi-sensor FWHM arcsec display."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    if "pixel_scale_arcsec" not in existing_cols:
        conn.execute("ALTER TABLE frames ADD COLUMN pixel_scale_arcsec REAL;")


def _migrate_v7_flat_matcher_metadata(conn: sqlite3.Connection) -> None:
    """Add camera, focal length, rotator, focuser, and binning columns to frames idempotently."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    additions = (
        ("camera_name", "TEXT NOT NULL DEFAULT ''"),
        ("focal_length_mm", "REAL"),
        ("rotator_deg", "REAL"),
        ("focus_pos", "INTEGER"),
        ("binning", "INTEGER"),
    )
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE frames ADD COLUMN {col_name} {col_def};")


def _migrate_v8_mosaic_panel_metadata(conn: sqlite3.Connection) -> None:
    """Add celestial pointing (RA/DEC), FOV dimensions, and mosaic_panel columns idempotently."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    additions = (
        ("ra_deg", "REAL"),
        ("dec_deg", "REAL"),
        ("fov_w_deg", "REAL"),
        ("fov_h_deg", "REAL"),
        ("mosaic_panel", "TEXT NOT NULL DEFAULT ''"),
    )
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE frames ADD COLUMN {col_name} {col_def};")


def _migrate_v9_satellite_trail_flag(conn: sqlite3.Connection) -> None:
    """Add has_satellite_trail column to frames idempotently for optional trail rejection."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    if "has_satellite_trail" not in existing_cols:
        conn.execute(
            "ALTER TABLE frames ADD COLUMN has_satellite_trail INTEGER NOT NULL DEFAULT 0;"
        )


def _migrate_v10_quality_and_patchiness(conn: sqlite3.Connection) -> None:
    """Add bg_noise_patchiness and quality_score columns to frames idempotently."""
    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(frames);").fetchall()
    }
    additions = (
        ("bg_noise_patchiness", "REAL"),
        ("quality_score", "REAL"),
    )
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE frames ADD COLUMN {col_name} {col_def};")


def _migrate_v11_session_sources_json(conn: sqlite3.Connection) -> None:
    """Add sources_json column to sessions and backfill existing sessions cleanly."""
    import json

    existing_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(sessions);").fetchall()
    }
    if "sources_json" not in existing_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN sources_json TEXT NOT NULL DEFAULT '{}';")

    # Backfill existing sessions using origin_dir + distinct session_nights.source_dir
    rows = conn.execute("SELECT id, origin_dir, sources_json FROM sessions;").fetchall()
    for sid, origin_dir, raw_json in rows:
        if raw_json and raw_json.strip() not in ("", "{}", "[]"):
            continue
        night_dirs = [
            str(r[0]).strip()
            for r in conn.execute(
                "SELECT DISTINCT source_dir FROM session_nights WHERE session_id = ? AND source_dir != '';",
                (sid,),
            ).fetchall()
            if r[0] and str(r[0]).strip()
        ]
        sources: list[str] = []
        seen: set[str] = set()
        for candidate in ([str(origin_dir or "").strip()] + night_dirs):
            if candidate and candidate.lower() not in seen:
                seen.add(candidate.lower())
                sources.append(candidate)
        if sources:
            payload = json.dumps({"lights": sources, "calibration": {}}, ensure_ascii=False)
            conn.execute("UPDATE sessions SET sources_json = ? WHERE id = ?;", (payload, sid))


MIGRATIONS: tuple[tuple[int, str, MigrationFn], ...] = (
    (1, "Initial SkyCull schema (sessions, session_nights, frames, app_settings)", _migrate_v1_initial),
    (2, "Add obs_night, bayer_pattern, and bg_spatial_std columns to frames", _migrate_v2_frame_analysis_columns),
    (3, "Add bg_peak_sigma column to frames for localized obstruction/beam detection", _migrate_v3_bg_peak_sigma),
    (4, "Add session_goals table for per-filter acquisition progress tracking", _migrate_v4_session_goals),
    (5, "Add telescope_name column to frames for equipment/header telescope rename tokens", _migrate_v5_telescope_name),
    (6, "Add pixel_scale_arcsec column to frames for image-scale & FWHM arcsecond readout", _migrate_v6_pixel_scale_arcsec),
    (7, "Add camera_name, focal_length_mm, rotator_deg, focus_pos, and binning columns for Smart Flat Matching", _migrate_v7_flat_matcher_metadata),
    (8, "Add ra_deg, dec_deg, fov_w_deg, fov_h_deg, and mosaic_panel columns for multi-panel mosaics", _migrate_v8_mosaic_panel_metadata),
    (9, "Add has_satellite_trail column to frames for optional satellite/airplane trail rejection", _migrate_v9_satellite_trail_flag),
    (10, "Add bg_noise_patchiness and quality_score columns for localized sky noise checks and 0-100 ranking", _migrate_v10_quality_and_patchiness),
    (11, "Add sources_json column to sessions for full multi-source staging queue persistence", _migrate_v11_session_sources_json),
)


def get_user_version(conn: sqlite3.Connection) -> int:
    """Return the current SQLite PRAGMA user_version integer."""
    row = conn.execute("PRAGMA user_version;").fetchone()
    return int(row[0]) if row else 0


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending migrations in order and return the final schema version."""
    current = get_user_version(conn)
    if current > CURRENT_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version ({current}) is newer than supported version "
            f"({CURRENT_SCHEMA_VERSION}). Please update SkyCull."
        )

    for version, description, migration_fn in MIGRATIONS:
        if version <= current:
            continue
        with conn:
            migration_fn(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO schema_migrations (version, description, applied_at)
                VALUES (?, ?, ?)
                """,
                (version, description, _utc_now_iso()),
            )
            conn.execute(f"PRAGMA user_version = {int(version)};")
        current = version

    return current
