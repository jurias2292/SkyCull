"""Right column panel: batch rename, calibration organizer, dry-run preview, summary, and destination execute."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from skycull.core.exporter import (
    CALIBRATION_FRAME_TYPES,
    DEFAULT_CALIBRATION_PATTERN,
    DEFAULT_RENAME_PATTERN,
    ExecutionResult,
    PlannedTransfer,
    export_metrics_csv,
    format_astrobin_summary,
    format_session_summary,
    format_social_summary,
    organize_calibration_frames,
    plan_batch_rename,
    plan_calibration_organization,
    render_rename_filename,
    summary_csv_path_for,
)
from skycull.core.models import EquipmentProfile, FrameRecord, SessionRecord
from skycull.core.worker import TransferWorker


class _WrappingPreviewLabel(QLabel):
    """QLabel that wraps long unbroken filenames anywhere without widening its parent pane."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(0)
        self.setWordWrap(True)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        avail = max(80, width - 4)
        rect = self.fontMetrics().boundingRect(
            QRect(0, 0, avail, 10000),
            int(Qt.TextFlag.TextWrapAnywhere | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            self.text(),
        )
        return max(self.fontMetrics().height() + 4, rect.height() + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().height() + 4)

    def sizeHint(self) -> QSize:
        w = self.width() if self.width() > 60 else 280
        return QSize(0, self.heightForWidth(w))

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)
        self.updateGeometry()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        flags = int(
            Qt.TextFlag.TextWrapAnywhere
            | Qt.AlignmentFlag.AlignLeft
            | Qt.AlignmentFlag.AlignVCenter
        )
        painter.drawText(self.contentsRect(), flags, self.text())


