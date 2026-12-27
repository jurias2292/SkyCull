"""Left column panel: Steps 1 (Load Frames) & 2 (Auto-Filter) + collapsible Target Progress card."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from skycull.core.fits_parser import SUPPORTED_IMAGE_EXTENSIONS, discover_fits_files
from skycull.core.models import EffectiveThresholds, FrameRecord, ThresholdConfig
from skycull.ui.theme import PALETTE
from skycull.utils.native_dialogs import pick_folders_native
from skycull.utils.presets import ThresholdPreset, ThresholdPresetStore

FITS_FILE_DIALOG_FILTER = (
    "Astro Images (*.fit *.fits *.fts *.xisf);;"
    "FITS Images (*.fit *.fits *.fts);;"
    "XISF Images (*.xisf);;"
    "All Files (*.*)"
)

THRESHOLD_HELP_TEXT: dict[str, tuple[str, str]] = {
    "auto": (
        "Auto-Filter (MAD / IQR)",
        "Automatically detects outlier frames separately for each (Filter, Exposure) group "
        "using robust median/MAD/IQR statistics—plus edge obstruction checks for roof beams "
        "or trees.\n\nUncheck to take full manual control with the sliders.",
    ),
    "sigma": (
        "Sensitivity (Sigma Multiplier)",
        "Controls how tightly Auto-Filter rejects statistical outliers relative to each group's "
        "median and robust spread (1.4826 × MAD, falling back to IQR).\n\n"
        "Strict (1.5σ) keeps only your cleanest frames; Balanced (2.5σ) is the default; "
        "Lenient (3.5σ) tolerates wider seeing/sky variation.",
    ),
    "drift": (
        "Sky Brightness Drift Compensation (Rolling Median)",
        "Compares each frame's sky background against a local rolling median of ~9 neighboring "
        "frames in chronological DATE-OBS order (within the same Filter + Exposure group).\n\n"
        "Enable this when your target rises out of or sets into horizon light pollution so gradual "
        "brightness drift isn't mistaken for clouds, while sudden passing clouds are still rejected.",
    ),
    "stars": (
        "Min Star Count",
        "Rejects frames with too few detected stars (often caused by heavy clouds, fog, "
        "tracking shake, or framing shifts from dithering).\n\n"
        "Lower this if good dithered frames are being dropped; raise it to keep only the sharpest, "
        "richest star fields.",
    ),
    "median": (
        "Max Median / Background (ADU)",
        "Rejects frames with an overly bright sky background (light pollution, twilight, "
        "moon glare, or illuminated clouds).\n\n"
        "Raise this for longer exposures or bright low-altitude targets; lower it to keep only "
        "the darkest skies.",
    ),
    "fwhm": (
        "Max FWHM / HFR (px)",
        "Measures average star size/sharpness in pixels. Higher values mean bloated or soft "
        "stars from poor seeing, wind, or focus drift.\n\n"
        "Lower = stricter sharpness; higher = more forgiving.",
    ),
    "ecc": (
        "Max Eccentricity",
        "Measures star roundness (0.00 = perfect circle, 1.00 = streak). Flags guiding errors, "
        "wind gusts, or star trailing.\n\n"
        "Lower = rounder stars required; higher = tolerates slight elongation.",
    ),
    "cloud": (
        "Max Faint-Cloud Score",
        "Flags washed-out skies and thin clouds compared to your clearest frames in the session.\n\n"
        "Lower = stricter (keeps only crystal-clear frames, e.g. 1.2); higher = more forgiving "
        "(e.g. 2.5–3.5 for rising targets, bright nebulae like M42, or thin haze).",
    ),
    "obstruction": (
        "Obstruction / Gradient Detection (bg_peak_sigma)",
        "Checks the outer 15% border of each frame (bg_peak_sigma) for sudden bright or dark "
        "anomalies such as a balcony roof beam, tree branch, or localized cloud band while "
        "ignoring centered bright nebulae like M42.\n\n"
        "Active automatically in Auto-Filter mode; frames exceeding >2.5σ border excess above "
        "baseline are flagged as Obstruction.",
    ),
    "satellites": (
        "Reject Satellite / Airplane Trails",
        "Not usually recommended—pixel-rejection stacking removes thin trails while keeping "
        "your target signal. Enable only if you want completely trail-free subs or have a small stack.",
    ),
}


@dataclass(slots=True)
class _StagedSource:
    """One queued folder (expandable to its files) or standalone file in the staging queue."""

    kind: str  # "folder" | "file"
    source_path: Path
    files: list[Path] = field(default_factory=list)


class _DropTreeWidget(QTreeWidget):
    """Expandable QTreeWidget that accepts drag-and-drop of folders and FITS/XISF files."""

    paths_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setIndentation(16)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setUniformRowHeights(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setStyleSheet(
                f"QTreeWidget {{ border: 1px dashed {PALETTE['accent']}; "
                f"background-color: #132234; border-radius: 5px; }}"
            )
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.setStyleSheet("")
        if event.mimeData().hasUrls():
            local_paths = [
                url.toLocalFile()
                for url in event.mimeData().urls()
                if url.isLocalFile() and url.toLocalFile()
            ]
            if local_paths:
                self.paths_dropped.emit(local_paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class StagingQueueWidget(QFrame):
    """Unified multi-source staging queue supporting drag-and-drop, append-mode Add, and removal.

    Folders appear as expandable parent rows showing every discovered ``.fit``/``.fits``/``.fts``/``.xisf``
    file inside them. All entries are deduplicated by full resolved file path so multiple
    nights or folders can be combined cleanly before clicking Scan Frames once.
    """

    queue_changed = Signal()

    def __init__(
        self,
        kind_label: str = "Lights",
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._kind_label = kind_label
        self._compact = compact
        self._sources: list[_StagedSource] = []
        self._seen_files_lower: set[str] = set()
        self._last_browse_dir: str = ""
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(5)

        if self._compact:
            lbl = QLabel(f"{self._kind_label}:")
            lbl.setFixedWidth(42)
            lbl.setProperty("role", "muted")
            top.addWidget(lbl)

        self.add_btn = QPushButton(f"+ Add {self._kind_label}" if not self._compact else "+ Add")
        self.add_btn.setProperty("variant", "compact")
        self.add_btn.setToolTip(
            f"Append a folder or individual FITS/XISF files to the {self._kind_label} staging queue "
            "(duplicates are automatically skipped)."
        )
        self._add_menu = QMenu(self)
        self.add_folder_act = self._add_menu.addAction("Add Folder(s)...")
        self.add_folder_act.triggered.connect(self.browse_add_folder)
        self.add_files_act = self._add_menu.addAction("Add Files...")
        self.add_files_act.triggered.connect(self.browse_add_files)
        self.add_btn.setMenu(self._add_menu)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setProperty("variant", "compact")
        self.remove_btn.setToolTip("Remove selected folder(s) or individual file(s) from the queue.")
        self.remove_btn.setEnabled(False)
        self.remove_btn.clicked.connect(self.remove_selected)

        self.clear_btn = QPushButton("×")
        self.clear_btn.setProperty("variant", "iconClear")
        self.clear_btn.setFixedSize(24, 24)
        self.clear_btn.setToolTip(f"Clear all queued {self._kind_label}.")
        self.clear_btn.setEnabled(False)
        self.clear_btn.clicked.connect(self.clear)

        top.addWidget(self.add_btn, 1 if not self._compact else 0)
        if self._compact:
            self.summary_lbl = QLabel("None queued")
            self.summary_lbl.setProperty("role", "muted")
            top.addWidget(self.summary_lbl, 1)
        top.addWidget(self.remove_btn)
        top.addWidget(self.clear_btn)
        layout.addLayout(top)

        self.tree = _DropTreeWidget()
        self.tree.paths_dropped.connect(self.add_paths)
        self.tree.itemSelectionChanged.connect(self._update_remove_enabled)
        if self._compact:
            self.tree.setMinimumHeight(0)
            self.tree.setMaximumHeight(96)
            self.tree.setVisible(False)
        else:
            self.tree.setMinimumHeight(96)
            self.tree.setMaximumHeight(160)

        self.empty_drop_lbl = QLabel(
            "Drop FITS/XISF folders or files here — or click '+ Add Lights'\n"
            "(Adding multiple nights/folders appends cleanly with automatic deduplication)"
        )
        self.empty_drop_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_drop_lbl.setProperty("role", "muted")
        self.empty_drop_lbl.setWordWrap(True)
        self.empty_drop_lbl.setStyleSheet(
            f"border: 1px dashed {PALETTE['border_strong']}; border-radius: 5px; "
            f"background-color: {PALETTE['bg_input']}; padding: 12px 8px; font-size: 8.5pt;"
        )
        self.empty_drop_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.empty_drop_lbl.setVisible(not self._compact)

        if not self._compact:
            self.summary_lbl = QLabel("0 files queued")
            self.summary_lbl.setProperty("role", "muted")
            layout.addWidget(self.empty_drop_lbl)
            layout.addWidget(self.tree)
            layout.addWidget(self.summary_lbl)
            self.tree.setVisible(False)
        else:
            layout.addWidget(self.tree)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            if self.empty_drop_lbl.isVisible():
                self.empty_drop_lbl.setStyleSheet(
                    f"border: 1px dashed {PALETTE['accent']}; border-radius: 5px; "
                    "background-color: #132234; padding: 12px 8px; font-size: 8.5pt;"
                )
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def _reset_drop_highlight(self) -> None:
        if self.empty_drop_lbl.isVisible():
            self.empty_drop_lbl.setStyleSheet(
                f"border: 1px dashed {PALETTE['border_strong']}; border-radius: 5px; "
                f"background-color: {PALETTE['bg_input']}; padding: 12px 8px; font-size: 8.5pt;"
            )

    def dragLeaveEvent(self, event) -> None:
        self._reset_drop_highlight()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._reset_drop_highlight()
        if event.mimeData().hasUrls():
            local_paths = [
                url.toLocalFile()
                for url in event.mimeData().urls()
                if url.isLocalFile() and url.toLocalFile()
            ]
            if local_paths:
                self.add_paths(local_paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def _start_dir(self) -> str:
        return self._last_browse_dir or self.first_folder_path() or "."

    def browse_add_folder(self) -> int:
        folders = pick_folders_native(
            self,
            f"Add {self._kind_label} Folder(s) to Queue",
            self._start_dir(),
        )
        valid_folders = [f for f in folders if f and Path(f).is_dir()]
        if valid_folders:
            self._last_browse_dir = str(Path(valid_folders[0]).parent)
            return self.add_paths(valid_folders)
        return 0

    def browse_add_files(self) -> int:
        files, _flt = QFileDialog.getOpenFileNames(
            self,
            f"Add {self._kind_label} Files to Queue",
            self._start_dir(),
            FITS_FILE_DIALOG_FILTER,
        )
        if files:
            self._last_browse_dir = str(Path(files[0]).parent)
            return self.add_paths(files)
        return 0

    def add_paths(self, paths: Sequence[str | Path]) -> int:
        """Append folders and/or individual files to the queue, deduplicating by full path."""
        added = 0
        for raw in paths:
            text = str(raw).strip()
            if not text:
                continue
            p = Path(text)
            if not p.exists():
                continue

            if p.is_dir():
                discovered = discover_fits_files([p], recursive=True)
                unique_files: list[Path] = []
                for fp in discovered:
                    key = str(fp.resolve()).lower()
                    if key not in self._seen_files_lower:
                        self._seen_files_lower.add(key)
                        unique_files.append(fp.resolve())
                if unique_files:
                    # Merge into an existing folder entry if the exact same folder is re-added with new files
                    resolved_dir = p.resolve()
                    existing_folder = next(
                        (
                            src
                            for src in self._sources
                            if src.kind == "folder" and src.source_path == resolved_dir
                        ),
                        None,
                    )
                    if existing_folder is not None:
                        existing_folder.files.extend(unique_files)
                    else:
                        self._sources.append(
                            _StagedSource(kind="folder", source_path=resolved_dir, files=unique_files)
                        )
                    added += len(unique_files)
                    self._last_browse_dir = str(resolved_dir)
            elif p.is_file():
                if p.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
                    continue
                resolved = p.resolve()
                key = str(resolved).lower()
                if key in self._seen_files_lower:
                    continue
                self._seen_files_lower.add(key)
                self._sources.append(_StagedSource(kind="file", source_path=resolved, files=[resolved]))
                added += 1
                self._last_browse_dir = str(resolved.parent)

        if added > 0:
            self._rebuild_tree()
            self.queue_changed.emit()
        return added

    def set_paths(self, paths: Sequence[str | Path]) -> int:
        """Replace current queue contents with ``paths`` (used for programmatic loading/reset)."""
        self._sources.clear()
        self._seen_files_lower.clear()
        added = self.add_paths(paths)
        if added == 0:
            self._rebuild_tree()
            self.queue_changed.emit()
        return added

    def clear(self) -> None:
        if not self._sources and not self._seen_files_lower:
            return
        self._sources.clear()
        self._seen_files_lower.clear()
        self._rebuild_tree()
        self.queue_changed.emit()

    def remove_selected(self) -> int:
        """Remove selected folder(s) or individual expanded file(s) from the staging queue."""
        selected = self.tree.selectedItems()
        if not selected:
            return 0

        remove_keys: set[str] = set()
        for item in selected:
            role_data = item.data(0, Qt.ItemDataRole.UserRole)
            if not isinstance(role_data, tuple) or len(role_data) != 2:
                continue
            kind, path_str = role_data
            if kind == "folder":
                for src in self._sources:
                    if src.kind == "folder" and str(src.source_path) == path_str:
                        for fp in src.files:
                            remove_keys.add(str(fp.resolve()).lower())
            elif kind == "file":
                remove_keys.add(str(Path(path_str).resolve()).lower())

        if not remove_keys:
            return 0

        new_sources: list[_StagedSource] = []
        for src in self._sources:
            kept = [fp for fp in src.files if str(fp.resolve()).lower() not in remove_keys]
            if kept:
                src.files = kept
                new_sources.append(src)
        self._sources = new_sources
        self._seen_files_lower -= remove_keys
        self._rebuild_tree()
        self.queue_changed.emit()
        return len(remove_keys)

    def _rebuild_tree(self) -> None:
        self.tree.clear()
        for src in self._sources:
            if src.kind == "folder":
                label = f"📁 {src.source_path.name}  ({len(src.files)} file{'s' if len(src.files) != 1 else ''})"
                parent_item = QTreeWidgetItem([label])
                parent_item.setToolTip(0, str(src.source_path))
                parent_item.setData(0, Qt.ItemDataRole.UserRole, ("folder", str(src.source_path)))
                for fp in src.files:
                    child = QTreeWidgetItem([fp.name])
                    child.setToolTip(0, str(fp))
                    child.setData(0, Qt.ItemDataRole.UserRole, ("file", str(fp)))
                    parent_item.addChild(child)
                self.tree.addTopLevelItem(parent_item)
            else:
                fp = src.files[0]
                item = QTreeWidgetItem([f"📄 {fp.name}"])
                item.setToolTip(0, str(fp))
                item.setData(0, Qt.ItemDataRole.UserRole, ("file", str(fp)))
                self.tree.addTopLevelItem(item)

        n_files = self.file_count()
        n_sources = len(self._sources)
        has_items = n_files > 0
        self.clear_btn.setEnabled(has_items)
        self.tree.setVisible(has_items)
        if not self._compact:
            self.empty_drop_lbl.setVisible(not has_items)
            if has_items:
                src_word = "source" if n_sources == 1 else "sources"
                file_word = "file" if n_files == 1 else "files"
                self.summary_lbl.setText(
                    f"{n_sources} {src_word} · {n_files} {file_word} queued (expand folders to inspect)"
                )
            else:
                self.summary_lbl.setText("0 files queued")
        else:
            if has_items:
                self.summary_lbl.setText(
                    f"{n_files} file{'s' if n_files != 1 else ''} queued ({n_sources} source{'s' if n_sources != 1 else ''})"
                )
            else:
                self.summary_lbl.setText("None queued")
        self._update_remove_enabled()

    def _update_remove_enabled(self) -> None:
        self.remove_btn.setEnabled(bool(self.tree.selectedItems()))

    def staged_source_paths(self) -> list[str]:
        """Return the ordered list of queued folder/file root paths (for session persistence)."""
        return [str(src.source_path) for src in self._sources]

    def staged_file_paths(self) -> list[str]:
        """Return the ordered, deduplicated list of all queued file paths."""
        out: list[str] = []
        for src in self._sources:
            for fp in src.files:
                out.append(str(fp))
        return out

    def file_count(self) -> int:
        return sum(len(src.files) for src in self._sources)

    def source_count(self) -> int:
        return len(self._sources)

    def first_folder_path(self) -> str:
        if not self._sources:
            return ""
        first = self._sources[0]
        if first.kind == "folder":
            return str(first.source_path)
        return str(first.source_path.parent)


class LeftIntakePanel(QWidget):
    """Left column: Step 1 (Load Frames), Step 2 (Auto-Filter), and collapsible Target Progress card."""

    origin_changed = Signal(str)
    thresholds_changed = Signal(object)
    scan_requested = Signal()
    reset_session_requested = Signal()
    cancel_requested = Signal()
    auto_match_calibration_toggled = Signal(bool)
    auto_match_flats_toggled = auto_match_calibration_toggled
    browse_sessions_requested = Signal()
    session_goals_requested = Signal()

    def __init__(
        self,
        preset_store: ThresholdPresetStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._preset_store = preset_store
        self._loading_preset = False
        self._syncing_sigma = False
        self._session_name_user_edited = False
        self._last_effective: EffectiveThresholds | None = None
        self._group_labels: list[str] = []
        self._calibration_queues: dict[str, StagingQueueWidget] = {}
        self._help_buttons: dict[str, QToolButton] = {}
        self._build_ui()
        self._load_presets()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(10)

        layout.addWidget(self._build_load_frames_group())
        layout.addWidget(self._build_auto_filter_group())
        layout.addWidget(self._build_target_progress_card())
        layout.addStretch(1)

        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _make_help_button(self, key: str) -> QToolButton:
        title, explanation = THRESHOLD_HELP_TEXT[key]
        btn = QToolButton()
        btn.setText("?")
        btn.setProperty("variant", "help")
        btn.setFixedSize(18, 18)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(f"<b>{title}</b><br>{explanation.replace(chr(10), '<br>')}")
        btn.clicked.connect(
            lambda _checked=False, t=title, body=explanation: QMessageBox.information(self, t, body)
        )
        self._help_buttons[key] = btn
        return btn

    def _build_load_frames_group(self) -> QGroupBox:
        group = QGroupBox("1. Load Frames")
        layout = QVBoxLayout(group)
        layout.setSpacing(7)

        # Primary Lights multi-source drag-and-drop staging queue
        self.lights_queue = StagingQueueWidget(kind_label="Lights", compact=False)
        self.lights_queue.queue_changed.connect(self._on_lights_queue_changed)
        layout.addWidget(self.lights_queue)

        # Collapsible Calibration Drawer (Optional: Flats, Darks, Bias)
        self.calibration_drawer_btn = QPushButton(
            "▸ Calibration Frames (Optional — Flats / Darks / Bias)"
        )
        self.calibration_drawer_btn.setCheckable(True)
        self.calibration_drawer_btn.setChecked(False)
        self.calibration_drawer_btn.setStyleSheet(
            f"QPushButton {{ text-align: left; padding: 5px 8px; background-color: {PALETTE['bg_input']}; "
            f"border: 1px solid {PALETTE['border']}; border-radius: 5px; color: {PALETTE['text_secondary']}; "
            "font-weight: 600; }}"
            f"QPushButton:checked {{ border-color: {PALETTE['accent']}; color: {PALETTE['text_primary']}; }}"
        )
        self.calibration_drawer_btn.toggled.connect(self._on_calibration_drawer_toggled)

        self.calibration_drawer_container = QWidget()
        cal_layout = QVBoxLayout(self.calibration_drawer_container)
        cal_layout.setContentsMargins(6, 4, 2, 4)
        cal_layout.setSpacing(6)

        self.flats_queue = StagingQueueWidget(kind_label="Flats", compact=True)
        self.darks_queue = StagingQueueWidget(kind_label="Darks", compact=True)
        self.bias_queue = StagingQueueWidget(kind_label="Bias", compact=True)
        self._calibration_queues = {
            "FLAT": self.flats_queue,
            "DARK": self.darks_queue,
            "BIAS": self.bias_queue,
        }
        for q in self._calibration_queues.values():
            q.queue_changed.connect(self._refresh_calibration_drawer_label)
            cal_layout.addWidget(q)

        self.auto_match_calibration_chk = QCheckBox(
            "Auto-match Calibration Frames (Flats / Darks / Bias)"
        )
        self.auto_match_calibration_chk.setChecked(False)
        self.auto_match_calibration_chk.setToolTip(
            "When checked, automatically matches uploaded Flats, Darks, and Bias from shared "
            "folders against your loaded Lights using embedded FITS/XISF headers—ignoring Windows "
            "Explorer copy dates:\n"
            "• Flats: camera, dimensions/binning, Bayer, focal length (FOCALLEN), filter, closest night & rotator\n"
            "• Darks: camera, dimensions/binning, Bayer, exposure (EXPTIME), gain, offset, closest temp & date\n"
            "• Bias: camera, dimensions/binning, Bayer, gain, offset & closest library date\n\n"
            "Unmatched calibration frames are flagged Rejected and excluded from export."
        )
        self.auto_match_calibration_chk.toggled.connect(self.auto_match_calibration_toggled.emit)
        self.auto_match_flats_chk = self.auto_match_calibration_chk
        cal_layout.addWidget(self.auto_match_calibration_chk)

        self.calibration_drawer_container.setVisible(False)
        layout.addWidget(self.calibration_drawer_btn)
        layout.addWidget(self.calibration_drawer_container)

        # Action row: Scan Frames + Reset
        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        self.scan_btn = QPushButton("Scan Frames")
        self.scan_btn.setProperty("variant", "primary")
        self.scan_btn.clicked.connect(self.scan_requested.emit)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setToolTip(
            "Clear the staging queue, loaded frames, preview, metrics, scatter plot, and filmstrip "
            "(saved sessions in skycull.db, equipment profiles, and threshold presets are never deleted)."
        )
        self.reset_btn.clicked.connect(self.reset_session_requested.emit)
        action_row.addWidget(self.scan_btn, 3)
        action_row.addWidget(self.reset_btn, 1)

        self.append_session_chk = QCheckBox("Append to current session")
        self.append_session_chk.setChecked(False)
        self.append_session_chk.setToolTip(
            "When checked and a session is currently loaded, newly scanned Lights, Flats, Darks, "
            "or Bias are added to the active session instead of replacing it (duplicate file paths "
            "are automatically skipped)."
        )

        progress_row = QHBoxLayout()
        progress_row.setSpacing(6)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setProperty("variant", "reject")
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.cancel_btn)

        self.progress_container = QWidget()
        self.progress_container.setLayout(progress_row)
        self.progress_container.setVisible(False)

        layout.addLayout(action_row)
        layout.addWidget(self.append_session_chk)
        layout.addWidget(self.progress_container)
        return group

    def _build_auto_filter_group(self) -> QGroupBox:
        group = QGroupBox("2. Auto-Filter")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        preset_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.currentTextChanged.connect(self._on_preset_selected)
        self.save_preset_btn = QPushButton("Save")
        self.save_preset_btn.setToolTip(
            "Save your current threshold slider settings as a named JSON preset in ./data/presets/."
        )
        self.save_preset_btn.clicked.connect(self._save_preset_dialog)
        self.delete_preset_btn = QPushButton("Del")
        self.delete_preset_btn.setToolTip(
            "Delete the currently selected threshold preset JSON file from ./data/presets/."
        )
        self.delete_preset_btn.clicked.connect(self._delete_current_preset)
        preset_row.addWidget(QLabel("Preset:"))
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.save_preset_btn)
        preset_row.addWidget(self.delete_preset_btn)
        layout.addLayout(preset_row)

        auto_row = QHBoxLayout()
        self.auto_threshold_chk = QCheckBox("Auto-Filter (Recommended)")
        self.auto_threshold_chk.setChecked(True)
        self.auto_threshold_chk.toggled.connect(self._on_auto_mode_toggled)
        auto_row.addWidget(self.auto_threshold_chk, 1)
        auto_row.addWidget(self._make_help_button("auto"))
        layout.addLayout(auto_row)

        # Clean Sensitivity selector (Strict / Balanced / Lenient / Custom)
        sigma_row = QHBoxLayout()
        sigma_row.setSpacing(5)
        sigma_row.addWidget(QLabel("Sensitivity:"))
        self.sigma_combo = QComboBox()
        self.sigma_combo.addItems(
            ["Strict (1.5σ)", "Balanced (2.5σ)", "Lenient (3.5σ)", "Custom"]
        )
        self.sigma_combo.setCurrentIndex(1)
        self.sigma_combo.currentIndexChanged.connect(self._on_sigma_combo_changed)
        sigma_row.addWidget(self.sigma_combo, 1)
        sigma_row.addWidget(self._make_help_button("sigma"))
        layout.addLayout(sigma_row)

        # Optional chronological rolling-median drift compensation
        drift_row = QHBoxLayout()
        drift_row.setSpacing(5)
        self.drift_comp_chk = QCheckBox("Compensate for sky brightness drift")
        self.drift_comp_chk.setChecked(False)
        self.drift_comp_chk.toggled.connect(lambda _c: self._emit_thresholds())
        drift_row.addWidget(self.drift_comp_chk, 1)
        drift_row.addWidget(self._make_help_button("drift"))
        layout.addLayout(drift_row)

        # Optional (unchecked by default) satellite / airplane trail rejection
        sat_row = QHBoxLayout()
        sat_row.setSpacing(5)
        self.reject_satellites_chk = QCheckBox("Reject satellite / airplane trails")
        self.reject_satellites_chk.setChecked(False)
        self.reject_satellites_chk.setToolTip(THRESHOLD_HELP_TEXT["satellites"][1])
        self.reject_satellites_chk.toggled.connect(lambda _c: self._emit_thresholds())
        sat_row.addWidget(self.reject_satellites_chk, 1)
        sat_row.addWidget(self._make_help_button("satellites"))
        layout.addLayout(sat_row)

        # Multi-group (Filter + Exposure) summary & scope dropdown (shown when >= 2 groups exist)
        self.group_scope_container = QWidget()
        grp_layout = QVBoxLayout(self.group_scope_container)
        grp_layout.setContentsMargins(0, 0, 0, 0)
        grp_layout.setSpacing(4)
        self.group_summary_lbl = QLabel("")
        self.group_summary_lbl.setProperty("role", "sectionHeader")
        self.group_summary_lbl.setWordWrap(True)
        grp_row = QHBoxLayout()
        grp_row.setSpacing(5)
        grp_row.addWidget(QLabel("Group:"))
        self.group_scope_combo = QComboBox()
        self.group_scope_combo.addItem("All Groups")
        self.group_scope_combo.currentIndexChanged.connect(self._on_group_scope_changed)
        self.group_scope_combo.setToolTip(
            "In Auto-Filter mode: inspect cutoffs for a specific Filter + Exposure group.\n"
            "In Manual mode: apply slider overrides to All Groups or only the selected group."
        )
        grp_row.addWidget(self.group_scope_combo, 1)
        grp_layout.addWidget(self.group_summary_lbl)
        grp_layout.addLayout(grp_row)
        self.group_scope_container.setVisible(False)
        layout.addWidget(self.group_scope_container)

        self.effective_hint_lbl = QLabel("Auto cutoffs will compute once frames are scanned.")
        self.effective_hint_lbl.setProperty("role", "muted")
        self.effective_hint_lbl.setWordWrap(True)
        layout.addWidget(self.effective_hint_lbl)

        # Discreet inline progress indicator shown during Auto-Filter / preset recalculations
        self.filter_progress_container = QWidget()
        fp_layout = QHBoxLayout(self.filter_progress_container)
        fp_layout.setContentsMargins(0, 0, 0, 0)
        fp_layout.setSpacing(6)
        self.filter_progress_bar = QProgressBar()
        self.filter_progress_bar.setRange(0, 0)  # indeterminate pulsing bar
        self.filter_progress_bar.setTextVisible(False)
        self.filter_progress_bar.setFixedHeight(7)
        self.filter_progress_lbl = QLabel("Updating filter...")
        self.filter_progress_lbl.setProperty("role", "muted")
        fp_layout.addWidget(self.filter_progress_bar, 1)
        fp_layout.addWidget(self.filter_progress_lbl)
        self.filter_progress_container.setVisible(False)
        layout.addWidget(self.filter_progress_container)

        # Primary beginner-friendly sliders (Stars & Faint Clouds)
        self.star_slider, self.star_spin = self._add_int_slider_row(
            layout, "Min Star Count", 0, 2000, 25, help_key="stars"
        )
        self.cloud_slider, self.cloud_spin = self._add_float_slider_row(
            layout, "Max Faint-Cloud Score", 0.0, 10.0, 1.2, scale=10, decimals=1, help_key="cloud"
        )

        # Collapsible Advanced toggle (hides technical metrics like bg_peak_sigma, sigma spinbox, ADU/FWHM/Ecc)
        self.advanced_toggle_btn = QPushButton("▸ Advanced Thresholds & Obstruction Details")
        self.advanced_toggle_btn.setCheckable(True)
        self.advanced_toggle_btn.setChecked(False)
        self.advanced_toggle_btn.setStyleSheet(
            f"QPushButton {{ text-align: left; padding: 5px 8px; background-color: {PALETTE['bg_input']}; "
            f"border: 1px solid {PALETTE['border']}; border-radius: 5px; color: {PALETTE['text_secondary']}; "
            "font-weight: 600; }}"
            f"QPushButton:checked {{ border-color: {PALETTE['accent']}; color: {PALETTE['text_primary']}; }}"
        )
        self.advanced_toggle_btn.toggled.connect(self._on_advanced_toggled)

        self.advanced_container = QWidget()
        adv_layout = QVBoxLayout(self.advanced_container)
        adv_layout.setContentsMargins(4, 4, 2, 2)
        adv_layout.setSpacing(6)

        custom_sigma_row = QHBoxLayout()
        custom_sigma_row.addWidget(QLabel("Custom Sigma Multiplier:"))
        custom_sigma_row.addStretch(1)
        self.sigma_spin = QDoubleSpinBox()
        self.sigma_spin.setRange(1.0, 5.0)
        self.sigma_spin.setDecimals(1)
        self.sigma_spin.setSingleStep(0.1)
        self.sigma_spin.setSuffix("σ")
        self.sigma_spin.setValue(2.5)
        self.sigma_spin.setFixedWidth(74)
        self.sigma_spin.valueChanged.connect(self._on_sigma_spin_changed)
        custom_sigma_row.addWidget(self.sigma_spin)
        adv_layout.addLayout(custom_sigma_row)

        self.median_slider, self.median_spin = self._add_int_slider_row(
            adv_layout, "Max Median / BG (ADU)", 0, 65535, 5000, help_key="median"
        )
        self.fwhm_slider, self.fwhm_spin = self._add_float_slider_row(
            adv_layout, "Max FWHM / HFR (px)", 0.5, 15.0, 4.5, scale=10, decimals=1, help_key="fwhm"
        )
        self.ecc_slider, self.ecc_spin = self._add_float_slider_row(
            adv_layout, "Max Eccentricity", 0.10, 1.00, 0.65, scale=100, decimals=2, help_key="ecc"
        )

        obs_row = QHBoxLayout()
        obs_lbl = QLabel("Edge Obstruction Check (Auto: >2.5σ border excess)")
        obs_lbl.setProperty("role", "muted")
        obs_row.addWidget(obs_lbl, 1)
        obs_row.addWidget(self._make_help_button("obstruction"))
        adv_layout.addLayout(obs_row)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._reset_thresholds)
        apply_btn = QPushButton("Apply Thresholds")
        apply_btn.clicked.connect(self._emit_thresholds)
        btn_row.addWidget(reset_btn)
        btn_row.addWidget(apply_btn)
        adv_layout.addLayout(btn_row)

        self.advanced_container.setVisible(False)
        layout.addWidget(self.advanced_toggle_btn)
        layout.addWidget(self.advanced_container)

        self._on_auto_mode_toggled(True)
        return group

    def _build_target_progress_card(self) -> QWidget:
        """Compact collapsible Target Progress & Session Details card (collapsed by default)."""
        card = QFrame()
        card.setProperty("role", "metricCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        self.target_progress_toggle_btn = QPushButton("▸ Target Progress & Session Info")
        self.target_progress_toggle_btn.setCheckable(True)
        self.target_progress_toggle_btn.setChecked(False)
        self.target_progress_toggle_btn.setStyleSheet(
            "QPushButton { text-align: left; border: none; background: transparent; "
            f"color: {PALETTE['text_secondary']}; font-weight: 600; padding: 2px 0px; }}"
            f"QPushButton:checked {{ color: {PALETTE['text_primary']}; }}"
        )
        self.target_progress_toggle_btn.toggled.connect(self._on_target_progress_toggled)

        self.session_goals_btn = QPushButton("Open Chart...")
        self.session_goals_btn.setProperty("variant", "compact")
        self.session_goals_btn.setToolTip(
            "Open the Target Progress horizontal bar chart to track acquired vs. target frames/hours per filter."
        )
        self.session_goals_btn.clicked.connect(self.session_goals_requested.emit)
        self.target_progress_btn = self.session_goals_btn

        header_row.addWidget(self.target_progress_toggle_btn, 1)
        header_row.addWidget(self.session_goals_btn)
        outer.addLayout(header_row)

        self.target_progress_summary_lbl = QLabel("No active target scanned yet.")
        self.target_progress_summary_lbl.setProperty("role", "muted")
        self.target_progress_summary_lbl.setWordWrap(True)
        outer.addWidget(self.target_progress_summary_lbl)

        self.target_progress_body = QWidget()
        body = QVBoxLayout(self.target_progress_body)
        body.setContentsMargins(0, 4, 0, 0)
        body.setSpacing(6)

        form = QFormLayout()
        form.setSpacing(5)
        self.session_name_edit = QLineEdit("New Session")
        self.session_name_edit.textEdited.connect(self._on_session_name_edited)
        self.grouping_combo = QComboBox()
        self.grouping_combo.addItems(
            [
                "Auto by Local Night (Noon Cutoff)",
                "Merge into Single Multi-Night Session",
                "Manual Night Buckets",
            ]
        )
        form.addRow("Session:", self.session_name_edit)
        form.addRow("Grouping:", self.grouping_combo)

        self.nights_list = QListWidget()
        self.nights_list.setMaximumHeight(74)
        self.nights_list.addItem("No observing nights loaded yet")
        self.nights_list.setEnabled(False)

        self.browse_sessions_btn = QPushButton("Browse Saved Sessions...")
        self.browse_sessions_btn.clicked.connect(self.browse_sessions_requested.emit)

        body.addLayout(form)
        body.addWidget(self.nights_list)
        body.addWidget(self.browse_sessions_btn)

        self.target_progress_body.setVisible(False)
        outer.addWidget(self.target_progress_body)
        return card

    def _on_calibration_drawer_toggled(self, expanded: bool) -> None:
        self.calibration_drawer_container.setVisible(expanded)
        self._refresh_calibration_drawer_label()

    def _refresh_calibration_drawer_label(self) -> None:
        arrow = "▾" if self.calibration_drawer_btn.isChecked() else "▸"
        f_cnt = self.flats_queue.file_count()
        d_cnt = self.darks_queue.file_count()
        b_cnt = self.bias_queue.file_count()
        parts: list[str] = []
        if f_cnt:
            parts.append(f"{f_cnt}F")
        if d_cnt:
            parts.append(f"{d_cnt}D")
        if b_cnt:
            parts.append(f"{b_cnt}B")
        if parts:
            self.calibration_drawer_btn.setText(
                f"{arrow} Calibration Frames ({' · '.join(parts)} queued)"
            )
        else:
            self.calibration_drawer_btn.setText(
                f"{arrow} Calibration Frames (Optional — Flats / Darks / Bias)"
            )

    def _on_advanced_toggled(self, expanded: bool) -> None:
        arrow = "▾" if expanded else "▸"
        self.advanced_toggle_btn.setText(f"{arrow} Advanced Thresholds & Obstruction Details")
        self.advanced_container.setVisible(expanded)

    def _on_target_progress_toggled(self, expanded: bool) -> None:
        arrow = "▾" if expanded else "▸"
        self.target_progress_toggle_btn.setText(f"{arrow} Target Progress & Session Info")
        self.target_progress_body.setVisible(expanded)

    def _on_lights_queue_changed(self) -> None:
        self.origin_changed.emit(self.origin_folder_path())

    def _add_int_slider_row(
        self,
        parent_layout: QVBoxLayout,
        label_text: str,
        minimum: int,
        maximum: int,
        default: int,
        help_key: str,
    ) -> tuple[QSlider, QSpinBox]:
        header = QHBoxLayout()
        header.setSpacing(5)
        label = QLabel(label_text)
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(default)
        spin.setFixedWidth(78)
        header.addWidget(label)
        header.addWidget(self._make_help_button(help_key))
        header.addStretch(1)
        header.addWidget(spin)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(default)

        slider.valueChanged.connect(spin.setValue)
        spin.valueChanged.connect(slider.setValue)
        slider.sliderReleased.connect(self._emit_thresholds)
        spin.editingFinished.connect(self._emit_thresholds)

        parent_layout.addLayout(header)
        parent_layout.addWidget(slider)
        return slider, spin

    def _add_float_slider_row(
        self,
        parent_layout: QVBoxLayout,
        label_text: str,
        minimum: float,
        maximum: float,
        default: float,
        scale: int,
        decimals: int,
        help_key: str,
    ) -> tuple[QSlider, QDoubleSpinBox]:
        header = QHBoxLayout()
        header.setSpacing(5)
        label = QLabel(label_text)
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(decimals)
        spin.setSingleStep(1.0 / scale)
        spin.setValue(default)
        spin.setFixedWidth(78)
        header.addWidget(label)
        header.addWidget(self._make_help_button(help_key))
        header.addStretch(1)
        header.addWidget(spin)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(int(round(minimum * scale)), int(round(maximum * scale)))
        slider.setValue(int(round(default * scale)))

        slider.valueChanged.connect(lambda v: spin.setValue(v / scale))
        spin.valueChanged.connect(lambda v: slider.setValue(int(round(v * scale))))
        slider.sliderReleased.connect(self._emit_thresholds)
        spin.editingFinished.connect(self._emit_thresholds)

        parent_layout.addLayout(header)
        parent_layout.addWidget(slider)
        return slider, spin

    def _on_session_name_edited(self, text: str) -> None:
        cleaned = text.strip()
        self._session_name_user_edited = bool(cleaned) and cleaned not in (
            "New Session",
            "Untitled Session",
        )

    def set_auto_session_name(self, name: str) -> None:
        """Update the Session name field automatically without marking it user-customized."""
        self.session_name_edit.setText(name)
        self._session_name_user_edited = False

    def should_auto_name_session(self) -> bool:
        """Return True when the session name should be auto-generated from Target + Date."""
        cleaned = self.session_name_edit.text().strip()
        return (not self._session_name_user_edited) or cleaned in ("", "New Session", "Untitled Session")

    def set_filtering_busy(self, busy: bool, message: str = "Updating filter...") -> None:
        """Show or hide the discreet inline progress indicator inside 2. Auto-Filter."""
        if busy:
            self.filter_progress_lbl.setText(message)
        self.filter_progress_container.setVisible(bool(busy))

    def set_busy(self, busy: bool) -> None:
        """Toggle progress bar and cancel button during background FITS analysis."""
        self.scan_btn.setEnabled(not busy)
        self.reset_btn.setEnabled(not busy)
        self.progress_container.setVisible(busy)
        if not busy:
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("%p%")

    def update_progress(self, current: int, total: int, message: str = "") -> None:
        safe_total = max(total, 1)
        safe_cur = min(current, safe_total)
        pct = int(round((safe_cur / safe_total) * 100))
        self.progress_bar.setMaximum(safe_total)
        self.progress_bar.setValue(safe_cur)
        self.progress_bar.setFormat(f"{pct}% ({safe_cur}/{safe_total})")

    def set_nights_summary(self, grouped_nights: dict[str, list[FrameRecord]]) -> None:
        """Populate the multi-night summary and compact Target Progress card readout."""
        self.nights_list.clear()
        if not grouped_nights:
            self.nights_list.addItem("No observing nights loaded yet")
            self.nights_list.setEnabled(False)
            self.target_progress_summary_lbl.setText("No active target scanned yet.")
            return
        self.nights_list.setEnabled(True)
        total_acc_lights = 0
        total_exp_s = 0.0
        filters_seen: set[str] = set()
        for obs_night, night_frames in grouped_nights.items():
            lights = [f for f in night_frames if f.frame_type in ("LIGHT", "UNKNOWN")]
            flats = sum(1 for f in night_frames if f.frame_type == "FLAT")
            other = len(night_frames) - len(lights) - flats
            suffix = f", {other} cal" if other else ""
            self.nights_list.addItem(f"{obs_night}  —  {len(lights)} lights, {flats} flats{suffix}")
            for lf in lights:
                if lf.status == "ACCEPTED":
                    total_acc_lights += 1
                    total_exp_s += float(lf.exposure_s or 0.0)
                    if lf.filter_name:
                        filters_seen.add(lf.filter_name)

        hrs = total_exp_s / 3600.0
        flt_txt = f" · {', '.join(sorted(filters_seen))}" if filters_seen else ""
        n_nights = len(grouped_nights)
        night_word = "night" if n_nights == 1 else "nights"
        self.target_progress_summary_lbl.setText(
            f"{n_nights} {night_word} · {total_acc_lights} accepted ({hrs:.2f}h){flt_txt}"
        )

    def set_filter_exposure_groups(self, group_labels: list[str]) -> None:
        """Update the Filter + Exposure group indicator & scope selector (shown for >=2 groups)."""
        self._group_labels = list(group_labels)
        prev_selection = self.group_scope_combo.currentText()
        self.group_scope_combo.blockSignals(True)
        try:
            self.group_scope_combo.clear()
            self.group_scope_combo.addItem("All Groups")
            for label in self._group_labels:
                self.group_scope_combo.addItem(label)
            idx = self.group_scope_combo.findText(prev_selection)
            self.group_scope_combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.group_scope_combo.blockSignals(False)

        if len(self._group_labels) >= 2:
            self.group_summary_lbl.setText(
                f"{len(self._group_labels)} groups: {', '.join(self._group_labels)}"
            )
            self.group_scope_container.setVisible(True)
        else:
            self.group_summary_lbl.setText("")
            self.group_scope_container.setVisible(False)

    def selected_group_scope(self) -> str:
        """Return the selected Filter + Exposure group label, or ``''`` for All Groups."""
        if not self.group_scope_container.isVisible() or self.group_scope_combo.currentIndex() <= 0:
            return ""
        return self.group_scope_combo.currentText().strip()

    def _on_group_scope_changed(self, _index: int) -> None:
        if self._last_effective is not None:
            self._render_effective_hint(self._last_effective)
        if not self.auto_threshold_chk.isChecked():
            self._emit_thresholds()

    def _render_effective_hint(self, effective: EffectiveThresholds) -> None:
        selected_grp = self.selected_group_scope()
        shown = effective
        if effective.auto_mode and selected_grp and selected_grp in effective.group_thresholds:
            shown = effective.group_thresholds[selected_grp]

        if effective.auto_mode:
            drift_tag = " · Rolling Drift" if effective.drift_compensation else ""
            grp_tag = (
                f" [{shown.group_label}]"
                if shown.group_label and len(effective.group_thresholds) >= 2
                else ""
            )
            prefix = f"Auto ({effective.sigma_multiplier:.1f}σ{drift_tag}){grp_tag}"
        else:
            grp_tag = f" [{selected_grp}]" if selected_grp else ""
            prefix = f"Manual{grp_tag}"

        self.effective_hint_lbl.setText(
            f"{prefix}: Stars ≥ {shown.min_star_count} | "
            f"Med ≤ {shown.max_median_adu:.0f} | FWHM ≤ {shown.max_fwhm_px:.2f}px | "
            f"Ecc ≤ {shown.max_eccentricity:.2f} | Cloud ≤ {shown.max_faint_cloud:.2f}"
        )

    def set_effective_thresholds_hint(self, effective: EffectiveThresholds) -> None:
        """Display the active (Auto or Manual) cutoffs clearly to the user."""
        self._last_effective = effective
        self._render_effective_hint(effective)

    # ------------------------------------------------------------------
    # Staging Queue & Intake API (append-first + programmatic helpers)
    # ------------------------------------------------------------------

    def add_origin_paths(self, paths: Sequence[str | Path]) -> int:
        """Append folder(s) or individual file(s) to the Lights staging queue."""
        return self.lights_queue.add_paths(paths)

    def add_calibration_paths(self, frame_type: str, paths: Sequence[str | Path]) -> int:
        """Append folder(s) or individual file(s) to a calibration staging queue."""
        q = self._calibration_queues.get(frame_type.strip().upper())
        if q is None:
            return 0
        return q.add_paths(paths)

    def set_origin_folder(self, folder: str) -> None:
        cleaned = folder.strip()
        if not cleaned:
            self.lights_queue.clear()
        else:
            self.lights_queue.set_paths([cleaned])

    def set_selected_files(self, files: Sequence[str | Path]) -> None:
        cleaned = [str(f).strip() for f in files if f and str(f).strip()]
        self.lights_queue.set_paths(cleaned)

    def clear_lights_origin(self) -> None:
        self.lights_queue.clear()

    def set_calibration_folder(self, frame_type: str, folder: str) -> None:
        q = self._calibration_queues.get(frame_type.strip().upper())
        if q is None:
            return
        cleaned = folder.strip()
        if not cleaned:
            q.clear()
        else:
            q.set_paths([cleaned])

    def set_calibration_files(self, frame_type: str, files: Sequence[str | Path]) -> None:
        q = self._calibration_queues.get(frame_type.strip().upper())
        if q is None:
            return
        cleaned = [str(f).strip() for f in files if f and str(f).strip()]
        q.set_paths(cleaned)

    def clear_calibration_origin(self, frame_type: str) -> None:
        q = self._calibration_queues.get(frame_type.strip().upper())
        if q is not None:
            q.clear()

    def browse_origin_folder(self) -> None:
        self.lights_queue.browse_add_folder()

    def browse_origin_files(self) -> None:
        self.lights_queue.browse_add_files()

    def staged_light_source_paths(self) -> list[str]:
        """Return the ordered list of staged Light folder/file source roots."""
        return self.lights_queue.staged_source_paths()

    def staged_calibration_source_paths(self) -> dict[str, list[str]]:
        """Return non-empty staged calibration folder/file source roots keyed by FLAT/DARK/BIAS."""
        result: dict[str, list[str]] = {}
        for ftype, q in self._calibration_queues.items():
            sources = q.staged_source_paths()
            if sources:
                result[ftype] = sources
        return result

    def restore_staged_sources(
        self,
        light_sources: Sequence[str | Path],
        calibration_sources: Mapping[str, Sequence[str | Path]] | None = None,
    ) -> None:
        """Repopulate Lights and Calibration staging queues from a saved session's full source list."""
        cleaned_lights = [str(p).strip() for p in light_sources if p and str(p).strip()]
        if cleaned_lights:
            self.lights_queue.set_paths(cleaned_lights)
        else:
            self.lights_queue.clear()

        cal_map = calibration_sources or {}
        for ftype, q in self._calibration_queues.items():
            cleaned_cal = [str(p).strip() for p in (cal_map.get(ftype) or ()) if p and str(p).strip()]
            if cleaned_cal:
                q.set_paths(cleaned_cal)
            else:
                q.clear()
        self._refresh_calibration_drawer_label()

    def selected_intake_paths(self) -> list[str]:
        """Return all deduplicated Light file paths staged in the pre-scan queue."""
        return self.lights_queue.staged_file_paths()

    def calibration_intake_paths(self) -> dict[str, list[str]]:
        """Return non-empty staged calibration file lists keyed by FLAT/DARK/BIAS."""
        result: dict[str, list[str]] = {}
        for ftype, q in self._calibration_queues.items():
            staged = q.staged_file_paths()
            if staged:
                result[ftype] = staged
        return result

    def has_any_intake_paths(self) -> bool:
        return bool(self.selected_intake_paths() or self.calibration_intake_paths())

    def origin_folder_path(self) -> str:
        """Return the base folder for the first staged Light (or fallback calibration) entry."""
        first = self.lights_queue.first_folder_path()
        if first:
            return first
        for q in self._calibration_queues.values():
            cal_first = q.first_folder_path()
            if cal_first:
                return cal_first
        return ""

    def clear_all_origins(self) -> None:
        """Clear Lights, Flats, Darks, and Bias staging queues."""
        self.lights_queue.clear()
        for q in self._calibration_queues.values():
            q.clear()

    def append_to_session_enabled(self) -> bool:
        return self.append_session_chk.isChecked()

    def auto_match_calibration_enabled(self) -> bool:
        return self.auto_match_calibration_chk.isChecked()

    def auto_match_flats_enabled(self) -> bool:
        return self.auto_match_calibration_enabled()

    def reset_session_ui(self) -> None:
        """Reset all staging queues, toggles, session name, nights list, and cutoff hint back to defaults."""
        self.clear_all_origins()
        self.append_session_chk.setChecked(False)
        self.auto_match_calibration_chk.setChecked(False)
        self._last_effective = None
        self.set_filter_exposure_groups([])
        self.set_auto_session_name("New Session")
        self.set_nights_summary({})
        self.effective_hint_lbl.setText("Auto cutoffs will compute once frames are scanned.")

    # ------------------------------------------------------------------
    # Auto-Filter & Threshold Controls
    # ------------------------------------------------------------------

    def _on_sigma_combo_changed(self, idx: int) -> None:
        if self._syncing_sigma:
            return
        preset_vals = {0: 1.5, 1: 2.5, 2: 3.5}
        if idx in preset_vals:
            self._syncing_sigma = True
            try:
                self.sigma_spin.setValue(preset_vals[idx])
            finally:
                self._syncing_sigma = False
            self._emit_thresholds()
        elif idx == 3 and not self.advanced_toggle_btn.isChecked():
            # Selecting "Custom" expands Advanced so the numeric sigma spinbox is immediately visible
            self.advanced_toggle_btn.setChecked(True)

    def _on_sigma_spin_changed(self, value: float) -> None:
        if self._syncing_sigma:
            return
        self._syncing_sigma = True
        try:
            rounded = round(float(value), 1)
            if abs(rounded - 1.5) < 1e-6:
                self.sigma_combo.setCurrentIndex(0)
            elif abs(rounded - 2.5) < 1e-6:
                self.sigma_combo.setCurrentIndex(1)
            elif abs(rounded - 3.5) < 1e-6:
                self.sigma_combo.setCurrentIndex(2)
            else:
                self.sigma_combo.setCurrentIndex(3)
        finally:
            self._syncing_sigma = False
        self._emit_thresholds()

    def _on_auto_mode_toggled(self, auto_enabled: bool) -> None:
        manual = not auto_enabled
        self.sigma_combo.setEnabled(auto_enabled)
        self.sigma_spin.setEnabled(auto_enabled)
        self.drift_comp_chk.setEnabled(auto_enabled)
        for widget in (
            self.star_slider,
            self.star_spin,
            self.median_slider,
            self.median_spin,
            self.fwhm_slider,
            self.fwhm_spin,
            self.ecc_slider,
            self.ecc_spin,
            self.cloud_slider,
            self.cloud_spin,
        ):
            widget.setEnabled(manual)
        self._emit_thresholds()

    def _reset_thresholds(self) -> None:
        defaults = ThresholdConfig()
        self.apply_threshold_config(defaults)

    def current_thresholds(self) -> ThresholdConfig:
        auto = self.auto_threshold_chk.isChecked()
        return ThresholdConfig(
            auto_mode=auto,
            min_star_count=self.star_spin.value(),
            max_median_adu=float(self.median_spin.value()),
            max_fwhm_px=float(self.fwhm_spin.value()),
            max_eccentricity=float(self.ecc_spin.value()),
            max_faint_cloud=float(self.cloud_spin.value()),
            sigma_multiplier=float(self.sigma_spin.value()),
            drift_compensation=self.drift_comp_chk.isChecked(),
            reject_satellite_trails=self.reject_satellites_chk.isChecked(),
            target_group_key="" if auto else self.selected_group_scope(),
        )

    def _emit_thresholds(self) -> None:
        if not self._loading_preset:
            self.thresholds_changed.emit(self.current_thresholds())

    def set_manual_cutoff_from_frame(
        self,
        metric_key: str,
        value: float | dict[str, float],
    ) -> None:
        """Switch to Manual mode, seed sliders from the current Auto cutoffs if transitioning,
        copy the reference frame's metric(s), and re-evaluate immediately."""
        self._loading_preset = True
        try:
            was_auto = self.auto_threshold_chk.isChecked()
            if was_auto:
                if self._last_effective is not None:
                    eff = self._last_effective
                    selected_grp = self.selected_group_scope()
                    if selected_grp and selected_grp in eff.group_thresholds:
                        eff = eff.group_thresholds[selected_grp]
                    self.star_spin.setValue(
                        max(self.star_spin.minimum(), min(self.star_spin.maximum(), int(eff.min_star_count)))
                    )
                    self.median_spin.setValue(
                        max(
                            self.median_spin.minimum(),
                            min(self.median_spin.maximum(), int(round(eff.max_median_adu))),
                        )
                    )
                    self.fwhm_spin.setValue(
                        max(self.fwhm_spin.minimum(), min(self.fwhm_spin.maximum(), float(eff.max_fwhm_px)))
                    )
                    self.ecc_spin.setValue(
                        max(self.ecc_spin.minimum(), min(self.ecc_spin.maximum(), float(eff.max_eccentricity)))
                    )
                    self.cloud_spin.setValue(
                        max(self.cloud_spin.minimum(), min(self.cloud_spin.maximum(), float(eff.max_faint_cloud)))
                    )
                self.auto_threshold_chk.setChecked(False)
                self._on_auto_mode_toggled(False)

            updates = value if isinstance(value, dict) else {metric_key: float(value)}
            if any(k in updates for k in ("max_median_adu", "max_fwhm_px", "max_eccentricity")):
                self.advanced_toggle_btn.setChecked(True)
            if "min_star_count" in updates:
                val = int(round(updates["min_star_count"]))
                self.star_spin.setValue(max(self.star_spin.minimum(), min(self.star_spin.maximum(), val)))
            if "max_median_adu" in updates:
                val = int(round(updates["max_median_adu"]))
                self.median_spin.setValue(
                    max(self.median_spin.minimum(), min(self.median_spin.maximum(), val))
                )
            if "max_fwhm_px" in updates:
                val = float(updates["max_fwhm_px"])
                self.fwhm_spin.setValue(
                    max(self.fwhm_spin.minimum(), min(self.fwhm_spin.maximum(), val))
                )
            if "max_eccentricity" in updates:
                val = float(updates["max_eccentricity"])
                self.ecc_spin.setValue(
                    max(self.ecc_spin.minimum(), min(self.ecc_spin.maximum(), val))
                )
            if "max_faint_cloud" in updates:
                val = float(updates["max_faint_cloud"])
                self.cloud_spin.setValue(
                    max(self.cloud_spin.minimum(), min(self.cloud_spin.maximum(), val))
                )
        finally:
            self._loading_preset = False
        self._emit_thresholds()

    def apply_threshold_config(self, config: ThresholdConfig) -> None:
        """Apply a ThresholdConfig to UI controls and emit a single thresholds_changed signal."""
        self._loading_preset = True
        try:
            self.auto_threshold_chk.setChecked(config.auto_mode)
            self.sigma_spin.setValue(float(config.sigma_multiplier))
            self.drift_comp_chk.setChecked(bool(config.drift_compensation))
            self.reject_satellites_chk.setChecked(bool(config.reject_satellite_trails))
            self.star_spin.setValue(int(config.min_star_count))
            self.median_spin.setValue(int(round(config.max_median_adu)))
            self.fwhm_spin.setValue(float(config.max_fwhm_px))
            self.ecc_spin.setValue(float(config.max_eccentricity))
            self.cloud_spin.setValue(float(config.max_faint_cloud))
            self._on_auto_mode_toggled(config.auto_mode)
        finally:
            self._loading_preset = False
        self._emit_thresholds()

    def _load_presets(self, select_name: str | None = None) -> None:
        if self._preset_store is None:
            self.preset_combo.setEnabled(False)
            self.save_preset_btn.setEnabled(False)
            self.delete_preset_btn.setEnabled(False)
            return
        self._loading_preset = True
        try:
            self._preset_store.ensure_default_presets()
            presets = self._preset_store.list_presets()
            self.preset_combo.clear()
            for preset in presets:
                self.preset_combo.addItem(preset.name)
            if select_name:
                idx = self.preset_combo.findText(select_name)
                if idx >= 0:
                    self.preset_combo.setCurrentIndex(idx)
            else:
                idx = self.preset_combo.findText("Best Frames (Strict)")
                if idx >= 0:
                    self.preset_combo.setCurrentIndex(idx)
        finally:
            self._loading_preset = False

    def _on_preset_selected(self, name: str) -> None:
        if self._loading_preset or self._preset_store is None or not name:
            return
        preset = self._preset_store.load_preset(name)
        if preset is None:
            return
        self.apply_threshold_config(preset.to_threshold_config())

    def save_threshold_preset(self, name: str) -> Path | None:
        """Persist current threshold controls under ``name`` in ./data/presets/."""
        if self._preset_store is None:
            return None
        cleaned = name.strip()
        if not cleaned:
            return None
        preset = ThresholdPreset.from_threshold_config(cleaned, self.current_thresholds())
        saved = self._preset_store.save_preset(preset)
        self._load_presets(select_name=cleaned)
        return saved

    def _save_preset_dialog(self) -> None:
        if self._preset_store is None:
            return
        current = self.preset_combo.currentText().strip() or "Custom Preset"
        name, ok = QInputDialog.getText(
            self,
            "Save Threshold Preset",
            "Preset name (saved as JSON in ./data/presets/):",
            text=current,
        )
        if ok and name.strip():
            self.save_threshold_preset(name.strip())

    def _delete_current_preset(self) -> None:
        if self._preset_store is None:
            return
        name = self.preset_combo.currentText().strip()
        if not name:
            return
        if self._preset_store.delete_preset(name):
            self._load_presets()
