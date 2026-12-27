"""Non-destructive batch rename, flat organizer, CSV export, and AstroBin/social summary engine."""

from __future__ import annotations

import csv
import json
import logging
import re
import shutil
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from skycull.core.fits_parser import SUPPORTED_FITS_EXTENSIONS, SUPPORTED_IMAGE_EXTENSIONS
from skycull.core.models import EquipmentProfile, FrameRecord, SessionRecord
from skycull.core.xisf_writer import convert_fits_to_xisf

logger = logging.getLogger("skycull.core.exporter")

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE_RUN_RE = re.compile(r"\s+")
_UNDERSCORE_RUN_RE = re.compile(r"_+")

DEFAULT_RENAME_PATTERN = "{target}_{filter}_{exptime}s_{date}_{seq:03d}"
DEFAULT_FLATS_PATTERN = "Flats/{obs_night}/{filter}"
DEFAULT_CALIBRATION_PATTERN = "{type}"
CALIBRATION_FRAME_TYPES = ("FLAT", "DARK", "BIAS")
_CALIBRATION_TYPE_FOLDERS = {
    "LIGHT": "Lights",
    "UNKNOWN": "Lights",
    "FLAT": "Flats",
    "DARK": "Darks",
    "BIAS": "Bias",
}


@dataclass(slots=True)
class PlannedTransfer:
    """Single dry-run or executed file transfer entry."""

    source: Path
    destination: Path
    frame_id: int | None = None
    frame_type: str = "LIGHT"
    collision_adjusted: bool = False
    convert_to_xisf: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "source": str(self.source),
            "destination": str(self.destination),
            "frame_id": self.frame_id,
            "frame_type": self.frame_type,
            "collision_adjusted": self.collision_adjusted,
            "convert_to_xisf": self.convert_to_xisf,
        }


@dataclass(slots=True)
class ExecutionResult:
    """Summary of a completed batch rename or flat organization operation."""

    mode: str
    operation: str
    total_planned: int
    completed: int
    skipped: int
    manifest_path: Path | None
    transfers: list[PlannedTransfer] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


@dataclass(slots=True)
class FilterIntegration:
    """Per-filter integration statistics for accepted LIGHT frames."""

    filter_name: str
    frame_count: int
    total_seconds: float
    exposure_values_s: list[float]


@dataclass(slots=True)
class PanelIntegration:
    """Per-panel mosaic integration statistics (populated only when >=2 panels exist)."""

    panel_label: str  # e.g. "M 31 — Panel 1"
    accepted_lights: int
    rejected_lights: int
    total_seconds: float