class RightExportPanel(QWidget):
    """Right column: batch rename, calibration organizer, dry-run preview, exports, and bottom destination+Start."""

    destination_changed = Signal(str)
    operation_mode_changed = Signal(str)
    transfers_completed = Signal(object)  # ExecutionResult
    status_message = Signal(str)
    profile_selected = Signal(str)
    edit_profile_requested = Signal()

    def __init__(
        self,
        manifest_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._manifest_dir = Path(manifest_dir) if manifest_dir is not None else None
        self._active_profile = EquipmentProfile()
        self._syncing_profile_combo = False
        self._active_session: SessionRecord | None = None
        self._frames: list[FrameRecord] = []
        self._origin_dir = ""
        self._destination_dir = ""
        self._last_exported_dir: Path | None = None
        self._active_preview_kind = "combined"
        self._last_plan: list[PlannedTransfer] = []
        self._transfer_worker: TransferWorker | None = None
        self.suppress_completion_dialogs = False

        self._build_ui()
        self._update_rename_preview()
        self._refresh_summary_preview()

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

        step_hdr = QLabel("4. Export — Rename, Organize & Summaries")
        step_hdr.setStyleSheet(
            "font-size: 9.5pt; font-weight: 700; color: #38bdf8; padding: 1px 2px;"
        )
        layout.addWidget(step_hdr)

        # Natural top-to-bottom workflow: configure -> preview -> summaries -> destination & Start
        layout.addWidget(self._build_rename_group())
        layout.addWidget(self._build_calibration_group())
        layout.addWidget(self._build_dry_run_group())
        layout.addWidget(self._build_exports_group())
        layout.addWidget(self._build_destination_group())
        layout.addStretch(1)

        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _build_rename_group(self) -> QGroupBox:
        group = QGroupBox("Filename & Transfer Mode")
        layout = QVBoxLayout(group)
        layout.setSpacing(7)

        self.keep_original_names_chk = QCheckBox("Keep original filenames")
        self.keep_original_names_chk.setChecked(True)
        self.keep_original_names_chk.setToolTip(
            "When checked, files are copied or moved with their exact original filenames "
            "(collision safety still prevents overwrites). Uncheck to enable custom renaming."
        )
        self.keep_original_names_chk.toggled.connect(self._on_keep_original_toggled)

        self.include_telescope_lights_chk = QCheckBox("Include telescope name in Light filename")
        self.include_telescope_lights_chk.setChecked(False)
        self.include_telescope_lights_chk.setToolTip(
            "Prepends the sanitized telescope name (from the active Equipment Profile, falling back "
            "to the FITS/XISF TELESCOP header) to Light filenames—works with both Keep original "
            "filenames and custom rename patterns."
        )
        self.include_telescope_lights_chk.toggled.connect(self._on_rename_pattern_changed)

        self.pattern_edit = QLineEdit(DEFAULT_RENAME_PATTERN)
        self.pattern_edit.textChanged.connect(self._on_rename_pattern_changed)

        self._rename_chips: list[QPushButton] = []
        chips_row_1 = QHBoxLayout()
        chips_row_1.setSpacing(4)
        for token in ("{telescope}", "{target}", "{filter}"):
            chip = QPushButton(token)
            chip.setProperty("variant", "chip")
            chip.clicked.connect(lambda _checked=False, tok=token: self._insert_token(tok))
            chips_row_1.addWidget(chip)
            self._rename_chips.append(chip)
        chips_row_1.addStretch(1)

        chips_row_2 = QHBoxLayout()
        chips_row_2.setSpacing(4)
        for token in ("{exptime}", "{date}", "{seq:03d}"):
            chip = QPushButton(token)
            chip.setProperty("variant", "chip")
            chip.clicked.connect(lambda _checked=False, tok=token: self._insert_token(tok))
            chips_row_2.addWidget(chip)
            self._rename_chips.append(chip)
        chips_row_2.addStretch(1)

        self.rename_pattern_container = QWidget()
        pat_layout = QVBoxLayout(self.rename_pattern_container)
        pat_layout.setContentsMargins(0, 0, 0, 0)
        pat_layout.setSpacing(4)
        pat_layout.addWidget(QLabel("Custom Rename Pattern"))
        pat_layout.addWidget(self.pattern_edit)
        pat_layout.addLayout(chips_row_1)
        pat_layout.addLayout(chips_row_2)

        self.rename_preview_lbl = _WrappingPreviewLabel()
        self.rename_preview_lbl.setProperty("role", "mono")

        mode_row = QHBoxLayout()
        self.copy_radio = QRadioButton("Copy (Safe Default)")
        self.copy_radio.setChecked(True)
        self.move_radio = QRadioButton("Move (Confirm)")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.copy_radio)
        self._mode_group.addButton(self.move_radio)
        self.copy_radio.toggled.connect(self._on_mode_changed)
        mode_row.addWidget(self.copy_radio)
        mode_row.addWidget(self.move_radio)

        self.rename_dry_run_btn = QPushButton("Preview File Mapping")
        self.rename_dry_run_btn.setToolTip(
            "Builds a safe dry-run table below showing where every file will be copied or moved "
            "(auto-sorted into Lights / Flats / Bias / Darks) before any files are touched on disk."
        )
        self.rename_dry_run_btn.clicked.connect(self.preview_current_scope)

        layout.addWidget(self.keep_original_names_chk)
        layout.addWidget(self.include_telescope_lights_chk)
        layout.addWidget(self.rename_pattern_container)
        layout.addWidget(self.rename_preview_lbl)
        layout.addLayout(mode_row)
        layout.addWidget(self.rename_dry_run_btn)

        # Apply default Keep Original Filenames state
        self._on_keep_original_toggled(True)
        return group

    def _build_calibration_group(self) -> QGroupBox:
        group = QGroupBox("Calibration Organizer (Flats / Darks / Biases)")
        layout = QVBoxLayout(group)
        layout.setSpacing(7)

        self.flats_pattern_edit = QLineEdit(DEFAULT_CALIBRATION_PATTERN)
        self.flats_pattern_edit.textChanged.connect(self._on_calibration_pattern_changed)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(4)
        for token in ("{type}", "{telescope}", "{obs_night}", "{filter}"):
            chip = QPushButton(token)
            chip.setProperty("variant", "chip")
            chip.clicked.connect(
                lambda _checked=False, tok=token: self.flats_pattern_edit.insert(tok)
            )
            chips_row.addWidget(chip)
        chips_row.addStretch(1)

        self.include_telescope_cal_chk = QCheckBox(
            "Include telescope name in calibration filename"
        )
        self.include_telescope_cal_chk.setChecked(False)
        self.include_telescope_cal_chk.setToolTip(
            "Prepends the sanitized telescope name (from the active Equipment Profile, falling back "
            "to the FITS/XISF TELESCOP header) to exported Flat, Dark, and Bias filenames."
        )
        self.include_telescope_cal_chk.toggled.connect(self._on_calibration_pattern_changed)

        self.convert_cal_xisf_chk = QCheckBox(
            "Convert calibration files (Flats / Darks / Bias) to .xisf on export"
        )
        self.convert_cal_xisf_chk.setChecked(False)
        self.convert_cal_xisf_chk.setToolTip(
            "When checked, exported Flats, Darks, and Bias (.fit/.fits/.fts) are converted to "
            "standard XISF 1.0 (.xisf) preserving exact pixel bit depth and FITS "
            "headers. Lights stay .fit/.fits and original source files remain untouched."
        )
        self.convert_cal_xisf_chk.toggled.connect(self._on_calibration_pattern_changed)

        self.flats_count_lbl = QLabel(
            "Detected: 0 flats · 0 darks · 0 biases (graceful no-op when none present)"
        )
        self.flats_count_lbl.setProperty("role", "muted")
        self.flats_count_lbl.setWordWrap(True)
        self.flats_count_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.flats_count_lbl.setMinimumWidth(0)

        self.flats_dry_run_btn = QPushButton("Preview Calibration Mapping")
        self.flats_dry_run_btn.clicked.connect(self.preview_organize_calibration)

        layout.addWidget(QLabel("Destination Subfolder Pattern"))
        layout.addWidget(self.flats_pattern_edit)
        layout.addLayout(chips_row)
        layout.addWidget(self.include_telescope_cal_chk)
        layout.addWidget(self.convert_cal_xisf_chk)
        layout.addWidget(self.flats_count_lbl)
        layout.addWidget(self.flats_dry_run_btn)
        return group

    def _build_dry_run_group(self) -> QGroupBox:
        group = QGroupBox("Dry-Run Preview (Source → Destination)")
        layout = QVBoxLayout(group)
        layout.setSpacing(6)

        self.dry_run_header_lbl = QLabel("No frames queued yet.")
        self.dry_run_header_lbl.setProperty("role", "muted")
        self.dry_run_header_lbl.setWordWrap(True)
        self.dry_run_header_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.dry_run_header_lbl.setMinimumWidth(0)

        self.dry_run_table = QTableWidget(0, 2)
        self.dry_run_table.setHorizontalHeaderLabels(["Source", "Destination"])
        self.dry_run_table.verticalHeader().setVisible(False)
        self.dry_run_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dry_run_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.dry_run_table.setAlternatingRowColors(False)
        self.dry_run_table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.dry_run_table.setMinimumWidth(0)
        self.dry_run_table.setMinimumHeight(125)
        self.dry_run_table.setMaximumHeight(185)
        header = self.dry_run_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        layout.addWidget(self.dry_run_header_lbl)
        layout.addWidget(self.dry_run_table)
        return group

    def _build_exports_group(self) -> QGroupBox:
        group = QGroupBox("CSV & Session Summary")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        rig_row = QHBoxLayout()
        rig_row.setSpacing(5)
        rig_lbl = QLabel("Active Rig:")
        rig_lbl.setProperty("role", "muted")
        self.profile_combo = QComboBox()
        self.profile_combo.addItem("Default Rig")
        self.profile_combo.setToolTip(
            "Select the equipment profile used for summary copy and {telescope} filename tokens."
        )
        self.profile_combo.currentTextChanged.connect(self._on_export_profile_changed)
        self.edit_profile_btn = QPushButton("Edit")
        self.edit_profile_btn.setProperty("variant", "compact")
        self.edit_profile_btn.setToolTip("Edit or add saved Equipment Profiles.")
        self.edit_profile_btn.clicked.connect(self.edit_profile_requested.emit)
        rig_row.addWidget(rig_lbl)
        rig_row.addWidget(self.profile_combo, 1)
        rig_row.addWidget(self.edit_profile_btn)

        actions_row = QHBoxLayout()
        self.csv_btn = QPushButton("Export CSV")
        self.csv_btn.setToolTip(
            "Export clean, machine-readable frame metrics (with quality_score) to CSV, "
            "plus a companion *_summary.csv for per-night totals."
        )
        self.csv_btn.clicked.connect(self.export_csv_dialog)

        self.copy_summary_btn = QPushButton("Copy Summary")
        self.copy_summary_btn.setToolTip(
            "Copy a clean session summary (target, dates, counts, integration per filter, and gear) to the clipboard."
        )
        self.copy_summary_btn.clicked.connect(self.copy_summary)
        actions_row.addWidget(self.csv_btn, 1)
        actions_row.addWidget(self.copy_summary_btn, 1)

        self.summary_preview = QPlainTextEdit()
        self.summary_preview.setReadOnly(True)
        self.summary_preview.setMinimumHeight(130)

        layout.addLayout(rig_row)
        layout.addLayout(actions_row)
        layout.addWidget(QLabel("Session Summary Preview"))
        layout.addWidget(self.summary_preview)
        return group

    def _build_destination_group(self) -> QGroupBox:
        group = QGroupBox("Destination Folder & Execute")
        layout = QVBoxLayout(group)
        layout.setSpacing(7)

        scope_row = QHBoxLayout()
        self.export_scope_combo = QComboBox()
        self.export_scope_combo.addItems(
            [
                "Accepted Only (+ Calibration)",
                "Accepted + Rejected (All + Calibration)",
                "Accepted Lights Only",
                "Accepted + Rejected Lights (All)",
                "Rejected Lights Only",
                "Calibration Only (Flats / Bias / Darks)",
            ]
        )
        self.export_scope_combo.setToolTip(
            "Files are automatically sorted into Destination/Lights, Flats, Bias, and Darks "
            "(only creating subfolders that contain exported frames)."
        )
        self.export_scope_combo.currentIndexChanged.connect(lambda _i: self._refresh_active_preview())
        scope_row.addWidget(QLabel("Include:"))
        scope_row.addWidget(self.export_scope_combo, 1)

        dest_row = QHBoxLayout()
        dest_row.setSpacing(6)
        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("Choose destination folder...")
        self.dest_edit.editingFinished.connect(
            lambda: self.set_destination_dir(self.dest_edit.text().strip(), emit_signal=True)
        )
        self.dest_browse_btn = QPushButton("Browse...")
        self.dest_browse_btn.clicked.connect(self.browse_destination)
        self.start_btn = QPushButton("Start")
        self.start_btn.setProperty("variant", "primary")
        self.start_btn.setToolTip("Execute the configured Copy/Move batch operation into the destination folder.")
        self.start_btn.clicked.connect(self.start_export)
        dest_row.addWidget(self.dest_edit, 1)
        dest_row.addWidget(self.dest_browse_btn)
        dest_row.addWidget(self.start_btn)

        self.open_dest_btn = QPushButton("Open Destination Folder")
        self.open_dest_btn.setEnabled(False)
        self.open_dest_btn.setToolTip(
            "Opens the destination folder in File Explorer once files have been copied or moved."
        )
        self.open_dest_btn.clicked.connect(self.open_destination_folder)

        progress_row = QHBoxLayout()
        self.export_progress_bar = QProgressBar()
        self.export_progress_bar.setRange(0, 100)
        self.export_progress_bar.setValue(0)
        self.export_progress_bar.setTextVisible(True)
        self.export_cancel_btn = QPushButton("Cancel")
        self.export_cancel_btn.setProperty("variant", "reject")
        self.export_cancel_btn.clicked.connect(self.cancel_export)
        progress_row.addWidget(self.export_progress_bar, 1)
        progress_row.addWidget(self.export_cancel_btn)

        self.export_progress_container = QWidget()
        self.export_progress_container.setLayout(progress_row)
        self.export_progress_container.setVisible(False)

        layout.addLayout(scope_row)
        layout.addLayout(dest_row)
        layout.addWidget(self.open_dest_btn)
        layout.addWidget(self.export_progress_container)
        return group

    def _insert_token(self, token: str) -> None:
        self.pattern_edit.insert(token)

    def _on_rename_pattern_changed(self) -> None:
        self._update_rename_preview()
        if self._frames:
            self._refresh_active_preview()

    def _on_calibration_pattern_changed(self) -> None:
        if self._frames:
            self._refresh_active_preview()

    def _on_keep_original_toggled(self, keep_original: bool) -> None:
        self.rename_pattern_container.setVisible(not keep_original)
        self.pattern_edit.setEnabled(not keep_original)
        for chip in self._rename_chips:
            chip.setEnabled(not keep_original)
        self._update_rename_preview()
        if self._frames:
            self._refresh_active_preview()

    def keep_original_filenames(self) -> bool:
        return self.keep_original_names_chk.isChecked()

    def _active_telescope_name(self) -> str:
        return (self._active_profile.telescope or "").strip()

    def _update_rename_preview(self) -> None:
        sample_frame = next(
            (
                f
                for f in self._frames
                if f.frame_type in ("LIGHT", "UNKNOWN") and f.status == "ACCEPTED"
            ),
            None,
        ) or FrameRecord(
            file_name="Light_M 42_30.0s_LP_20261222-212552.fit",
            target_name="M 42",
            filter_name="LP",
            telescope_name="",
            exposure_s=30.0,
            obs_night="2026-12-22",
            sensor_temp_c=16.5,
            gain=200.0,
        )
        scope = self._active_telescope_name()
        inc_scope = self.include_telescope_lights_chk.isChecked()

        if self.keep_original_names_chk.isChecked():
            if inc_scope:
                from skycull.core.exporter import _prefix_telescope, _resolve_telescope_token

                tok = _resolve_telescope_token(sample_frame, scope)
                example = _prefix_telescope(sample_frame.file_name, tok)
                self.rename_preview_lbl.setText(f"Example: SkyCull/Lights/{example}")
            else:
                self.rename_preview_lbl.setText(
                    "Filenames: Original names preserved → SkyCull / {Lights, Flats, Bias, Darks}"
                )
            return

        try:
            rendered = render_rename_filename(
                sample_frame,
                pattern=self.pattern_edit.text(),
                seq=1,
                telescope_name=scope,
                include_telescope=inc_scope,
            )
            self.rename_preview_lbl.setText(f"Example: SkyCull/Lights/{rendered}")
        except ValueError as exc:
            self.rename_preview_lbl.setText(f"Pattern error: {exc}")

    def _on_mode_changed(self) -> None:
        mode = self.current_operation_mode()
        self.operation_mode_changed.emit(mode)
        if self._frames:
            self._refresh_active_preview()

    def current_operation_mode(self) -> str:
        return "COPY" if self.copy_radio.isChecked() else "MOVE"

    def set_origin_dir(self, origin_dir: str) -> None:
        self._origin_dir = origin_dir.strip()

    def destination_dir(self) -> str:
        return self._destination_dir

    def browse_destination(self) -> None:
        start_dir = self._destination_dir or self._origin_dir or "."
        folder = QFileDialog.getExistingDirectory(self, "Select Destination Folder", start_dir)
        if folder:
            self.set_destination_dir(folder, emit_signal=True)

    def set_destination_dir(self, destination_dir: str, emit_signal: bool = False) -> None:
        cleaned = destination_dir.strip()
        if cleaned != self._destination_dir:
            self._last_exported_dir = None
            self.open_dest_btn.setEnabled(False)
        self._destination_dir = cleaned
        if self.dest_edit.text().strip() != cleaned:
            self.dest_edit.setText(cleaned)
        if emit_signal:
            self.destination_changed.emit(cleaned)
        if self._frames:
            self._refresh_active_preview()

    def reset_export_state(self) -> None:
        """Disable the Open Destination Folder button until a new export completes."""
        self._last_exported_dir = None
        self.open_dest_btn.setEnabled(False)

    def open_destination_folder(self) -> bool:
        """Open the last exported destination folder in the OS file explorer."""
        target = self._last_exported_dir or (
            Path(self._destination_dir) if self._destination_dir else None
        )
        if target is None or not target.exists():
            self.status_message.emit("Destination folder does not exist yet.")
            return False
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))
        if opened:
            self.status_message.emit(f"Opened destination folder: {target}")
        return opened

    def set_session(self, session: SessionRecord | None) -> None:
        self._active_session = session
        self._refresh_summary_preview()

    def set_profile_choices(self, profile_names: list[str], active_name: str) -> None:
        """Synchronize the inline Export rig selector with the top-bar Equipment Profiles list."""
        self._syncing_profile_combo = True
        try:
            self.profile_combo.clear()
            for name in profile_names:
                self.profile_combo.addItem(name)
            idx = self.profile_combo.findText(active_name)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
        finally:
            self._syncing_profile_combo = False

    def _on_export_profile_changed(self, name: str) -> None:
        if not self._syncing_profile_combo and name.strip():
            self.profile_selected.emit(name.strip())

    def set_equipment_profile(self, profile: EquipmentProfile) -> None:
        self._active_profile = profile
        self._syncing_profile_combo = True
        try:
            idx = self.profile_combo.findText(profile.name)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
        finally:
            self._syncing_profile_combo = False
        self._update_rename_preview()
        self._refresh_summary_preview()
        if self._frames:
            self._refresh_active_preview()

    def _calibration_counts(self) -> tuple[int, int, int]:
        flats = sum(1 for f in self._frames if f.frame_type == "FLAT" and f.status != "REJECTED")
        darks = sum(1 for f in self._frames if f.frame_type == "DARK" and f.status != "REJECTED")
        biases = sum(1 for f in self._frames if f.frame_type == "BIAS" and f.status != "REJECTED")
        return flats, darks, biases

    def set_frames(self, frames: list[FrameRecord]) -> None:
        self._frames = list(frames)
        total_flats = sum(1 for f in self._frames if f.frame_type == "FLAT")
        total_darks = sum(1 for f in self._frames if f.frame_type == "DARK")
        total_biases = sum(1 for f in self._frames if f.frame_type == "BIAS")
        flats, darks, biases = self._calibration_counts()
        total_cal = total_flats + total_darks + total_biases
        if total_cal == 0:
            self.flats_count_lbl.setText(
                "Detected: 0 flats · 0 darks · 0 biases (graceful no-op when none present)"
            )
        else:
            f_txt = f"{flats}/{total_flats} matched flats" if flats != total_flats else f"{flats} flats"
            d_txt = f"{darks}/{total_darks} matched darks" if darks != total_darks else f"{darks} darks"
            b_txt = f"{biases}/{total_biases} matched biases" if biases != total_biases else f"{biases} biases"
            self.flats_count_lbl.setText(
                f"Detected: {f_txt} · {d_txt} · {b_txt} ({flats + darks + biases} ready)"
            )
        self._update_rename_preview()
        self._refresh_summary_preview()
        if self._frames:
            self._refresh_active_preview()
        else:
            self._populate_dry_run_table([], "No frames queued yet.")

    @staticmethod
    def _resolve_skycull_output_root(base_dir: Path) -> Path:
        """Automatically nest exports inside ``<base_dir>/SkyCull/`` unless already named ``SkyCull``."""
        return base_dir if base_dir.name.lower() == "skycull" else (base_dir / "SkyCull")

    def _effective_destination_dir(self, prompt_if_empty: bool = False) -> Path | None:
        if self._destination_dir:
            return self._resolve_skycull_output_root(Path(self._destination_dir))
        if prompt_if_empty:
            chosen = QFileDialog.getExistingDirectory(self, "Select Destination Folder")
            if chosen:
                self.set_destination_dir(chosen, emit_signal=True)
                return self._resolve_skycull_output_root(Path(chosen))
            return None
        if self._origin_dir:
            return self._resolve_skycull_output_root(Path(self._origin_dir))
        return Path("./SkyCull")

    def _display_destination_base(self, output_root: Path) -> Path:
        """Return the user-selected base folder so dry-run previews show ``SkyCull\\Lights\\...``."""
        if self._destination_dir:
            return Path(self._destination_dir)
        return output_root.parent if output_root.name.lower() == "skycull" else output_root

    def _populate_dry_run_table(
        self,
        transfers: list[PlannedTransfer],
        header_text: str,
        dest_root: Path | None = None,
    ) -> None:
        self._last_plan = list(transfers)
        self.dry_run_header_lbl.setText(header_text)
        self.dry_run_table.setRowCount(len(transfers))

        for row, item in enumerate(transfers):
            src_item = QTableWidgetItem(item.source.name)
            src_item.setToolTip(str(item.source))

            dest_label = item.destination.name
            if dest_root is not None:
                try:
                    dest_label = str(item.destination.relative_to(dest_root.resolve()))
                except ValueError:
                    dest_label = str(item.destination)
            if item.collision_adjusted:
                dest_label += " [unique]"
            dst_item = QTableWidgetItem(dest_label)
            dst_item.setToolTip(str(item.destination))

            self.dry_run_table.setItem(row, 0, src_item)
            self.dry_run_table.setItem(row, 1, dst_item)

    def _confirm_if_move(self, action_label: str, file_count: int) -> bool:
        if self.copy_radio.isChecked():
            return True
        reply = QMessageBox.warning(
            self,
            f"Confirm Move — {action_label}",
            f"Move mode will relocate {file_count} original FITS file(s) into the destination folder.\n\n"
            "Existing files will never be overwritten, but original source locations will change.\n"
            "Have you verified your backups before proceeding?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _scope_settings(self) -> tuple[str | None, bool]:
        """Return ``(light_status_filter_or_None, include_calibration)`` for the Include dropdown."""
        idx = self.export_scope_combo.currentIndex()
        mapping: dict[int, tuple[str | None, bool]] = {
            0: ("ACCEPTED", True),
            1: ("ALL", True),
            2: ("ACCEPTED", False),
            3: ("ALL", False),
            4: ("REJECTED", False),
            5: (None, True),
        }
        return mapping.get(idx, ("ACCEPTED", True))

    def _refresh_active_preview(self) -> list[PlannedTransfer]:
        return self.preview_current_scope(emit_status=False)

    def preview_current_scope(self, emit_status: bool = True) -> list[PlannedTransfer]:
        """Build and display the dry-run preview for the active Include scope and auto-sorted subfolders."""
        light_filter, include_cal = self._scope_settings()
        if light_filter is None and include_cal:
            return self.preview_organize_calibration(emit_status=emit_status)
        if light_filter is not None and not include_cal:
            return self.preview_batch_rename(emit_status=emit_status, status_filter=light_filter)
        return self.preview_combined_export(
            emit_status=emit_status,
            status_filter=light_filter or "ACCEPTED",
        )

    def preview_batch_rename(
        self,
        emit_status: bool = True,
        status_filter: str | None = None,
    ) -> list[PlannedTransfer]:
        """Build and display the live dry-run preview for LIGHT frames into Destination/Lights/."""
        self._active_preview_kind = "rename"
        effective_filter = status_filter or (self._scope_settings()[0] or "ACCEPTED")
        dest_root = self._effective_destination_dir(prompt_if_empty=False)
        assert dest_root is not None
        try:
            plan = plan_batch_rename(
                self._frames,
                destination_dir=dest_root,
                pattern=self.pattern_edit.text(),
                keep_original_names=self.keep_original_names_chk.isChecked(),
                status_filter=effective_filter,
                auto_sort_subfolders=True,
                telescope_name=self._active_telescope_name(),
                include_telescope=self.include_telescope_lights_chk.isChecked(),
            )
        except ValueError as exc:
            self._populate_dry_run_table([], f"Invalid pattern: {exc}")
            if emit_status:
                self.status_message.emit(str(exc))
            return []

        mode = self.current_operation_mode()
        dest_hint = str(dest_root) if self._destination_dir else f"{dest_root} (choose Destination below)"
        header = f"File Mapping Dry-Run ({mode}): {len(plan)} light(s) [{effective_filter}] → {dest_hint}"
        self._populate_dry_run_table(plan, header, dest_root=self._display_destination_base(dest_root))
        if emit_status:
            self.status_message.emit(header)
        return plan

    def convert_calibration_to_xisf(self) -> bool:
        return self.convert_cal_xisf_chk.isChecked()

    def preview_organize_calibration(self, emit_status: bool = True) -> list[PlannedTransfer]:
        """Build and display the dry-run preview for FLAT, DARK, and BIAS calibration frames."""
        self._active_preview_kind = "calibration"
        flats, darks, biases = self._calibration_counts()
        if flats + darks + biases == 0:
            msg = "No calibration frames found in the current session (0 flats, 0 darks, 0 biases) — nothing to organize."
            self._populate_dry_run_table([], msg)
            if emit_status:
                self.status_message.emit(msg)
            return []

        dest_root = self._effective_destination_dir(prompt_if_empty=False)
        assert dest_root is not None
        try:
            plan = plan_calibration_organization(
                self._frames,
                destination_dir=dest_root,
                subfolder_pattern=self.flats_pattern_edit.text(),
                frame_types=CALIBRATION_FRAME_TYPES,
                convert_to_xisf=self.convert_cal_xisf_chk.isChecked(),
                telescope_name=self._active_telescope_name(),
                include_telescope_in_name=self.include_telescope_cal_chk.isChecked(),
            )
        except ValueError as exc:
            self._populate_dry_run_table([], f"Invalid calibration pattern: {exc}")
            if emit_status:
                self.status_message.emit(str(exc))
            return []

        mode = self.current_operation_mode()
        xisf_note = " [→ .xisf]" if self.convert_cal_xisf_chk.isChecked() else ""
        header = (
            f"Calibration Dry-Run ({mode}{xisf_note}): {len(plan)} frame(s) "
            f"({flats}F/{darks}D/{biases}B) → {dest_root}"
        )
        self._populate_dry_run_table(plan, header, dest_root=self._display_destination_base(dest_root))
        if emit_status:
            self.status_message.emit(header)
        return plan

    def preview_organize_flats(self, emit_status: bool = True) -> list[PlannedTransfer]:
        """Backwards-compatible alias for previewing calibration frame organization."""
        return self.preview_organize_calibration(emit_status=emit_status)

    def preview_combined_export(
        self,
        emit_status: bool = True,
        status_filter: str = "ACCEPTED",
    ) -> list[PlannedTransfer]:
        """Build combined dry-run plan for lights + calibration auto-sorted into Lights/Flats/Bias/Darks."""
        self._active_preview_kind = "combined"
        dest_root = self._effective_destination_dir(prompt_if_empty=False)
        assert dest_root is not None
        try:
            lights_plan = plan_batch_rename(
                self._frames,
                destination_dir=dest_root,
                pattern=self.pattern_edit.text(),
                keep_original_names=self.keep_original_names_chk.isChecked(),
                status_filter=status_filter,
                auto_sort_subfolders=True,
                telescope_name=self._active_telescope_name(),
                include_telescope=self.include_telescope_lights_chk.isChecked(),
            )
            cal_plan = plan_calibration_organization(
                self._frames,
                destination_dir=dest_root,
                subfolder_pattern=self.flats_pattern_edit.text(),
                frame_types=CALIBRATION_FRAME_TYPES,
                convert_to_xisf=self.convert_cal_xisf_chk.isChecked(),
                telescope_name=self._active_telescope_name(),
                include_telescope_in_name=self.include_telescope_cal_chk.isChecked(),
                exclude_rejected=(status_filter != "ALL"),
            )
        except ValueError as exc:
            self._populate_dry_run_table([], f"Invalid pattern: {exc}")
            if emit_status:
                self.status_message.emit(str(exc))
            return []

        combined = lights_plan + cal_plan
        mode = self.current_operation_mode()
        dest_hint = str(dest_root) if self._destination_dir else f"{dest_root} (choose Destination below)"
        header = (
            f"Export Dry-Run ({mode}): {len(lights_plan)} light(s) [{status_filter}] + "
            f"{len(cal_plan)} calibration → {dest_hint}"
        )
        self._populate_dry_run_table(combined, header, dest_root=self._display_destination_base(dest_root))
        if emit_status:
            self.status_message.emit(header)
        return combined

    def _set_export_busy(self, busy: bool) -> None:
        self.start_btn.setEnabled(not busy)
        self.dest_browse_btn.setEnabled(not busy)
        self.export_progress_container.setVisible(busy)
        if not busy:
            self.export_progress_bar.setValue(0)

    def start_export(self) -> None:
        """Start background Copy/Move batch transfer for the selected scope."""
        if self._transfer_worker is not None and self._transfer_worker.isRunning():
            self.status_message.emit("A file transfer is already running — cancel it first.")
            return

        dest_root = self._effective_destination_dir(prompt_if_empty=True)
        if dest_root is None:
            self.status_message.emit("Export cancelled — no destination folder selected.")
            return

        plan = self._refresh_active_preview()
        if not plan:
            scope = self.export_scope_combo.currentText()
            if "Calibration" in scope and "Lights" not in scope:
                msg = "No calibration frames found in the current session (0 flats, 0 darks, 0 biases) — nothing to organize."
            else:
                msg = "No accepted light or calibration frames queued to export."
            self.status_message.emit(msg)
            return

        mode = self.current_operation_mode()
        if not self._confirm_if_move("Batch Export", len(plan)):
            self.status_message.emit("Move operation cancelled by user.")
            return

        self._set_export_busy(True)
        self.export_progress_bar.setMaximum(max(len(plan), 1))
        self.export_progress_bar.setValue(0)

        worker = TransferWorker(
            transfers=plan,
            mode=mode,
            manifest_dir=self._manifest_dir,
            operation="batch_export",
            parent=self,
        )
        worker.progress.connect(self._on_transfer_progress)
        worker.finished_transfers.connect(self._on_transfer_finished)
        worker.cancelled.connect(self._on_transfer_cancelled)
        worker.failed.connect(self._on_transfer_failed)
        worker.finished.connect(self._on_transfer_cleanup)
        self._transfer_worker = worker
        worker.start()

    def cancel_export(self) -> None:
        if self._transfer_worker is not None and self._transfer_worker.isRunning():
            self._transfer_worker.request_cancel()
            self.status_message.emit("Cancelling file transfer...")

    def wait_for_transfer(self, timeout_ms: int = 5000) -> None:
        if self._transfer_worker is not None and self._transfer_worker.isRunning():
            self._transfer_worker.request_cancel()
            self._transfer_worker.wait(timeout_ms)

    def _on_transfer_progress(self, current: int, total: int, message: str) -> None:
        safe_total = max(total, 1)
        safe_cur = min(current, safe_total)
        pct = int(round((safe_cur / safe_total) * 100))
        self.export_progress_bar.setMaximum(safe_total)
        self.export_progress_bar.setValue(safe_cur)
        self.export_progress_bar.setFormat(f"{pct}% ({safe_cur}/{safe_total})")
        self.status_message.emit(message)

    def _mark_export_folder_ready(self, result: ExecutionResult) -> None:
        if result.completed <= 0:
            return
        candidate: Path | None = None
        if self._destination_dir:
            skycull_out = self._resolve_skycull_output_root(Path(self._destination_dir))
            if skycull_out.is_dir():
                candidate = skycull_out
            elif Path(self._destination_dir).is_dir():
                candidate = Path(self._destination_dir)
        elif result.transfers:
            parent = result.transfers[0].destination.parent
            candidate = parent.parent if parent.parent.is_dir() else parent
        if candidate is not None and candidate.is_dir():
            self._last_exported_dir = candidate
            self.open_dest_btn.setEnabled(True)

    def _on_transfer_finished(self, result: ExecutionResult) -> None:
        self._set_export_busy(False)
        self._mark_export_folder_ready(result)
        self.status_message.emit(result.message)
        self.transfers_completed.emit(result)
        self._refresh_active_preview()

        if not self.suppress_completion_dialogs:
            verb = "copied" if result.mode == "COPY" else "moved"
            shown_dest = str(self._last_exported_dir or self._destination_dir)
            detail = (
                f"Your files have been {verb}.\n\n"
                f"Completed: {result.completed}/{result.total_planned} file(s)\n"
                f"Destination: {shown_dest}"
            )
            if result.manifest_path is not None:
                detail += f"\nManifest: {result.manifest_path.name}"
            if result.errors:
                detail += f"\nErrors: {len(result.errors)} (see manifest log)"
            QMessageBox.information(self, "Export Complete", detail)

    def _on_transfer_cancelled(self, result: ExecutionResult) -> None:
        self._set_export_busy(False)
        self._mark_export_folder_ready(result)
        self.status_message.emit(result.message)
        if result.transfers:
            self.transfers_completed.emit(result)
        self._refresh_active_preview()

    def _on_transfer_failed(self, error_text: str) -> None:
        self._set_export_busy(False)
        self.status_message.emit(f"Export failed: {error_text}")

    def _on_transfer_cleanup(self) -> None:
        if self._transfer_worker is not None:
            self._transfer_worker.deleteLater()
            self._transfer_worker = None

    def execute_organize_flats(self) -> ExecutionResult:
        """Synchronous helper (graceful no-op when 0 calibration frames exist)."""
        dest_root = self._effective_destination_dir(prompt_if_empty=False)
        result = organize_calibration_frames(
            self._frames,
            destination_dir=dest_root or Path("./SkyCull"),
            subfolder_pattern=self.flats_pattern_edit.text(),
            mode=self.current_operation_mode(),
            manifest_dir=self._manifest_dir,
            convert_to_xisf=self.convert_cal_xisf_chk.isChecked(),
            telescope_name=self._active_telescope_name(),
            include_telescope_in_name=self.include_telescope_cal_chk.isChecked(),
        )
        self.status_message.emit(result.message)
        if result.transfers:
            self.transfers_completed.emit(result)
        return result

    def export_csv_to_path(self, output_path: str | Path) -> Path:
        """Export clean tabular frame metrics to ``output_path`` plus companion ``*_summary.csv``."""
        saved = export_metrics_csv(self._frames, output_path, session=self._active_session)
        sum_path = summary_csv_path_for(saved)
        self.status_message.emit(
            f"Exported clean CSV ({len(self._frames)} frames): {saved.name} + {sum_path.name}"
        )
        return saved

    def export_csv_dialog(self) -> Path | None:
        """Prompt for a CSV destination and write all frame metrics + session night summaries."""
        if not self._frames:
            self.status_message.emit("No frames loaded to export to CSV.")
            return None

        default_dir = self._destination_dir or self._origin_dir or "."
        target_slug = (
            (self._active_session.target_name if self._active_session else "")
            or next((f.target_name for f in self._frames if f.target_name), "")
            or "skycull_session"
        )
        suggested = str(Path(default_dir) / f"{target_slug}_metrics.csv")
        selected, _filter = QFileDialog.getSaveFileName(
            self,
            "Export Frame Metrics & Session Summary (CSV)",
            suggested,
            "CSV Files (*.csv);;All Files (*)",
        )
        if not selected:
            return None
        return self.export_csv_to_path(selected)

    def build_summary_text(self, style: str = "unified") -> str:
        if style == "social":
            return format_social_summary(
                self._frames,
                profile=self._active_profile,
                session=self._active_session,
            )
        if style == "astrobin":
            return format_astrobin_summary(
                self._frames,
                profile=self._active_profile,
                session=self._active_session,
            )
        return format_session_summary(
            self._frames,
            profile=self._active_profile,
            session=self._active_session,
        )

    def _refresh_summary_preview(self) -> None:
        self.summary_preview.setPlainText(self.build_summary_text("unified"))

    def copy_summary(self) -> str:
        """Copy the unified session summary to the system clipboard."""
        text = self.build_summary_text("unified")
        self.summary_preview.setPlainText(text)
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.status_message.emit("Session summary copied to clipboard.")
        return text
