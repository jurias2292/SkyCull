"""Lightweight stdlib sqlite3 database wrapper for ./data/skycull.db."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from skycull.core.models import FrameRecord, SessionRecord
from skycull.db.schema import apply_migrations, get_user_version


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dedup_paths(paths: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in paths or ():
        text = str(raw).strip()
        if not text:
            continue
        key = text.lower()
        if key not in seen:
            seen.add(key)
            out.append(text)
    return out


def _encode_sources_json(
    source_paths: Sequence[str] | None,
    calibration_sources: dict[str, list[str]] | None,
) -> str:
    lights = _dedup_paths(source_paths)
    cal: dict[str, list[str]] = {}
    if calibration_sources:
        for ftype in ("FLAT", "DARK", "BIAS"):
            cleaned = _dedup_paths(calibration_sources.get(ftype))
            if cleaned:
                cal[ftype] = cleaned
    return json.dumps({"lights": lights, "calibration": cal}, ensure_ascii=False)


def _decode_sources_json(
    raw_json: str | None,
    fallback_origin_dir: str = "",
) -> tuple[list[str], dict[str, list[str]]]:
    lights: list[str] = []
    cal: dict[str, list[str]] = {}
    if raw_json and raw_json.strip():
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, list):
                lights = _dedup_paths([str(p) for p in parsed])
            elif isinstance(parsed, dict):
                lights = _dedup_paths(parsed.get("lights") or [])
                raw_cal = parsed.get("calibration") or {}
                if isinstance(raw_cal, dict):
                    for ftype in ("FLAT", "DARK", "BIAS"):
                        vals = _dedup_paths(raw_cal.get(ftype) or [])
                        if vals:
                            cal[ftype] = vals
        except (ValueError, TypeError):
            pass
    if not lights and fallback_origin_dir and fallback_origin_dir.strip():
        lights = [fallback_origin_dir.strip()]
    return lights, cal


def _row_to_session(row: sqlite3.Row) -> SessionRecord:
    col_names = row.keys()
    origin_dir = str(row["origin_dir"])
    raw_sources = str(row["sources_json"]) if "sources_json" in col_names else ""
    source_paths, cal_sources = _decode_sources_json(raw_sources, fallback_origin_dir=origin_dir)
    return SessionRecord(
        id=int(row["id"]),
        name=str(row["name"]),
        target_name=str(row["target_name"]),
        origin_dir=origin_dir,
        destination_dir=str(row["destination_dir"]),
        equipment_profile=str(row["equipment_profile"]),
        notes=str(row["notes"]),
        source_paths=source_paths,
        calibration_sources=cal_sources,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class Database:
    """Manages connections, schema migrations, and core CRUD for skycull.db."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    def _open_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a managed sqlite3 connection that commits or rolls back cleanly."""
        conn = self._open_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> int:
        """Create ./data/skycull.db if needed and run any pending schema migrations."""
        with self.connect() as conn:
            return apply_migrations(conn)

    def get_schema_version(self) -> int:
        """Return the database's current PRAGMA user_version."""
        with self.connect() as conn:
            return get_user_version(conn)

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Read a string setting from app_settings."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
            return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        """Insert or update a string setting in app_settings."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, _utc_now_iso()),
            )

    def create_session(
        self,
        name: str,
        target_name: str = "",
        origin_dir: str = "",
        destination_dir: str = "",
        equipment_profile: str = "",
        notes: str = "",
        source_paths: Sequence[str] | None = None,
        calibration_sources: dict[str, list[str]] | None = None,
    ) -> SessionRecord:
        """Persist a new multi-night imaging session (including all staged source paths)."""
        now = _utc_now_iso()
        dedup_lights = _dedup_paths(source_paths)
        if not dedup_lights and origin_dir.strip():
            dedup_lights = [origin_dir.strip()]
        dedup_cal: dict[str, list[str]] = {}
        if calibration_sources:
            for ftype in ("FLAT", "DARK", "BIAS"):
                vals = _dedup_paths(calibration_sources.get(ftype))
                if vals:
                    dedup_cal[ftype] = vals
        sources_json = _encode_sources_json(dedup_lights, dedup_cal)
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO sessions (
                    name, target_name, origin_dir, destination_dir,
                    equipment_profile, notes, sources_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    target_name,
                    origin_dir,
                    destination_dir,
                    equipment_profile,
                    notes,
                    sources_json,
                    now,
                    now,
                ),
            )
            session_id = int(cursor.lastrowid)

        return SessionRecord(
            id=session_id,
            name=name,
            target_name=target_name,
            origin_dir=origin_dir,
            destination_dir=destination_dir,
            equipment_profile=equipment_profile,
            notes=notes,
            source_paths=dedup_lights,
            calibration_sources=dedup_cal,
            created_at=now,
            updated_at=now,
        )

    def list_sessions(self) -> list[SessionRecord]:
        """List all saved sessions ordered by most recently updated."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC, id DESC"
            ).fetchall()
        return [_row_to_session(row) for row in rows]

    def get_latest_session(self) -> SessionRecord | None:
        """Return the most recently updated session, or None if the database is empty."""
        sessions = self.list_sessions()
        return sessions[0] if sessions else None

    def get_session(self, session_id: int) -> SessionRecord | None:
        """Fetch a single session by ID, or None if not found."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return _row_to_session(row)

    def list_session_summaries(self) -> list[dict[str, Any]]:
        """List saved sessions with aggregated night and frame counts for the Session Browser."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    s.id,
                    s.name,
                    s.target_name,
                    s.origin_dir,
                    s.destination_dir,
                    s.equipment_profile,
                    s.created_at,
                    s.updated_at,
                    COUNT(DISTINCT n.id) AS night_count,
                    GROUP_CONCAT(DISTINCT n.obs_date) AS obs_nights,
                    COUNT(DISTINCT f.id) AS total_frames,
                    SUM(CASE WHEN f.frame_type IN ('LIGHT', 'UNKNOWN') AND f.status = 'ACCEPTED' THEN 1 ELSE 0 END) AS accepted_lights,
                    SUM(CASE WHEN f.frame_type IN ('LIGHT', 'UNKNOWN') AND f.status = 'REJECTED' THEN 1 ELSE 0 END) AS rejected_lights,
                    SUM(CASE WHEN f.frame_type = 'FLAT' THEN 1 ELSE 0 END) AS flat_count,
                    SUM(CASE WHEN f.frame_type = 'DARK' THEN 1 ELSE 0 END) AS dark_count,
                    SUM(CASE WHEN f.frame_type = 'BIAS' THEN 1 ELSE 0 END) AS bias_count
                FROM sessions s
                LEFT JOIN session_nights n ON n.session_id = s.id
                LEFT JOIN frames f ON f.session_id = s.id
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.id DESC
                """
            ).fetchall()

        summaries: list[dict[str, Any]] = []
        for row in rows:
            raw_nights = str(row["obs_nights"] or "")
            sorted_nights = sorted({n.strip() for n in raw_nights.split(",") if n.strip()})
            summaries.append(
                {
                    "id": int(row["id"]),
                    "name": str(row["name"]),
                    "target_name": str(row["target_name"]),
                    "origin_dir": str(row["origin_dir"]),
                    "destination_dir": str(row["destination_dir"]),
                    "equipment_profile": str(row["equipment_profile"]),
                    "created_at": str(row["created_at"]),
                    "updated_at": str(row["updated_at"]),
                    "night_count": int(row["night_count"] or 0),
                    "obs_nights": sorted_nights,
                    "total_frames": int(row["total_frames"] or 0),
                    "accepted_lights": int(row["accepted_lights"] or 0),
                    "rejected_lights": int(row["rejected_lights"] or 0),
                    "flat_count": int(row["flat_count"] or 0),
                    "dark_count": int(row["dark_count"] or 0),
                    "bias_count": int(row["bias_count"] or 0),
                }
            )
        return summaries

    def update_session_metadata(
        self,
        session_id: int,
        *,
        name: str | None = None,
        target_name: str | None = None,
        origin_dir: str | None = None,
        destination_dir: str | None = None,
        equipment_profile: str | None = None,
        source_paths: Sequence[str] | None = None,
        calibration_sources: dict[str, list[str]] | None = None,
    ) -> SessionRecord | None:
        """Update mutable metadata fields (including full source list) on an existing session."""
        now = _utc_now_iso()
        updates = ["updated_at = ?"]
        params: list[Any] = [now]
        if name is not None:
            updates.append("name = ?")
            params.append(name)
        if target_name is not None:
            updates.append("target_name = ?")
            params.append(target_name)
        if origin_dir is not None:
            updates.append("origin_dir = ?")
            params.append(origin_dir)
        if destination_dir is not None:
            updates.append("destination_dir = ?")
            params.append(destination_dir)
        if equipment_profile is not None:
            updates.append("equipment_profile = ?")
            params.append(equipment_profile)
        if source_paths is not None or calibration_sources is not None:
            current = self.get_session(session_id)
            merged_lights = (
                _dedup_paths(source_paths)
                if source_paths is not None
                else (current.source_paths if current is not None else [])
            )
            merged_cal = (
                calibration_sources
                if calibration_sources is not None
                else (current.calibration_sources if current is not None else {})
            )
            updates.append("sources_json = ?")
            params.append(_encode_sources_json(merged_lights, merged_cal))
        params.append(session_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE sessions SET {', '.join(updates)} WHERE id = ?",
                params,
            )
        return self.get_session(session_id)

    def delete_session(self, session_id: int) -> bool:
        """Delete a saved session and cascade-delete its nights, frames, and goals from SQLite."""
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cursor.rowcount > 0

    def list_session_goals(self, session_id: int) -> dict[str, dict[str, Any]]:
        """Return saved per-filter goals for ``session_id`` keyed by filter name."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT filter_name, goal_frames, goal_hours, goal_unit, updated_at
                FROM session_goals
                WHERE session_id = ?
                ORDER BY filter_name ASC
                """,
                (session_id,),
            ).fetchall()
        return {
            str(row["filter_name"]): {
                "filter_name": str(row["filter_name"]),
                "goal_frames": int(row["goal_frames"]),
                "goal_hours": float(row["goal_hours"]),
                "goal_unit": str(row["goal_unit"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in rows
        }

    def upsert_session_goal(
        self,
        session_id: int,
        filter_name: str,
        goal_frames: int,
        goal_hours: float,
        goal_unit: str = "FRAMES",
    ) -> None:
        """Persist or update a filter acquisition goal for ``session_id``."""
        unit = goal_unit.strip().upper()
        if unit not in ("FRAMES", "HOURS"):
            unit = "FRAMES"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO session_goals (
                    session_id, filter_name, goal_frames, goal_hours, goal_unit, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, filter_name) DO UPDATE SET
                    goal_frames = excluded.goal_frames,
                    goal_hours = excluded.goal_hours,
                    goal_unit = excluded.goal_unit,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    filter_name.strip() or "NoFilter",
                    max(1, int(goal_frames)),
                    max(0.1, float(goal_hours)),
                    unit,
                    _utc_now_iso(),
                ),
            )

    def upsert_session_night(
        self,
        session_id: int,
        obs_date: str,
        source_dir: str = "",
        notes: str = "",
    ) -> int:
        """Insert or reuse a session_nights row and return its integer ID."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO session_nights (session_id, obs_date, source_dir, notes)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id, obs_date, source_dir) DO UPDATE SET
                    notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE session_nights.notes END
                """,
                (session_id, obs_date, source_dir, notes),
            )
            row = conn.execute(
                """
                SELECT id FROM session_nights
                WHERE session_id = ? AND obs_date = ? AND source_dir = ?
                """,
                (session_id, obs_date, source_dir),
            ).fetchone()
            return int(row["id"])

    def list_session_nights(self, session_id: int) -> list[dict[str, Any]]:
        """List observation nights recorded for ``session_id`` ordered chronologically."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, session_id, obs_date, source_dir, notes
                FROM session_nights
                WHERE session_id = ?
                ORDER BY obs_date ASC, id ASC
                """,
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_frames(self, frames: Sequence[FrameRecord]) -> list[FrameRecord]:
        """Insert or update a batch of FrameRecords in a single transaction, populating their IDs."""
        if not frames:
            return []
        now = _utc_now_iso()
        session_ids: set[int] = set()
        with self.connect() as conn:
            for frame in frames:
                if frame.session_id is None:
                    raise ValueError("FrameRecord.session_id must be set before persisting.")
                session_ids.add(frame.session_id)
                reasons_json = json.dumps(frame.reject_reasons, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO frames (
                        session_id, night_id, file_path, file_name, frame_type,
                        target_name, filter_name, telescope_name, exposure_s, gain, offset_val,
                        sensor_temp_c, date_obs, obs_night, bayer_pattern,
                        width, height, pixel_scale_arcsec, camera_name, focal_length_mm,
                        rotator_deg, focus_pos, binning, ra_deg, dec_deg, fov_w_deg, fov_h_deg, mosaic_panel,
                        star_count, median_adu, bg_rms, bg_spatial_std, bg_peak_sigma, bg_noise_patchiness,
                        fwhm_px, hfr_px, eccentricity, faint_cloud_score, quality_score, has_satellite_trail,
                        status, status_locked, reject_reasons, analyzed_at
                    )
                    VALUES (
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?
                    )
                    ON CONFLICT(session_id, file_path) DO UPDATE SET
                        night_id = excluded.night_id,
                        file_name = excluded.file_name,
                        frame_type = excluded.frame_type,
                        target_name = excluded.target_name,
                        filter_name = excluded.filter_name,
                        telescope_name = excluded.telescope_name,
                        exposure_s = excluded.exposure_s,
                        gain = excluded.gain,
                        offset_val = excluded.offset_val,
                        sensor_temp_c = excluded.sensor_temp_c,
                        date_obs = excluded.date_obs,
                        obs_night = excluded.obs_night,
                        bayer_pattern = excluded.bayer_pattern,
                        width = excluded.width,
                        height = excluded.height,
                        pixel_scale_arcsec = excluded.pixel_scale_arcsec,
                        camera_name = excluded.camera_name,
                        focal_length_mm = excluded.focal_length_mm,
                        rotator_deg = excluded.rotator_deg,
                        focus_pos = excluded.focus_pos,
                        binning = excluded.binning,
                        ra_deg = excluded.ra_deg,
                        dec_deg = excluded.dec_deg,
                        fov_w_deg = excluded.fov_w_deg,
                        fov_h_deg = excluded.fov_h_deg,
                        mosaic_panel = excluded.mosaic_panel,
                        star_count = excluded.star_count,
                        median_adu = excluded.median_adu,
                        bg_rms = excluded.bg_rms,
                        bg_spatial_std = excluded.bg_spatial_std,
                        bg_peak_sigma = excluded.bg_peak_sigma,
                        bg_noise_patchiness = excluded.bg_noise_patchiness,
                        fwhm_px = excluded.fwhm_px,
                        hfr_px = excluded.hfr_px,
                        eccentricity = excluded.eccentricity,
                        faint_cloud_score = excluded.faint_cloud_score,
                        quality_score = excluded.quality_score,
                        has_satellite_trail = excluded.has_satellite_trail,
                        status = excluded.status,
                        status_locked = excluded.status_locked,
                        reject_reasons = excluded.reject_reasons,
                        analyzed_at = excluded.analyzed_at
                    """,
                    (
                        frame.session_id,
                        frame.night_id,
                        frame.file_path,
                        frame.file_name,
                        frame.frame_type,
                        frame.target_name,
                        frame.filter_name,
                        frame.telescope_name,
                        frame.exposure_s,
                        frame.gain,
                        frame.offset_val,
                        frame.sensor_temp_c,
                        frame.date_obs,
                        frame.obs_night,
                        frame.bayer_pattern,
                        frame.width,
                        frame.height,
                        frame.pixel_scale_arcsec,
                        frame.camera_name,
                        frame.focal_length_mm,
                        frame.rotator_deg,
                        frame.focus_pos,
                        frame.binning,
                        frame.ra_deg,
                        frame.dec_deg,
                        frame.fov_w_deg,
                        frame.fov_h_deg,
                        frame.mosaic_panel,
                        frame.star_count,
                        frame.median_adu,
                        frame.bg_rms,
                        frame.bg_spatial_std,
                        frame.bg_peak_sigma,
                        frame.bg_noise_patchiness,
                        frame.fwhm_px,
                        frame.hfr_px,
                        frame.eccentricity,
                        frame.faint_cloud_score,
                        frame.quality_score,
                        1 if frame.has_satellite_trail else 0,
                        frame.status,
                        1 if frame.status_locked else 0,
                        reasons_json,
                        frame.analyzed_at,
                    ),
                )
                row = conn.execute(
                    "SELECT id FROM frames WHERE session_id = ? AND file_path = ?",
                    (frame.session_id, frame.file_path),
                ).fetchone()
                if row is not None:
                    frame.id = int(row["id"])

            for sid in session_ids:
                conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (now, sid),
                )
        return list(frames)

    def update_frame_statuses(self, frames: Sequence[FrameRecord]) -> None:
        """Persist updated status, status_locked, cloud score, and reject reasons for frames."""
        rows_to_update = [f for f in frames if f.id is not None]
        if not rows_to_update:
            return
        with self.connect() as conn:
            conn.executemany(
                """
                UPDATE frames
                SET status = ?,
                    status_locked = ?,
                    faint_cloud_score = ?,
                    quality_score = ?,
                    reject_reasons = ?,
                    mosaic_panel = ?
                WHERE id = ?
                """,
                [
                    (
                        f.status,
                        1 if f.status_locked else 0,
                        f.faint_cloud_score,
                        f.quality_score,
                        json.dumps(f.reject_reasons, ensure_ascii=False),
                        f.mosaic_panel,
                        f.id,
                    )
                    for f in rows_to_update
                ],
            )

    def list_frames(self, session_id: int) -> list[FrameRecord]:
        """Return all frames belonging to ``session_id`` ordered by observation time/name."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM frames
                WHERE session_id = ?
                ORDER BY date_obs ASC, file_name ASC
                """,
                (session_id,),
            ).fetchall()

        frames: list[FrameRecord] = []
        for row in rows:
            col_names = row.keys()
            try:
                reasons = json.loads(row["reject_reasons"] or "[]")
                if not isinstance(reasons, list):
                    reasons = []
            except json.JSONDecodeError:
                reasons = []
            frames.append(
                FrameRecord(
                    id=int(row["id"]),
                    session_id=int(row["session_id"]),
                    night_id=int(row["night_id"]) if row["night_id"] is not None else None,
                    file_path=str(row["file_path"]),
                    file_name=str(row["file_name"]),
                    frame_type=str(row["frame_type"]),
                    target_name=str(row["target_name"]),
                    filter_name=str(row["filter_name"]),
                    telescope_name=str(row["telescope_name"]) if "telescope_name" in col_names else "",
                    exposure_s=row["exposure_s"],
                    gain=row["gain"],
                    offset_val=row["offset_val"],
                    sensor_temp_c=row["sensor_temp_c"],
                    date_obs=str(row["date_obs"]),
                    obs_night=str(row["obs_night"]) if "obs_night" in col_names else "",
                    bayer_pattern=str(row["bayer_pattern"]) if "bayer_pattern" in col_names else "",
                    width=row["width"],
                    height=row["height"],
                    pixel_scale_arcsec=(
                        row["pixel_scale_arcsec"] if "pixel_scale_arcsec" in col_names else None
                    ),
                    camera_name=str(row["camera_name"]) if "camera_name" in col_names else "",
                    focal_length_mm=row["focal_length_mm"] if "focal_length_mm" in col_names else None,
                    rotator_deg=row["rotator_deg"] if "rotator_deg" in col_names else None,
                    focus_pos=row["focus_pos"] if "focus_pos" in col_names else None,
                    binning=row["binning"] if "binning" in col_names else None,
                    ra_deg=row["ra_deg"] if "ra_deg" in col_names else None,
                    dec_deg=row["dec_deg"] if "dec_deg" in col_names else None,
                    fov_w_deg=row["fov_w_deg"] if "fov_w_deg" in col_names else None,
                    fov_h_deg=row["fov_h_deg"] if "fov_h_deg" in col_names else None,
                    mosaic_panel=str(row["mosaic_panel"]) if "mosaic_panel" in col_names else "",
                    star_count=row["star_count"],
                    median_adu=row["median_adu"],
                    bg_rms=row["bg_rms"],
                    bg_spatial_std=row["bg_spatial_std"] if "bg_spatial_std" in col_names else None,
                    bg_peak_sigma=row["bg_peak_sigma"] if "bg_peak_sigma" in col_names else None,
                    bg_noise_patchiness=(
                        row["bg_noise_patchiness"] if "bg_noise_patchiness" in col_names else None
                    ),
                    fwhm_px=row["fwhm_px"],
                    hfr_px=row["hfr_px"],
                    eccentricity=row["eccentricity"],
                    faint_cloud_score=row["faint_cloud_score"],
                    quality_score=row["quality_score"] if "quality_score" in col_names else None,
                    has_satellite_trail=(
                        bool(row["has_satellite_trail"]) if "has_satellite_trail" in col_names else False
                    ),
                    status=str(row["status"]),
                    status_locked=bool(row["status_locked"]),
                    reject_reasons=[str(r) for r in reasons],
                    analyzed_at=str(row["analyzed_at"]),
                )
            )
        return frames
