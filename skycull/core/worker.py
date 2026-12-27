"""Background QThread workers for non-blocking FITS analysis, thumbnail caching, and file transfers."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
import logging
import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from skycull.core.analyzer import (
    analyze_fits_file,
    compute_relative_cloud_scores,
    evaluate_thresholds,
)
from skycull.core.exporter import (
    ExecutionResult,
    PlannedTransfer,
    _resolve_unique_destination,
    _write_operation_manifest,
)
from skycull.core.fits_parser import (
    auto_stretch_image,
    build_auto_session_name,
    discover_fits_files,
    group_frames_by_night,
)
from skycull.core.flat_matcher import match_calibration_to_lights
from skycull.core.models import FrameRecord, SessionRecord, ThresholdConfig
from skycull.core.xisf_writer import convert_fits_to_xisf
from skycull.db.database import Database

logger = logging.getLogger("skycull.core.worker")


def recommended_analysis_workers(total_items: int, requested: int | None = None) -> int:
    """Choose a safe multi-core CPU thread count (leaves 1 core for UI, capped at 8 for RAM/IO)."""
    item_cap = max(1, int(total_items))
    if requested is not None:
        return max(1, min(int(requested), item_cap))
    cpus = os.cpu_count() or 1
    default_workers = max(1, min(8, cpus - 1 if cpus > 1 else 1))
    return min(default_workers, item_cap)


def _analyze_and_thumbnail(
    file_path: Path,
    forced_type: str | None,
    thumbnail_max_dim: int,
) -> tuple[FrameRecord | None, np.ndarray | None]:
    """Worker helper: analyze one FITS/XISF file and immediately release raw pixel memory."""
    try:
        record, raw_data = analyze_fits_file(
            file_path,
            forced_frame_type=forced_type,
        )
    except Exception as exc:
        logger.warning("Failed to analyze image '%s': %s", file_path, exc)
        return None, None

    thumb: np.ndarray | None = None
    if raw_data is not None:
        try:
            thumb = auto_stretch_image(
                raw_data,
                bayer_pattern=record.bayer_pattern,
                max_dim=thumbnail_max_dim,
                stf=True,
            )
        except Exception as exc:
            logger.warning("Thumbnail generation failed for '%s': %s", file_path, exc)
    return record, thumb


def thumbnail_cache_path(cache_dir: Path, session_id: int, frame_id: int) -> Path:
    """Return the local PNG path for a cached filmstrip thumbnail."""
    return Path(cache_dir) / "thumbs" / f"session_{session_id}" / f"frame_{frame_id}.png"


def save_thumbnail_to_cache(
    cache_dir: Path,
    session_id: int,
    frame_id: int,
    thumb_u8: np.ndarray,
) -> Path | None:
    """Persist a compact grayscale PNG thumbnail inside ./data/cache/thumbs/."""
    try:
        arr = np.ascontiguousarray(thumb_u8, dtype=np.uint8)
        h, w = arr.shape[:2]
        out_path = thumbnail_cache_path(cache_dir, session_id, frame_id)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        qimg = QImage(arr.tobytes(), w, h, w, QImage.Format.Format_Grayscale8)
        if qimg.save(str(out_path), "PNG"):
            return out_path
    except Exception as exc:
        logger.debug("Failed to cache thumbnail for frame %s: %s", frame_id, exc)
    return None


def load_session_thumbnails_from_cache(
    cache_dir: Path,
    session_id: int,
    frame_ids: Sequence[int],
) -> dict[int, Path]:
    """Return existing cached PNG thumbnail paths keyed by frame_id."""
    found: dict[int, Path] = {}
    session_dir = Path(cache_dir) / "thumbs" / f"session_{session_id}"
    if not session_dir.is_dir():
        return found
    for fid in frame_ids:
        path = session_dir / f"frame_{fid}.png"
        if path.is_file():
            found[fid] = path
    return found


def delete_session_thumbnail_cache(cache_dir: Path, session_id: int) -> None:
    """Remove cached thumbnails belonging to a deleted session."""
    session_dir = Path(cache_dir) / "thumbs" / f"session_{session_id}"
    if session_dir.is_dir():
        shutil.rmtree(session_dir, ignore_errors=True)


class FitsAnalysisWorker(QThread):
    """Runs FITS discovery, SEP analysis, thumbnail generation, and SQLite persistence off the UI thread."""

    progress = Signal(int, int, str)  # current, total, status_text
    frame_analyzed = Signal(object, object)  # FrameRecord, uint8 thumbnail ndarray | None
    finished_batch = Signal(object, list, object, object)  # SessionRecord, list[FrameRecord], thumbs_by_id, EffectiveThresholds
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self,
        input_paths: Sequence[str | Path],
        db_path: Path,
        session_name: str,
        origin_dir: str,
        destination_dir: str,
        equipment_profile: str,
        threshold_config: ThresholdConfig,
        auto_name_session: bool = True,
        cache_dir: Path | None = None,
        thumbnail_max_dim: int = 160,
        calibration_paths: Mapping[str, Sequence[str | Path]] | None = None,
        source_paths: Sequence[str | Path] | None = None,
        calibration_sources: Mapping[str, Sequence[str | Path]] | None = None,
        existing_session: SessionRecord | None = None,
        existing_frames: Sequence[FrameRecord] | None = None,
        auto_match_calibration: bool = False,
        auto_match_flats: bool = False,
        max_workers: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._input_paths = [Path(p) for p in input_paths]
        self._calibration_paths: dict[str, list[Path]] = {}
        if calibration_paths:
            for ftype in ("FLAT", "DARK", "BIAS"):
                raw_paths = calibration_paths.get(ftype) or ()
                cleaned = [Path(p) for p in raw_paths if str(p).strip()]
                if cleaned:
                    self._calibration_paths[ftype] = cleaned
        self._source_paths: list[str] = self._normalize_source_list(
            source_paths if source_paths is not None else self._input_paths
        )
        self._calibration_sources: dict[str, list[str]] = {}
        cal_src_input = calibration_sources if calibration_sources is not None else self._calibration_paths
        for ftype in ("FLAT", "DARK", "BIAS"):
            norm_cal = self._normalize_source_list(cal_src_input.get(ftype) or ())
            if norm_cal:
                self._calibration_sources[ftype] = norm_cal
        self._db_path = Path(db_path)
        self._session_name = session_name.strip() or "Untitled Session"
        self._auto_name_session = auto_name_session
        self._origin_dir = origin_dir
        self._destination_dir = destination_dir
        self._equipment_profile = equipment_profile
        self._threshold_config = threshold_config
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._thumbnail_max_dim = thumbnail_max_dim
        self._existing_session = existing_session
        self._existing_frames = list(existing_frames) if existing_frames is not None else []
        self._auto_match_calibration = bool(auto_match_calibration or auto_match_flats)
        self._requested_workers = max_workers
        self.workers_used: int = 1
        self.was_append: bool = existing_session is not None and existing_session.id is not None
        self.added_count: int = 0
        self.skipped_duplicates: int = 0
        self._cancel_requested = False

    @staticmethod
    def _normalize_source_list(paths: Sequence[str | Path]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in paths:
            text = str(raw or "").strip()
            if not text:
                continue
            p = Path(text)
            norm = str(p.resolve()) if p.exists() else text
            key = norm.lower()
            if key not in seen:
                seen.add(key)
                out.append(norm)
        return out

    def request_cancel(self) -> None:
        """Cooperatively cancel an in-flight batch analysis."""
        self._cancel_requested = True
        self.requestInterruption()

    def _is_cancelled(self) -> bool:
        return self._cancel_requested or self.isInterruptionRequested()

    def run(self) -> None:
        try:
            work_items: list[tuple[Path, str | None]] = []
            seen_paths: set[Path] = set()

            for file_path in discover_fits_files(self._input_paths, recursive=True):
                if file_path not in seen_paths:
                    seen_paths.add(file_path)
                    work_items.append((file_path, None))

            for cal_type in ("FLAT", "DARK", "BIAS"):
                cal_roots = self._calibration_paths.get(cal_type, [])
                if not cal_roots:
                    continue
                for file_path in discover_fits_files(cal_roots, recursive=True):
                    if file_path not in seen_paths:
                        seen_paths.add(file_path)
                        work_items.append((file_path, cal_type))

            total_discovered = len(work_items)
            if total_discovered == 0:
                self.failed.emit(
                    "No FITS or XISF files (.fits, .fit, .fts, .xisf) were found in the selected path(s)."
                )
                return

            # In Append mode, deduplicate by resolved file path so already-loaded files are skipped cleanly
            if self.was_append:
                existing_paths_lower = {
                    str(Path(f.file_path).resolve()).lower()
                    for f in self._existing_frames
                    if f.file_path
                }
                filtered_items: list[tuple[Path, str | None]] = []
                for item_path, forced_type in work_items:
                    if str(item_path.resolve()).lower() in existing_paths_lower:
                        self.skipped_duplicates += 1
                        continue
                    filtered_items.append((item_path, forced_type))
                work_items = filtered_items

            total = len(work_items)
            results_by_idx: dict[int, FrameRecord] = {}
            thumbs_by_path: dict[str, np.ndarray] = {}

            workers = recommended_analysis_workers(total, requested=self._requested_workers)
            self.workers_used = workers

            if workers <= 1 or total <= 2:
                self.workers_used = 1
                for idx, (file_path, forced_type) in enumerate(work_items, start=1):
                    if self._is_cancelled():
                        self.cancelled.emit()
                        return
                    verb = f"Indexing {forced_type}" if forced_type else "Analyzing"
                    self.progress.emit(idx - 1, total, f"{verb} {file_path.name} ({idx}/{total})...")
                    record, thumb = _analyze_and_thumbnail(
                        file_path, forced_type, self._thumbnail_max_dim
                    )
                    if record is not None:
                        results_by_idx[idx - 1] = record
                        if thumb is not None:
                            thumbs_by_path[record.file_path] = thumb
                        self.frame_analyzed.emit(record, thumb)
                    done_verb = f"Indexed {forced_type}" if forced_type else "Analyzed"
                    self.progress.emit(idx, total, f"{done_verb} {file_path.name} ({idx}/{total})")
            else:
                self.progress.emit(
                    0, total, f"Analyzing {total} frames across {workers} CPU threads..."
                )
                completed = 0
                next_submit = 0
                max_in_flight = workers * 2
                pending: dict[Future[tuple[FrameRecord | None, np.ndarray | None]], tuple[int, Path, str | None]] = {}

                executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="skycull-cpu")
                try:
                    while next_submit < total and len(pending) < max_in_flight:
                        fp, ft = work_items[next_submit]
                        fut = executor.submit(
                            _analyze_and_thumbnail, fp, ft, self._thumbnail_max_dim
                        )
                        pending[fut] = (next_submit, fp, ft)
                        next_submit += 1

                    while pending:
                        if self._is_cancelled():
                            for fut in pending:
                                fut.cancel()
                            executor.shutdown(wait=True, cancel_futures=True)
                            self.cancelled.emit()
                            return

                        done_set, _ = wait(pending.keys(), return_when=FIRST_COMPLETED)
                        for fut in done_set:
                            orig_idx, fp, ft = pending.pop(fut)
                            completed += 1
                            try:
                                record, thumb = fut.result()
                            except Exception as exc:
                                logger.warning("Parallel analysis error for '%s': %s", fp, exc)
                                record, thumb = None, None

                            if record is not None:
                                results_by_idx[orig_idx] = record
                                if thumb is not None:
                                    thumbs_by_path[record.file_path] = thumb
                                self.frame_analyzed.emit(record, thumb)

                            done_verb = f"Indexed {ft}" if ft else "Analyzed"
                            self.progress.emit(
                                completed,
                                total,
                                f"{done_verb} {fp.name} ({completed}/{total} · {workers} CPU threads)",
                            )

                            if not self._is_cancelled() and next_submit < total:
                                nfp, nft = work_items[next_submit]
                                nfut = executor.submit(
                                    _analyze_and_thumbnail, nfp, nft, self._thumbnail_max_dim
                                )
                                pending[nfut] = (next_submit, nfp, nft)
                                next_submit += 1
                finally:
                    executor.shutdown(wait=True, cancel_futures=True)

            if self._is_cancelled():
                self.cancelled.emit()
                return

            new_frames = [results_by_idx[i] for i in sorted(results_by_idx)]
            self.added_count = len(new_frames)
            frames = (list(self._existing_frames) + new_frames) if self.was_append else new_frames
            if not frames:
                self.failed.emit("No readable FITS or XISF frames could be analyzed.")
                return

            # Compute relative faint-cloud scores (respecting optional rolling-median drift baseline)
            compute_relative_cloud_scores(
                frames,
                drift_compensation=self._threshold_config.drift_compensation,
                drift_window=self._threshold_config.drift_window,
            )
            effective = evaluate_thresholds(
                frames,
                self._threshold_config,
                respect_locked=self.was_append,
            )
            if self._auto_match_calibration:
                match_calibration_to_lights(frames, respect_locked=self.was_append)

            target_name = next((f.target_name for f in frames if f.target_name), "")
            db = Database(self._db_path)
            db.initialize()

            if self.was_append and self._existing_session is not None and self._existing_session.id is not None:
                merged_light_sources = self._normalize_source_list(
                    list(self._existing_session.source_paths)
                    + (
                        [self._existing_session.origin_dir]
                        if (not self._existing_session.source_paths and self._existing_session.origin_dir)
                        else []
                    )
                    + list(self._source_paths)
                )
                merged_cal_sources: dict[str, list[str]] = {}
                for ftype in ("FLAT", "DARK", "BIAS"):
                    combined = self._normalize_source_list(
                        list(self._existing_session.calibration_sources.get(ftype, []))
                        + list(self._calibration_sources.get(ftype, []))
                    )
                    if combined:
                        merged_cal_sources[ftype] = combined
                session = (
                    db.update_session_metadata(
                        self._existing_session.id,
                        target_name=self._existing_session.target_name or target_name,
                        destination_dir=self._destination_dir or self._existing_session.destination_dir,
                        equipment_profile=self._equipment_profile or self._existing_session.equipment_profile,
                        source_paths=merged_light_sources,
                        calibration_sources=merged_cal_sources,
                    )
                    or self._existing_session
                )
            else:
                if self._auto_name_session or self._session_name in ("New Session", "Untitled Session"):
                    session_title = build_auto_session_name(frames)
                else:
                    session_title = self._session_name

                initial_light_sources = self._normalize_source_list(
                    list(self._source_paths)
                    + ([self._origin_dir] if (not self._source_paths and self._origin_dir) else [])
                )
                session = db.create_session(
                    name=session_title,
                    target_name=target_name,
                    origin_dir=self._origin_dir,
                    destination_dir=self._destination_dir,
                    equipment_profile=self._equipment_profile,
                    source_paths=initial_light_sources,
                    calibration_sources=self._calibration_sources,
                )

            grouped_nights = group_frames_by_night(frames)
            for obs_night, night_frames in grouped_nights.items():
                source_dirs = {str(Path(f.file_path).parent) for f in night_frames if f.file_path}
                source_dir = next(iter(source_dirs)) if len(source_dirs) == 1 else self._origin_dir
                night_id = db.upsert_session_night(
                    session_id=session.id,  # type: ignore[arg-type]
                    obs_date=obs_night,
                    source_dir=source_dir,
                )
                for frame in night_frames:
                    frame.session_id = session.id
                    frame.night_id = night_id

            persisted_frames = db.upsert_frames(frames)
            thumbs_by_id: dict[int, np.ndarray] = {}
            for idx, frame in enumerate(persisted_frames):
                fid = frame.id if frame.id is not None else idx
                thumb = thumbs_by_path.get(frame.file_path)
                if thumb is not None:
                    thumbs_by_id[fid] = thumb
                    if self._cache_dir is not None and session.id is not None and frame.id is not None:
                        save_thumbnail_to_cache(self._cache_dir, session.id, frame.id, thumb)

            self.finished_batch.emit(session, persisted_frames, thumbs_by_id, effective)
        except Exception as exc:
            logger.exception("FITS analysis worker crashed")
            self.failed.emit(str(exc))


class TransferWorker(QThread):
    """Background QThread executing Copy/Move batch transfers with progress updates & cancellation."""

    progress = Signal(int, int, str)  # current, total, filename
    finished_transfers = Signal(object)  # ExecutionResult
    cancelled = Signal(object)  # Partial ExecutionResult
    failed = Signal(str)

    def __init__(
        self,
        transfers: Sequence[PlannedTransfer],
        mode: str = "COPY",
        manifest_dir: Path | None = None,
        operation: str = "batch_export",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._transfers = list(transfers)
        self._mode = mode.strip().upper()
        self._manifest_dir = Path(manifest_dir) if manifest_dir is not None else None
        self._operation = operation
        self._cancel_requested = False

    @staticmethod
    def _normalize_source_list(paths: Sequence[str | Path]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in paths:
            text = str(raw or "").strip()
            if not text:
                continue
            p = Path(text)
            norm = str(p.resolve()) if p.exists() else text
            key = norm.lower()
            if key not in seen:
                seen.add(key)
                out.append(norm)
        return out

    def request_cancel(self) -> None:
        self._cancel_requested = True
        self.requestInterruption()

    def _is_cancelled(self) -> bool:
        return self._cancel_requested or self.isInterruptionRequested()

    def run(self) -> None:
        try:
            if self._mode not in ("COPY", "MOVE"):
                self.failed.emit(f"Unsupported transfer mode '{self._mode}'.")
                return

            total = len(self._transfers)
            if total == 0:
                self.finished_transfers.emit(
                    ExecutionResult(
                        mode=self._mode,
                        operation=self._operation,
                        total_planned=0,
                        completed=0,
                        skipped=0,
                        manifest_path=None,
                        message="No files to transfer.",
                    )
                )
                return

            completed_transfers: list[PlannedTransfer] = []
            errors: list[str] = []
            reserved_lower: set[str] = set()
            verb_ing = "Copying" if self._mode == "COPY" else "Moving"

            for idx, item in enumerate(self._transfers, start=1):
                if self._is_cancelled():
                    break
                src = Path(item.source)
                self.progress.emit(idx - 1, total, f"{verb_ing} {src.name} ({idx}/{total})...")
                if not src.is_file():
                    errors.append(f"Source missing: {src}")
                    continue

                dst, adjusted_now = _resolve_unique_destination(Path(item.destination), reserved_lower)
                if src.resolve() == dst.resolve():
                    continue

                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if item.convert_to_xisf:
                        # Non-destructive conversion: write XISF 1.0 to dst, leave source FITS intact
                        convert_fits_to_xisf(src, dst)
                    elif self._mode == "COPY":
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

                self.progress.emit(idx, total, f"{verb_ing} {src.name} ({idx}/{total})")

            manifest_path: Path | None = None
            if self._manifest_dir is not None and (completed_transfers or errors):
                manifest_path = _write_operation_manifest(
                    self._manifest_dir,
                    operation=self._operation,
                    mode=self._mode,
                    transfers=completed_transfers,
                    errors=errors,
                )

            skipped = total - len(completed_transfers)
            verb_past = "copied" if self._mode == "COPY" else "moved"
            if self._is_cancelled():
                msg = f"Transfer cancelled after {len(completed_transfers)}/{total} file(s) {verb_past}."
                self.cancelled.emit(
                    ExecutionResult(
                        mode=self._mode,
                        operation=self._operation,
                        total_planned=total,
                        completed=len(completed_transfers),
                        skipped=skipped,
                        manifest_path=manifest_path,
                        transfers=completed_transfers,
                        errors=errors,
                        message=msg,
                    )
                )
                return

            msg = f"Your files have been {verb_past} ({len(completed_transfers)}/{total} file(s))."
            if manifest_path is not None:
                msg += f" Manifest: {manifest_path.name}"
            self.finished_transfers.emit(
                ExecutionResult(
                    mode=self._mode,
                    operation=self._operation,
                    total_planned=total,
                    completed=len(completed_transfers),
                    skipped=skipped,
                    manifest_path=manifest_path,
                    transfers=completed_transfers,
                    errors=errors,
                    message=msg,
                )
            )
        except Exception as exc:
            logger.exception("TransferWorker crashed")
            self.failed.emit(str(exc))