@dataclass(slots=True)
class SessionIntegrationStats:
    """Aggregated session counts, date range, and per-filter (plus optional per-panel) totals."""

    target_name: str
    total_lights: int
    accepted_lights: int
    rejected_lights: int
    flat_count: int
    total_seconds: float
    nights: list[str]
    per_filter: list[FilterIntegration]
    per_panel: list[PanelIntegration] = field(default_factory=list)

    @property
    def total_hours(self) -> float:
        return self.total_seconds / 3600.0

    @property
    def date_range_str(self) -> str:
        if not self.nights:
            return "—"
        if len(self.nights) == 1:
            return self.nights[0]
        return f"{self.nights[0]} to {self.nights[-1]} ({len(self.nights)} nights)"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_token(value: str, fallback: str = "Unknown") -> str:
    """Sanitize a filename/folder token for cross-platform safety (Windows/macOS/Linux)."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", str(value or "").strip())
    cleaned = _WHITESPACE_RUN_RE.sub("_", cleaned)
    cleaned = _UNDERSCORE_RUN_RE.sub("_", cleaned)
    cleaned = cleaned.strip(" ._")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned


def _format_exposure_token(exposure_s: float | None) -> str:
    if exposure_s is None:
        return "0"
    if float(exposure_s).is_integer():
        return str(int(round(exposure_s)))
    return f"{exposure_s:g}"


def _resolve_telescope_token(frame: FrameRecord, telescope_name: str = "") -> str:
    """Resolve a filename-safe telescope token from Equipment Profile first, then FITS/XISF TELESCOP."""
    raw = (telescope_name or "").strip() or (frame.telescope_name or "").strip()
    if not raw:
        return ""
    return sanitize_token(raw, "")


def _prefix_telescope(filename: str, scope_token: str) -> str:
    """Prepend ``<scope_token>_`` to ``filename`` unless already present."""
    if not scope_token:
        return filename
    if filename.lower().startswith(f"{scope_token.lower()}_"):
        return filename
    return f"{scope_token}_{filename}"


def _build_frame_tokens(
    frame: FrameRecord,
    seq: int,
    telescope_name: str = "",
) -> dict[str, object]:
    night = frame.obs_night or (frame.date_obs[:10] if frame.date_obs else "UnknownDate")
    exp_str = _format_exposure_token(frame.exposure_s)
    temp_str = f"{frame.sensor_temp_c:.1f}C" if frame.sensor_temp_c is not None else "NA"
    gain_str = f"{frame.gain:g}" if frame.gain is not None else "NA"
    source_ext = Path(frame.file_name or frame.file_path).suffix or ".fits"
    scope_tok = _resolve_telescope_token(frame, telescope_name) or "UnknownScope"

    return {
        "target": sanitize_token(frame.target_name, "UnknownTarget"),
        "filter": sanitize_token(frame.filter_name, "NoFilter"),
        "telescope": scope_tok,
        "type": _CALIBRATION_TYPE_FOLDERS.get(frame.frame_type.upper(), sanitize_token(frame.frame_type, "Other")),
        "frame_type": sanitize_token(frame.frame_type.upper(), "LIGHT"),
        "exptime": sanitize_token(exp_str, "0"),
        "exposure": sanitize_token(exp_str, "0"),
        "date": sanitize_token(night, "UnknownDate"),
        "obs_night": sanitize_token(night, "UnknownDate"),
        "night": sanitize_token(night, "UnknownDate"),
        "temp": sanitize_token(temp_str, "NA"),
        "gain": sanitize_token(gain_str, "NA"),
        "ext": source_ext.lstrip("."),
        "seq": seq,
    }


def render_rename_filename(
    frame: FrameRecord,
    pattern: str,
    seq: int,
    telescope_name: str = "",
    include_telescope: bool = False,
) -> str:
    """Render a sanitized target filename for ``frame`` using ``pattern`` and 1-based ``seq``."""
    raw_pattern = pattern.strip() or DEFAULT_RENAME_PATTERN
    tokens = _build_frame_tokens(frame, seq=seq, telescope_name=telescope_name)
    try:
        rendered = raw_pattern.format(**tokens)
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError(f"Invalid rename pattern '{raw_pattern}': {exc}") from exc

    # Ensure single filename (never allow pattern to escape destination directory)
    base_name = Path(rendered).name
    safe_name = sanitize_token(base_name, f"frame_{seq:03d}")

    if include_telescope and "{telescope}" not in raw_pattern:
        scope_tok = _resolve_telescope_token(frame, telescope_name)
        safe_name = _prefix_telescope(safe_name, scope_tok)

    source_suffix = Path(frame.file_name or frame.file_path).suffix or ".fits"
    if Path(safe_name).suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
        safe_name = f"{safe_name}{source_suffix}"
    return safe_name


def _resolve_unique_destination(
    dest: Path,
    reserved_lower: set[str],
) -> tuple[Path, bool]:
    """Return a collision-free destination path without overwriting existing or reserved files."""
    candidate = dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 1
    adjusted = False

    while candidate.exists() or str(candidate.resolve()).lower() in reserved_lower:
        adjusted = True
        candidate = parent / f"{stem}_{counter}{suffix}"
        counter += 1

    reserved_lower.add(str(candidate.resolve()).lower())
    return candidate, adjusted


def plan_batch_rename(
    frames: Sequence[FrameRecord],
    destination_dir: str | Path,
    pattern: str = DEFAULT_RENAME_PATTERN,
    only_accepted: bool | None = None,
    keep_original_names: bool = False,
    status_filter: str = "ACCEPTED",
    auto_sort_subfolders: bool = False,
    telescope_name: str = "",
    include_telescope: bool = False,
) -> list[PlannedTransfer]:
    """Build a collision-safe dry-run preview mapping for LIGHT frames.

    - ``status_filter``: ``"ACCEPTED"``, ``"ALL"``, or ``"REJECTED"`` (if ``only_accepted``
      is explicitly passed, ``True`` maps to ``"ACCEPTED"`` and ``False`` maps to ``"ALL"``).
    - ``keep_original_names``: preserves source filenames with collision safety (optionally
      prefixed with the sanitized telescope name when ``include_telescope=True``).
    - ``auto_sort_subfolders``: places light frames into ``Destination/Lights/``.
    """
    effective_filter = status_filter.strip().upper()
    if only_accepted is True:
        effective_filter = "ACCEPTED"
    elif only_accepted is False:
        effective_filter = "ALL"

    dest_root = Path(destination_dir).resolve()
    target_dir = (dest_root / "Lights") if auto_sort_subfolders else dest_root

    candidates: list[FrameRecord] = []
    for f in frames:
        if f.frame_type not in ("LIGHT", "UNKNOWN") or not f.file_path:
            continue
        if effective_filter == "ACCEPTED" and f.status != "ACCEPTED":
            continue
        if effective_filter == "REJECTED" and f.status != "REJECTED":
            continue
        candidates.append(f)

    reserved_lower: set[str] = set()
    plan: list[PlannedTransfer] = []
    for seq, frame in enumerate(candidates, start=1):
        source = Path(frame.file_path).resolve()
        if keep_original_names:
            filename = source.name
            if include_telescope:
                scope_tok = _resolve_telescope_token(frame, telescope_name)
                filename = _prefix_telescope(filename, scope_tok)
        else:
            filename = render_rename_filename(
                frame,
                pattern=pattern,
                seq=seq,
                telescope_name=telescope_name,
                include_telescope=include_telescope,
            )
        raw_dest = target_dir / filename
        unique_dest, adjusted = _resolve_unique_destination(raw_dest, reserved_lower)
        plan.append(
            PlannedTransfer(
                source=source,
                destination=unique_dest,
                frame_id=frame.id,
                frame_type=frame.frame_type,
                collision_adjusted=adjusted,
            )
        )
    return plan


def _render_subfolder_parts(
    frame: FrameRecord,
    subfolder_pattern: str,
    telescope_name: str = "",
) -> list[str]:
    raw = subfolder_pattern.strip() or DEFAULT_CALIBRATION_PATTERN
    tokens = _build_frame_tokens(frame, seq=1, telescope_name=telescope_name)
    # Dark and Bias frames typically have no filter; omit trailing empty filter folder cleanly
    if frame.frame_type.upper() in ("DARK", "BIAS") and not (frame.filter_name or "").strip():
        tokens["filter"] = ""
    try:
        rendered = raw.format(**tokens)
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError(f"Invalid calibration subfolder pattern '{raw}': {exc}") from exc

    parts: list[str] = []
    for segment in re.split(r"[\\/]+", rendered):
        seg = segment.strip()
        if not seg or seg in (".", ".."):
            continue
        parts.append(sanitize_token(seg, "Calibration"))
    return parts or ["Calibration"]


def plan_calibration_organization(
    frames: Sequence[FrameRecord],
    destination_dir: str | Path,
    subfolder_pattern: str = DEFAULT_CALIBRATION_PATTERN,
    frame_types: Sequence[str] = CALIBRATION_FRAME_TYPES,
    convert_to_xisf: bool = False,
    telescope_name: str = "",
    include_telescope_in_name: bool = False,
    exclude_rejected: bool = True,
) -> list[PlannedTransfer]:
    """Build a collision-safe dry-run preview mapping for FLAT, DARK, and BIAS frames.

    When ``convert_to_xisf=True``, FITS calibration frames (``.fit``, ``.fits``, ``.fts``)
    are planned with a ``.xisf`` output filename so they convert on export while keeping
    original source files untouched. Existing ``.xisf`` calibration frames are copied/moved
    directly without re-conversion. When ``include_telescope_in_name=True``, the sanitized
    telescope name (Equipment Profile or FITS/XISF ``TELESCOP`` header) is prepended to the
    destination filename. When ``exclude_rejected=True`` (default), calibration frames
    marked ``REJECTED`` (e.g. unmatched flats from Smart Flat Matching) are excluded.
    """
    allowed = {t.upper() for t in frame_types}
    cal_frames = [
        f
        for f in frames
        if f.frame_type.upper() in allowed
        and f.file_path
        and (not exclude_rejected or f.status.upper() != "REJECTED")
    ]
    if not cal_frames:
        return []

    dest_root = Path(destination_dir).resolve()
    reserved_lower: set[str] = set()
    plan: list[PlannedTransfer] = []
    for frame in cal_frames:
        source = Path(frame.file_path).resolve()
        parts = _render_subfolder_parts(
            frame,
            subfolder_pattern,
            telescope_name=telescope_name,
        )
        target_dir = dest_root.joinpath(*parts)
        target_name = sanitize_token(source.name, "calibration.fits")
        if include_telescope_in_name:
            scope_tok = _resolve_telescope_token(frame, telescope_name)
            target_name = _prefix_telescope(target_name, scope_tok)
        should_convert = bool(
            convert_to_xisf and source.suffix.lower() in SUPPORTED_FITS_EXTENSIONS
        )
        if should_convert:
            target_name = Path(target_name).with_suffix(".xisf").name
        raw_dest = target_dir / target_name
        unique_dest, adjusted = _resolve_unique_destination(raw_dest, reserved_lower)
        plan.append(
            PlannedTransfer(
                source=source,
                destination=unique_dest,
                frame_id=frame.id,
                frame_type=frame.frame_type.upper(),
                collision_adjusted=adjusted,
                convert_to_xisf=should_convert,
            )
        )
    return plan


def plan_flat_organization(
    frames: Sequence[FrameRecord],
    destination_dir: str | Path,
    subfolder_pattern: str = DEFAULT_FLATS_PATTERN,
) -> list[PlannedTransfer]:
    """Build a collision-safe dry-run preview mapping for FLAT frames."""
    return plan_calibration_organization(
        frames=frames,
        destination_dir=destination_dir,
        subfolder_pattern=subfolder_pattern,
        frame_types=("FLAT",),
    )


def _write_operation_manifest(
    manifest_dir: Path,
    operation: str,
    mode: str,
    transfers: Sequence[PlannedTransfer],
    errors: Sequence[str],
) -> Path:
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / f"skycull_{operation}_{_utc_stamp()}.json"
    payload = {
        "operation": operation,
        "mode": mode,
        "executed_at": _utc_iso(),
        "completed_count": len(transfers),
        "error_count": len(errors),
        "transfers": [t.to_dict() for t in transfers],
        "errors": list(errors),
    }
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest_path


def execute_transfers(
    transfers: Sequence[PlannedTransfer],
    mode: str = "COPY",
    manifest_dir: Path | None = None,
    operation: str = "batch_rename",
) -> ExecutionResult:
    """Execute planned Copy or Move transfers safely without overwriting existing files."""
    normalized_mode = mode.strip().upper()
    if normalized_mode not in ("COPY", "MOVE"):
        raise ValueError(f"Unsupported transfer mode '{mode}'. Expected 'COPY' or 'MOVE'.")

    if not transfers:
        return ExecutionResult(
            mode=normalized_mode,
            operation=operation,
            total_planned=0,
            completed=0,
            skipped=0,
            manifest_path=None,
            transfers=[],
            errors=[],
            message="No files to transfer.",
        )

    completed_transfers: list[PlannedTransfer] = []
    errors: list[str] = []
    reserved_lower: set[str] = set()

    for item in transfers:
        src = Path(item.source)
        if not src.is_file():
            errors.append(f"Source missing: {src}")
            continue

        dst, adjusted_now = _resolve_unique_destination(Path(item.destination), reserved_lower)
        if src.resolve() == dst.resolve():
            continue

        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if item.convert_to_xisf:
                # Non-destructive conversion: write XISF 1.0 to dst, leave raw FITS source untouched
                convert_fits_to_xisf(src, dst)
            elif normalized_mode == "COPY":
                shutil.copy2(src, dst)
            else:
                shutil.move(str(src), str(dst))
            completed_transfers.append(
                PlannedTransfer(
                    source=src,
                    destination=dst,
                    frame_id=item.frame_id,
                    frame_type=item.frame_type,
                    collision_adjusted=item.collision_adjusted or adjusted_now,
                    convert_to_xisf=item.convert_to_xisf,
                )
            )
        except (OSError, ValueError) as exc:
            errors.append(f"{src.name}: {exc}")

    manifest_path: Path | None = None
    if manifest_dir is not None and (completed_transfers or errors):
        manifest_path = _write_operation_manifest(
            Path(manifest_dir),
            operation=operation,
            mode=normalized_mode,
            transfers=completed_transfers,
            errors=errors,
        )

    skipped = len(transfers) - len(completed_transfers)
    verb = "Copied" if normalized_mode == "COPY" else "Moved"
    msg = f"{verb} {len(completed_transfers)}/{len(transfers)} file(s)."
    if manifest_path is not None:
        msg += f" Manifest: {manifest_path.name}"
    logger.info("Operation '%s' (%s): %s", operation, normalized_mode, msg)

    return ExecutionResult(
        mode=normalized_mode,
        operation=operation,
        total_planned=len(transfers),
        completed=len(completed_transfers),
        skipped=skipped,
        manifest_path=manifest_path,
        transfers=completed_transfers,
        errors=errors,
        message=msg,
    )


def organize_calibration_frames(
    frames: Sequence[FrameRecord],
    destination_dir: str | Path,
    subfolder_pattern: str = DEFAULT_CALIBRATION_PATTERN,
    mode: str = "COPY",
    manifest_dir: Path | None = None,
    frame_types: Sequence[str] = CALIBRATION_FRAME_TYPES,
    convert_to_xisf: bool = False,
    telescope_name: str = "",
    include_telescope_in_name: bool = False,
    exclude_rejected: bool = True,
) -> ExecutionResult:
    """Plan and execute Calibration frame (FLAT/DARK/BIAS) organization with graceful zero-frame no-op."""
    plan = plan_calibration_organization(
        frames=frames,
        destination_dir=destination_dir,
        subfolder_pattern=subfolder_pattern,
        frame_types=frame_types,
        convert_to_xisf=convert_to_xisf,
        telescope_name=telescope_name,
        include_telescope_in_name=include_telescope_in_name,
        exclude_rejected=exclude_rejected,
    )
    if not plan:
        return ExecutionResult(
            mode=mode.strip().upper() or "COPY",
            operation="organize_calibration",
            total_planned=0,
            completed=0,
            skipped=0,
            manifest_path=None,
            transfers=[],
            errors=[],
            message="No calibration frames found in the current session (0 flats, 0 darks, 0 biases) — nothing to organize.",
        )
    return execute_transfers(
        plan,
        mode=mode,
        manifest_dir=manifest_dir,
        operation="organize_calibration",
    )


def organize_flats(
    frames: Sequence[FrameRecord],
    destination_dir: str | Path,
    subfolder_pattern: str = DEFAULT_FLATS_PATTERN,
    mode: str = "COPY",
    manifest_dir: Path | None = None,
) -> ExecutionResult:
    """Plan and execute Flat frame organization, gracefully no-oping when zero flats exist."""
    plan = plan_flat_organization(
        frames=frames,
        destination_dir=destination_dir,
        subfolder_pattern=subfolder_pattern,
    )
    if not plan:
        return ExecutionResult(
            mode=mode.strip().upper() or "COPY",
            operation="organize_flats",
            total_planned=0,
            completed=0,
            skipped=0,
            manifest_path=None,
            transfers=[],
            errors=[],
            message="No FLAT frames found in the current session (0 flats) — nothing to organize.",
        )
    return execute_transfers(
        plan,
        mode=mode,
        manifest_dir=manifest_dir,
        operation="organize_flats",
    )


def _build_session_night_summary_rows(
    frames: Sequence[FrameRecord],
) -> tuple[list[str], list[list[object]]]:
    headers = [
        "obs_night",
        "filter",
        "total_lights",
        "accepted_lights",
        "rejected_lights",
        "accepted_exposure_s",
        "accepted_exposure_min",
        "accepted_exposure_hr",
        "median_stars",
        "median_fwhm_px",
        "median_cloud_score",
        "median_quality_score",
    ]
    night_groups: dict[tuple[str, str], list[FrameRecord]] = defaultdict(list)
    for frame in frames:
        if frame.frame_type not in ("LIGHT", "UNKNOWN"):
            continue
        night = frame.obs_night or (frame.date_obs[:10] if frame.date_obs else "UNKNOWN")
        flt = frame.filter_name or "NoFilter"
        night_groups[(night, flt)].append(frame)

    rows: list[list[object]] = []
    for (night, flt), grp in sorted(night_groups.items()):
        acc = [f for f in grp if f.status == "ACCEPTED"]
        rej = [f for f in grp if f.status == "REJECTED"]
        exp_s = sum(float(f.exposure_s or 0.0) for f in acc)
        stars_vals = [float(f.star_count) for f in acc if f.star_count is not None]
        fwhm_vals = [float(f.fwhm_px) for f in acc if f.fwhm_px is not None]
        cloud_vals = [
            float(f.faint_cloud_score) for f in acc if f.faint_cloud_score is not None
        ]
        qual_vals = [
            float(f.quality_score) for f in acc if f.quality_score is not None
        ]
        rows.append(
            [
                night,
                flt,
                len(grp),
                len(acc),
                len(rej),
                round(exp_s, 1),
                round(exp_s / 60.0, 2),
                round(exp_s / 3600.0, 4),
                round(float(np.median(stars_vals)), 1) if stars_vals else "",
                round(float(np.median(fwhm_vals)), 2) if fwhm_vals else "",
                round(float(np.median(cloud_vals)), 2) if cloud_vals else "",
                round(float(np.median(qual_vals)), 1) if qual_vals else "",
            ]
        )
    return headers, rows


def summary_csv_path_for(metrics_csv_path: str | Path) -> Path:
    """Return the companion ``*_summary.csv`` path for a given metrics CSV output path."""
    dest = Path(metrics_csv_path)
    return dest.with_name(f"{dest.stem}_summary{dest.suffix or '.csv'}")


def export_metrics_csv(
    frames: Sequence[FrameRecord],
    output_path: str | Path,
    session: SessionRecord | None = None,
    *,
    include_summary_footer: bool = False,
    write_separate_summary: bool = True,
) -> Path:
    """Export strictly tabular, machine-readable frame metrics (with ``quality_score``) to UTF-8 CSV.

    By default (``include_summary_footer=False``, ``write_separate_summary=True``), the main
    CSV contains ONLY clean per-frame rows so pandas/Excel parse every numeric column cleanly,
    and per-night summaries are written to a companion ``<stem>_summary.csv`` file.
    """
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    frame_headers = [
        "file_name",
        "file_path",
        "frame_type",
        "obs_night",
        "date_obs",
        "target",
        "mosaic_panel",
        "filter",
        "exposure_s",
        "gain",
        "offset",
        "sensor_temp_c",
        "star_count",
        "median_adu",
        "bg_rms",
        "bg_noise_patchiness",
        "fwhm_px",
        "hfr_px",
        "eccentricity",
        "faint_cloud_score",
        "quality_score",
        "status",
        "status_locked",
        "reject_reasons",
    ]

    summary_headers, summary_rows = _build_session_night_summary_rows(frames)

    with dest.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(frame_headers)
        for frame in frames:
            writer.writerow(
                [
                    frame.file_name,
                    frame.file_path,
                    frame.frame_type,
                    frame.obs_night,
                    frame.date_obs,
                    frame.target_name,
                    frame.mosaic_panel,
                    frame.filter_name,
                    frame.exposure_s if frame.exposure_s is not None else "",
                    frame.gain if frame.gain is not None else "",
                    frame.offset_val if frame.offset_val is not None else "",
                    frame.sensor_temp_c if frame.sensor_temp_c is not None else "",
                    frame.star_count if frame.star_count is not None else "",
                    frame.median_adu if frame.median_adu is not None else "",
                    frame.bg_rms if frame.bg_rms is not None else "",
                    frame.bg_noise_patchiness if frame.bg_noise_patchiness is not None else "",
                    frame.fwhm_px if frame.fwhm_px is not None else "",
                    frame.hfr_px if frame.hfr_px is not None else "",
                    frame.eccentricity if frame.eccentricity is not None else "",
                    frame.faint_cloud_score if frame.faint_cloud_score is not None else "",
                    frame.quality_score if frame.quality_score is not None else "",
                    frame.status,
                    "1" if frame.status_locked else "0",
                    "; ".join(frame.reject_reasons),
                ]
            )

        if include_summary_footer:
            writer.writerow([])
            session_label = session.name if session is not None else "Current Session"
            writer.writerow(["SESSION_NIGHT_SUMMARY", session_label])
            writer.writerow(summary_headers)
            for s_row in summary_rows:
                writer.writerow(s_row)

    if write_separate_summary:
        sum_dest = summary_csv_path_for(dest)
        with sum_dest.open("w", newline="", encoding="utf-8") as sfh:
            swriter = csv.writer(sfh)
            swriter.writerow(summary_headers)
            for s_row in summary_rows:
                swriter.writerow(s_row)

    logger.info("Exported metrics CSV (%d frames) to %s", len(frames), dest)
    return dest


def compute_integration_stats(
    frames: Sequence[FrameRecord],
    session: SessionRecord | None = None,
) -> SessionIntegrationStats:
    """Compute accepted/rejected counts, observing night range, and per-filter integration totals."""
    lights = [f for f in frames if f.frame_type in ("LIGHT", "UNKNOWN")]
    accepted = [f for f in lights if f.status == "ACCEPTED"]
    rejected = [f for f in lights if f.status == "REJECTED"]
    flats = [f for f in frames if f.frame_type == "FLAT"]

    target = ""
    for frame in accepted or lights:
        if frame.target_name:
            target = frame.target_name
            break
    if not target and session is not None and session.target_name:
        target = session.target_name
    if not target:
        target = "TBD"

    nights_set: set[str] = set()
    by_filter: dict[str, list[FrameRecord]] = defaultdict(list)
    for frame in accepted:
        flt = frame.filter_name or "NoFilter"
        by_filter[flt].append(frame)
        night = frame.obs_night or (frame.date_obs[:10] if frame.date_obs else "")
        if night and night != "UNKNOWN":
            nights_set.add(night)

    if not nights_set:
        for frame in lights:
            night = frame.obs_night or (frame.date_obs[:10] if frame.date_obs else "")
            if night and night != "UNKNOWN":
                nights_set.add(night)

    per_filter: list[FilterIntegration] = []
    for flt in sorted(by_filter.keys()):
        grp = by_filter[flt]
        total_s = sum(float(f.exposure_s or 0.0) for f in grp)
        unique_exps = sorted({round(float(f.exposure_s), 2) for f in grp if f.exposure_s is not None})
        per_filter.append(
            FilterIntegration(
                filter_name=flt,
                frame_count=len(grp),
                total_seconds=total_s,
                exposure_values_s=unique_exps,
            )
        )

    total_seconds = sum(item.total_seconds for item in per_filter)

    # Multi-panel mosaic breakdown (only populated when >=2 panels are detected; single-panel stays empty)
    by_panel: dict[str, list[FrameRecord]] = defaultdict(list)
    for frame in lights:
        panel = (frame.mosaic_panel or "").strip()
        if panel:
            tgt = (frame.target_name or target or "").strip()
            lbl = f"{tgt} — {panel}" if tgt else panel
            by_panel[lbl].append(frame)

    per_panel: list[PanelIntegration] = []
    if len(by_panel) >= 2:
        for lbl in sorted(by_panel.keys()):
            grp = by_panel[lbl]
            acc_grp = [f for f in grp if f.status == "ACCEPTED"]
            rej_grp = [f for f in grp if f.status == "REJECTED"]
            per_panel.append(
                PanelIntegration(
                    panel_label=lbl,
                    accepted_lights=len(acc_grp),
                    rejected_lights=len(rej_grp),
                    total_seconds=sum(float(f.exposure_s or 0.0) for f in acc_grp),
                )
            )

    return SessionIntegrationStats(
        target_name=target,
        total_lights=len(lights),
        accepted_lights=len(accepted),
        rejected_lights=len(rejected),
        flat_count=len(flats),
        total_seconds=total_seconds,
        nights=sorted(nights_set),
        per_filter=per_filter,
        per_panel=per_panel,
    )


def _format_duration_hm(total_seconds: float) -> str:
    total_minutes = int(round(total_seconds / 60.0))
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m ({total_seconds / 3600.0:.2f}h)"
    return f"{minutes}m ({total_seconds / 3600.0:.2f}h)"


def format_session_summary(
    frames: Sequence[FrameRecord],
    profile: EquipmentProfile | None = None,
    session: SessionRecord | None = None,
) -> str:
    """Unified session summary formatter (target, dates, counts, integration per filter, gear)."""
    return format_astrobin_summary(frames, profile=profile, session=session)


def format_astrobin_summary(
    frames: Sequence[FrameRecord],
    profile: EquipmentProfile | None = None,
    session: SessionRecord | None = None,
) -> str:
    """Format an AstroBin-ready acquisition & equipment summary for clipboard copy."""
    stats = compute_integration_stats(frames, session=session)
    gear = profile or EquipmentProfile()

    lines = [
        f"Target: {stats.target_name}",
        f"Observing Dates: {stats.date_range_str}",
        (
            f"Total Integration: {_format_duration_hm(stats.total_seconds)} "
            f"[{stats.accepted_lights} accepted / {stats.rejected_lights} rejected]"
        ),
        "Integration by Filter:",
    ]
    if stats.per_filter:
        for item in stats.per_filter:
            if len(item.exposure_values_s) == 1:
                exp_label = f"{_format_exposure_token(item.exposure_values_s[0])}s"
                lines.append(
                    f"  - {item.filter_name}: {item.frame_count} × {exp_label} "
                    f"({_format_duration_hm(item.total_seconds)})"
                )
            else:
                lines.append(
                    f"  - {item.filter_name}: {item.frame_count} frames "
                    f"({_format_duration_hm(item.total_seconds)})"
                )
    else:
        lines.append("  - (No accepted frames loaded yet)")

    if stats.per_panel:
        lines.append("Integration by Mosaic Panel:")
        for p_item in stats.per_panel:
            lines.append(
                f"  - {p_item.panel_label}: {_format_duration_hm(p_item.total_seconds)} "
                f"[{p_item.accepted_lights} accepted / {p_item.rejected_lights} rejected]"
            )

    lines.extend(
        [
            "",
            f"Equipment Profile: {gear.name}",
            f"  Telescope: {gear.telescope or '—'}",
            f"  Camera: {gear.camera or '—'}",
            f"  Mount: {gear.mount or '—'}",
            f"  Guiding: {gear.guiding or '—'}",
            f"  Filters: {gear.filters or '—'}",
        ]
    )
    if gear.focal_length_mm:
        lines.append(f"  Focal Length: {gear.focal_length_mm} mm")
    if gear.accessories:
        lines.append(f"  Accessories: {gear.accessories}")
    return "\n".join(lines)


def format_social_summary(
    frames: Sequence[FrameRecord],
    profile: EquipmentProfile | None = None,
    session: SessionRecord | None = None,
) -> str:
    """Format a concise social media caption summary for clipboard copy."""
    stats = compute_integration_stats(frames, session=session)
    gear = profile or EquipmentProfile()

    lines = [
        (
            f"{stats.target_name} — {_format_duration_hm(stats.total_seconds)} total integration "
            f"({stats.accepted_lights} kept / {stats.rejected_lights} culled)"
        ),
        f"Dates: {stats.date_range_str}",
    ]
    if stats.per_filter:
        parts = []
        for item in stats.per_filter:
            if len(item.exposure_values_s) == 1:
                exp_label = f"{_format_exposure_token(item.exposure_values_s[0])}s"
                parts.append(f"{item.filter_name}: {item.frame_count}×{exp_label} ({item.total_seconds / 60.0:.0f}m)")
            else:
                parts.append(f"{item.filter_name}: {item.frame_count}f ({item.total_seconds / 60.0:.0f}m)")
        lines.append("Filters: " + ", ".join(parts))

    if stats.per_panel:
        p_parts = [
            f"{p.panel_label}: {p.accepted_lights}f ({p.total_seconds / 60.0:.0f}m)"
            for p in stats.per_panel
        ]
        lines.append("Panels: " + ", ".join(p_parts))

    gear_parts = [
        p
        for p in (gear.telescope, gear.camera, gear.mount, gear.filters)
        if p and p.strip()
    ]
    if gear_parts:
        lines.append("Gear: " + " | ".join(gear_parts))
    else:
        lines.append(f"Profile: {gear.name}")
    return "\n".join(lines)
