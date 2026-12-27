"""Left column panel: equipment profile selector, Lights/Flats/Darks/Bias intake, nights, and thresholds."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from skycull.core.models import EffectiveThresholds, EquipmentProfile, FrameRecord, ThresholdConfig
from skycull.utils.presets import ThresholdPreset, ThresholdPresetStore
from skycull.utils.profiles import ProfileStore

FITS_FILE_DIALOG_FILTER = (
    "Astro Images (*.fit *.fits *.fts *.xisf);;"
    "FITS Images (*.fit *.fits *.fts);;"
    "XISF Images (*.xisf);;"
    "All Files (*.*)"
)

THRESHOLD_HELP_TEXT: dict[str, tuple[str, str]] = {
    "auto": (
        "Auto Thresholds (MAD / IQR)",
        "Automatically detects outlier frames separately for each (Filter, Exposure) group "
        "using robust median/MAD/IQR statistics—plus edge obstruction checks for roof beams "
        "or trees.\n\nUncheck to take full manual control with the sliders below.",
    ),
    "sigma": (
        "Sigma / Sensitivity (MAD / IQR Multiplier)",
        "Controls how tightly Auto mode rejects statistical outliers relative to each group's "
        "median and robust spread (1.4826 × MAD, falling back to IQR).\n\n"
        "Strict (1.5σ) keeps only your cleanest frames; Balanced (2.5σ) is the default; "
        "Lenient (3.5σ) tolerates wider seeing/sky variation.",
    ),
    "drift": (
        "Sky Brightness Drift Compensation (Rolling Median)",
        "Compares each frame's Median / BG (ADU) against a local rolling median of ~9 neighboring "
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
        "Obstruction / Gradient (Auto)",
        "Checks the outer 15% border of each frame for sudden bright or dark anomalies "
        "(such as a balcony roof beam, tree branch, or localized cloud band) while ignoring "
        "centered bright nebulae like M42.\n\n"
        "Active automatically in Auto mode; frames with >2.5σ border excess above baseline are flagged.",
    ),
}


class LeftIntakePanel(QWidget):
    """Left column: compact Equipment Profile selector, 4-row Origin intake, multi-night list, and thresholds."""

    origin_changed = Signal(str)
    thresholds_changed = Signal(object)
    profile_changed = Signal(object)
    add_profile_requested = Signal()
    edit_profile_requested = Signal()
    scan_requested = Signal()
    reset_session_requested = Signal()
    cancel_requested = Signal()
    auto_match_calibration_toggled = Signal(bool)
    auto_match_flats_toggled = auto_match_calibration_toggled  # backwards-compatible alias
    browse_sessions_requested = Signal()
    session_goals_requested = Signal()

    def __init__(
        self,
        profile_store: ProfileStore,
        preset_store: ThresholdPresetStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._profile_store = profile_store
        self._preset_store = preset_store
        self._loading_profile = False
        self._loading_preset = False
        self._syncing_sigma = False
        self._session_name_user_edited = False
        self._last_effective: EffectiveThresholds | None = None
        self._group_labels: list[str] = []
        self._selected_input_paths: list[str] = []
        self._calibration_edits: dict[str, QLineEdit] = {}
        self._calibration_selected_paths: dict[str, list[str]] = {
            "FLAT": [],
            "DARK": [],
            "BIAS": [],
        }
        self._help_buttons: dict[str, QToolButton] = {}
        self._build_ui()
        self._load_presets()
        self.refresh_profiles()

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

        layout.addWidget(self._build_profile_group())
        layout.addWidget(self._build_intake_group())
        layout.addWidget(self._build_session_group())
        layout.addWidget(self._build_thresholds_group())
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

    def _build_profile_group(self) -> QGroupBox:
        group = QGroupBox("1. Equipment Profile")
        layout = QVBoxLayout(group)
        layout.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.profile_combo = QComboBox()
        self.profile_combo.currentTextChanged.connect(self._on_profile_selected)
        self.add_profile_btn = QPushButton("Add New...")
        self.add_profile_btn.clicked.connect(self.add_profile_requested.emit)
        self.edit_profile_btn = QPushButton("Edit")
        self.edit_profile_btn.clicked.connect(self.edit_profile_requested.emit)
        row.addWidget(self.profile_combo, 1)
        row.addWidget(self.add_profile_btn)
        row.addWidget(self.edit_profile_btn)

        self.profile_summary_lbl = QLabel("No gear details set yet — click Edit to customize.")
        self.profile_summary_lbl.setProperty("role", "muted")
        self.profile_summary_lbl.setWordWrap(True)

        layout.addLayout(row)
        layout.addWidget(self.profile_summary_lbl)
        return group

    def _make_clear_button(self, tooltip: str) -> QPushButton:
        btn = QPushButton("×")
        btn.setProperty("variant", "iconClear")
        btn.setFixedSize(24, 24)
        btn.setToolTip(tooltip)
        return btn

    def _build_calibration_row(
        self,
        label_text: str,
        frame_type: str,
        placeholder: str,
    ) -> tuple[QVBoxLayout, QLineEdit, QPushButton, QPushButton, QPushButton]:
        block = QVBoxLayout()
        block.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(4)

        lbl = QLabel(f"{label_text}:")
        lbl.setFixedWidth(44)
        lbl.setProperty("role", "muted")

        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.editingFinished.connect(
            lambda ft=frame_type, ed=edit: self._on_calibration_text_edited(ft, ed)
        )

        clear_btn = self._make_clear_button(f"Clear {label_text} selection")
        clear_btn.clicked.connect(
            lambda _checked=False, ft=frame_type: self.clear_calibration_origin(ft)
        )

        top.addWidget(lbl)
        top.addWidget(edit, 1)
        top.addWidget(clear_btn)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        btns.setContentsMargins(48, 0, 0, 2)

        browse_folder_btn = QPushButton("Browse Folder...")
        browse_folder_btn.setProperty("variant", "compact")
        browse_folder_btn.setToolTip(
            f"Select an optional folder containing {label_text} FITS frames."
        )
        browse_folder_btn.clicked.connect(
            lambda _checked=False, ft=frame_type, title=label_text: self.browse_calibration_folder(
                ft, title
            )
        )

        browse_files_btn = QPushButton("Browse Files...")
        browse_files_btn.setProperty("variant", "compact")
        browse_files_btn.setToolTip(
            f"Multi-select individual {label_text} FITS files (useful when one folder holds multiple nights/filters)."
        )
        browse_files_btn.clicked.connect(
            lambda _checked=False, ft=frame_type, title=label_text: self.browse_calibration_files(
                ft, title
            )
        )

        btns.addWidget(browse_folder_btn, 1)
        btns.addWidget(browse_files_btn, 1)

        block.addLayout(top)
        block.addLayout(btns)
        self._calibration_edits[frame_type] = edit
        return block, edit, browse_folder_btn, browse_files_btn, clear_btn

    def _build_intake_group(self) -> QGroupBox:
        group = QGroupBox("2. Origin / Intake")
        layout = QVBoxLayout(group)
        layout.setSpacing(6)

        # Row 1: Lights (supports Folder or multi-select Files + Clear)
        lights_top = QHBoxLayout()
        lights_top.setSpacing(4)
        lights_lbl = QLabel("Lights:")
        lights_lbl.setFixedWidth(44)
        self.lights_edit = QLineEdit()
        self.lights_edit.setPlaceholderText("Lights folder or FITS files...")
        self.lights_edit.editingFinished.connect(self._on_origin_text_edited)
        self.origin_edit = self.lights_edit  # alias for callers/tests
        self.clear_lights_btn = self._make_clear_button("Clear Lights selection")
        self.clear_lights_btn.clicked.connect(self.clear_lights_origin)
        lights_top.addWidget(lights_lbl)
        lights_top.addWidget(self.lights_edit, 1)
        lights_top.addWidget(self.clear_lights_btn)

        lights_btns = QHBoxLayout()
        lights_btns.setSpacing(6)
        lights_btns.setContentsMargins(48, 0, 0, 2)
        self.browse_folder_btn = QPushButton("Browse Folder...")
        self.browse_folder_btn.setProperty("variant", "compact")
        self.browse_folder_btn.setToolTip("Select a folder of Light FITS sub-frames.")
        self.browse_folder_btn.clicked.connect(self.browse_origin_folder)
        self.browse_files_btn = QPushButton("Browse Files...")
        self.browse_files_btn.setProperty("variant", "compact")
        self.browse_files_btn.setToolTip("Multi-select individual Light FITS files.")
        self.browse_files_btn.clicked.connect(self.browse_origin_files)
        lights_btns.addWidget(self.browse_folder_btn, 1)
        lights_btns.addWidget(self.browse_files_btn, 1)

        # Rows 2–4: Optional independent calibration folders or multi-selected files (Flats, Darks, Bias)
        (
            flats_row,
            self.flats_edit,
            self.browse_flats_btn,
            self.browse_flats_files_btn,
            self.clear_flats_btn,
        ) = self._build_calibration_row("Flats", "FLAT", "Optional Flats folder or files...")
        (
            darks_row,
            self.darks_edit,
            self.browse_darks_btn,
            self.browse_darks_files_btn,
            self.clear_darks_btn,
        ) = self._build_calibration_row("Darks", "DARK", "Optional Darks folder or files...")
        (
            bias_row,
            self.bias_edit,
            self.browse_bias_btn,
            self.browse_bias_files_btn,
            self.clear_bias_btn,
        ) = self._build_calibration_row("Bias", "BIAS", "Optional Bias folder or files...")

        # Action row: Scan & Analyze + Reset / Clear Session
        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        self.scan_btn = QPushButton("Scan & Analyze Session")
        self.scan_btn.setProperty("variant", "primary")
        self.scan_btn.clicked.connect(self.scan_requested.emit)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setToolTip(
            "Clear all origin paths, loaded frames, preview, metrics, scatter plot, and filmstrip "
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
        self.auto_match_flats_chk = self.auto_match_calibration_chk  # backwards-compatible alias

        layout.addLayout(lights_top)
        layout.addLayout(lights_btns)
        layout.addLayout(flats_row)
        layout.addLayout(darks_row)
        layout.addLayout(bias_row)
        layout.addWidget(self.auto_match_calibration_chk)
        layout.addLayout(action_row)
        layout.addWidget(self.append_session_chk)
        layout.addWidget(self.progress_container)
        return group

    def _build_session_group(self) -> QGroupBox:
        group = QGroupBox("3. Multi-Night Session Grouping")
        layout = QVBoxLayout(group)
        layout.setSpacing(6)

        form = QFormLayout()
        form.setSpacing(6)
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
        self.nights_list.setMaximumHeight(82)
        self.nights_list.addItem("No observing nights loaded yet")
        self.nights_list.setEnabled(False)

        session_btns = QHBoxLayout()
        session_btns.setSpacing(6)
        self.browse_sessions_btn = QPushButton("Saved Sessions...")
        self.browse_sessions_btn.clicked.connect(self.browse_sessions_requested.emit)
        self.session_goals_btn = QPushButton("Session Goals...")
        self.session_goals_btn.setToolTip(
            "Open the Session Goals & Progress bar chart to track acquired vs. target frames/hours per filter."
        )
        self.session_goals_btn.clicked.connect(self.session_goals_requested.emit)
        session_btns.addWidget(self.browse_sessions_btn, 1)
        session_btns.addWidget(self.session_goals_btn, 1)

        layout.addLayout(form)
        layout.addWidget(self.nights_list)
        layout.addLayout(session_btns)
        return group

    def _build_thresholds_group(self) -> QGroupBox:
        group = QGroupBox("4. Rejection Thresholds")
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
        self.auto_threshold_chk = QCheckBox("Auto Thresholds (MAD / IQR)")
        self.auto_threshold_chk.setChecked(True)
        self.auto_threshold_chk.toggled.connect(self._on_auto_mode_toggled)
        auto_row.addWidget(self.auto_threshold_chk, 1)
        auto_row.addWidget(self._make_help_button("auto"))
        layout.addLayout(auto_row)

        # Sigma / Sensitivity multiplier (MAD/IQR relative sigma culling)
        sigma_row = QHBoxLayout()
        sigma_row.setSpacing(5)
        sigma_lbl = QLabel("Sigma:")
        self.sigma_combo = QComboBox()
        self.sigma_combo.addItems(
            ["Strict (1.5σ)", "Balanced (2.5σ)", "Lenient (3.5σ)", "Custom"]
        )
        self.sigma_combo.setCurrentIndex(1)
        self.sigma_combo.currentIndexChanged.connect(self._on_sigma_combo_changed)
        self.sigma_spin = QDoubleSpinBox()
        self.sigma_spin.setRange(1.0, 5.0)
        self.sigma_spin.setDecimals(1)
        self.sigma_spin.setSingleStep(0.1)
        self.sigma_spin.setSuffix("σ")
        self.sigma_spin.setValue(2.5)
        self.sigma_spin.setFixedWidth(64)
        self.sigma_spin.valueChanged.connect(self._on_sigma_spin_changed)
        sigma_row.addWidget(sigma_lbl)
        sigma_row.addWidget(self.sigma_combo, 1)
        sigma_row.addWidget(self.sigma_spin)
        sigma_row.addWidget(self._make_help_button("sigma"))
        layout.addLayout(sigma_row)

        # Optional chronological rolling-median drift compensation
        drift_row = QHBoxLayout()
        drift_row.setSpacing(5)
        self.drift_comp_chk = QCheckBox("Compensate for sky brightness drift (rolling median)")
        self.drift_comp_chk.setChecked(False)
        self.drift_comp_chk.toggled.connect(lambda _c: self._emit_thresholds())
        drift_row.addWidget(self.drift_comp_chk, 1)
        drift_row.addWidget(self._make_help_button("drift"))
        layout.addLayout(drift_row)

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
            "In Auto mode: inspect cutoffs for a specific Filter + Exposure group.\n"
            "In Manual mode: apply slider overrides to All Groups or only the selected group."
        )
        grp_row.addWidget(self.group_scope_combo, 1)
        grp_layout.addWidget(self.group_summary_lbl)
        grp_layout.addLayout(grp_row)
        self.group_scope_container.setVisible(False)
        layout.addWidget(self.group_scope_container)

        self.effective_hint_lbl = QLabel("Auto cutoffs will compute once frames are analyzed.")
        self.effective_hint_lbl.setProperty("role", "muted")
        self.effective_hint_lbl.setWordWrap(True)
        layout.addWidget(self.effective_hint_lbl)

        # Min Star Count
        self.star_slider, self.star_spin = self._add_int_slider_row(
            layout, "Min Star Count", 0, 2000, 25, help_key="stars"
        )
        # Max Median / Background ADU
        self.median_slider, self.median_spin = self._add_int_slider_row(
            layout, "Max Median / BG (ADU)", 0, 65535, 5000, help_key="median"
        )
        # Max FWHM / HFR (px)
        self.fwhm_slider, self.fwhm_spin = self._add_float_slider_row(
            layout, "Max FWHM / HFR (px)", 0.5, 15.0, 4.5, scale=10, decimals=1, help_key="fwhm"
        )
        # Max Eccentricity
        self.ecc_slider, self.ecc_spin = self._add_float_slider_row(
            layout, "Max Eccentricity", 0.10, 1.00, 0.65, scale=100, decimals=2, help_key="ecc"
        )
        # Max Faint-Cloud metric
        self.cloud_slider, self.cloud_spin = self._add_float_slider_row(
            layout, "Max Faint-Cloud Score", 0.0, 10.0, 1.2, scale=10, decimals=1, help_key="cloud"
        )

        obs_row = QHBoxLayout()
        obs_lbl = QLabel("Obstruction / Gradient (Auto edge check: >2.5σ)")
        obs_lbl.setProperty("role", "muted")
        obs_row.addWidget(obs_lbl, 1)
        obs_row.addWidget(self._make_help_button("obstruction"))
        layout.addLayout(obs_row)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._reset_thresholds)
        apply_btn = QPushButton("Apply Thresholds")
        apply_btn.clicked.connect(self._emit_thresholds)
        btn_row.addWidget(reset_btn)
        btn_row.addWidget(apply_btn)
        layout.addLayout(btn_row)

        self._on_auto_mode_toggled(True)
        return group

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
        """Populate the multi-night grouping list with observed local nights."""
        self.nights_list.clear()
        if not grouped_nights:
            self.nights_list.addItem("No observing nights loaded yet")
            self.nights_list.setEnabled(False)
            return
        self.nights_list.setEnabled(True)
        for obs_night, night_frames in grouped_nights.items():
            lights = sum(1 for f in night_frames if f.frame_type in ("LIGHT", "UNKNOWN"))
            flats = sum(1 for f in night_frames if f.frame_type == "FLAT")
            other = len(night_frames) - lights - flats
            suffix = f", {other} cal" if other else ""
            self.nights_list.addItem(f"{obs_night}  —  {lights} lights, {flats} flats{suffix}")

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

    def set_origin_folder(self, folder: str) -> None:
        cleaned = folder.strip()
        self._selected_input_paths = [cleaned] if cleaned else []
        self.lights_edit.setText(cleaned)
        self.lights_edit.setToolTip(cleaned)
        self.origin_changed.emit(cleaned)

    def set_selected_files(self, files: list[str]) -> None:
        cleaned = [f.strip() for f in files if f and f.strip()]
        self._selected_input_paths = cleaned
        if not cleaned:
            self.lights_edit.clear()
            self.lights_edit.setToolTip("")
            self.origin_changed.emit("")
            return
        if len(cleaned) == 1:
            self.lights_edit.setText(cleaned[0])
            self.lights_edit.setToolTip(cleaned[0])
            self.origin_changed.emit(str(Path(cleaned[0]).parent))
        else:
            parent_dir = str(Path(cleaned[0]).parent)
            self.lights_edit.setText(f"{len(cleaned)} selected files ({parent_dir})")
            self.lights_edit.setToolTip("\n".join(cleaned[:25]))
            self.origin_changed.emit(parent_dir)

    def clear_lights_origin(self) -> None:
        self._selected_input_paths = []
        self.lights_edit.clear()
        self.lights_edit.setToolTip("")
        self.origin_changed.emit("")

    def set_calibration_folder(self, frame_type: str, folder: str) -> None:
        key = frame_type.strip().upper()
        edit = self._calibration_edits.get(key)
        if edit is None:
            return
        cleaned = folder.strip()
        self._calibration_selected_paths[key] = [cleaned] if cleaned else []
        if edit.text().strip() != cleaned:
            edit.setText(cleaned)
        edit.setToolTip(cleaned)

    def set_calibration_files(self, frame_type: str, files: list[str]) -> None:
        key = frame_type.strip().upper()
        edit = self._calibration_edits.get(key)
        if edit is None:
            return
        cleaned = [f.strip() for f in files if f and f.strip()]
        self._calibration_selected_paths[key] = cleaned
        if not cleaned:
            edit.clear()
            edit.setToolTip("")
            return
        if len(cleaned) == 1:
            edit.setText(cleaned[0])
            edit.setToolTip(cleaned[0])
        else:
            parent_dir = str(Path(cleaned[0]).parent)
            edit.setText(f"{len(cleaned)} file(s) selected ({parent_dir})")
            edit.setToolTip("\n".join(cleaned[:25]))

    def _on_calibration_text_edited(self, frame_type: str, edit: QLineEdit) -> None:
        key = frame_type.strip().upper()
        text = edit.text().strip()
        if not text:
            self._calibration_selected_paths[key] = []
            edit.setToolTip("")
        elif not text.endswith(")"):
            self._calibration_selected_paths[key] = [text]
            edit.setToolTip(text)

    def clear_calibration_origin(self, frame_type: str) -> None:
        key = frame_type.strip().upper()
        self._calibration_selected_paths[key] = []
        edit = self._calibration_edits.get(key)
        if edit is not None:
            edit.clear()
            edit.setToolTip("")

    def _calibration_start_dir(self, key: str) -> str:
        selected = self._calibration_selected_paths.get(key) or []
        if selected:
            first = Path(selected[0])
            return str(first if first.is_dir() else first.parent)
        edit = self._calibration_edits.get(key)
        if edit is not None and edit.text().strip() and not edit.text().strip().endswith(")"):
            return edit.text().strip()
        return self.origin_folder_path() or "."

    def browse_calibration_folder(self, frame_type: str, label: str = "Calibration") -> None:
        key = frame_type.strip().upper()
        start_dir = self._calibration_start_dir(key)
        folder = QFileDialog.getExistingDirectory(self, f"Select {label} FITS Folder", start_dir)
        if folder:
            self.set_calibration_folder(key, folder)

    def browse_calibration_files(self, frame_type: str, label: str = "Calibration") -> None:
        key = frame_type.strip().upper()
        start_dir = self._calibration_start_dir(key)
        files, _selected_filter = QFileDialog.getOpenFileNames(
            self,
            f"Select {label} FITS Files",
            start_dir,
            FITS_FILE_DIALOG_FILTER,
        )
        if files:
            self.set_calibration_files(key, files)

    def calibration_intake_paths(self) -> dict[str, list[str]]:
        """Return non-empty calibration origin paths (folders or explicit files) keyed by FLAT/DARK/BIAS."""
        result: dict[str, list[str]] = {}
        for ftype in ("FLAT", "DARK", "BIAS"):
            selected = self._calibration_selected_paths.get(ftype) or []
            if selected:
                existing = [p for p in selected if Path(p).exists()]
                if existing:
                    result[ftype] = existing
                continue
            edit = self._calibration_edits.get(ftype)
            if edit is None:
                continue
            text = edit.text().strip()
            if text and not text.endswith(")") and Path(text).exists():
                result[ftype] = [text]
        return result

    def clear_all_origins(self) -> None:
        """Clear Lights, Flats, Darks, and Bias intake fields."""
        self.clear_lights_origin()
        for ftype in ("FLAT", "DARK", "BIAS"):
            self.clear_calibration_origin(ftype)

    def append_to_session_enabled(self) -> bool:
        return self.append_session_chk.isChecked()

    def auto_match_calibration_enabled(self) -> bool:
        return self.auto_match_calibration_chk.isChecked()

    def auto_match_flats_enabled(self) -> bool:
        return self.auto_match_calibration_enabled()

    def reset_session_ui(self) -> None:
        """Reset all intake rows, append toggle, session name, nights list, and cutoff hint back to defaults."""
        self.clear_all_origins()
        self.append_session_chk.setChecked(False)
        self.auto_match_calibration_chk.setChecked(False)
        self._last_effective = None
        self.set_filter_exposure_groups([])
        self.set_auto_session_name("New Session")
        self.set_nights_summary({})
        self.effective_hint_lbl.setText("Auto cutoffs will compute once frames are analyzed.")

    def selected_intake_paths(self) -> list[str]:
        """Return either the multi-selected Light files or the Lights Origin folder path."""
        if self._selected_input_paths:
            return list(self._selected_input_paths)
        text = self.lights_edit.text().strip()
        return [text] if text and Path(text).exists() else []

    def has_any_intake_paths(self) -> bool:
        """Return True if Lights or any Calibration origin row has a valid path selected."""
        return bool(self.selected_intake_paths() or self.calibration_intake_paths())

    def origin_folder_path(self) -> str:
        """Return the base folder for the current Lights (or fallback calibration) Origin selection."""
        if self._selected_input_paths:
            first = Path(self._selected_input_paths[0])
            return str(first if first.is_dir() else first.parent)
        lights_text = self.lights_edit.text().strip()
        if lights_text:
            return lights_text
        for ftype in ("FLAT", "DARK", "BIAS"):
            selected = self._calibration_selected_paths.get(ftype) or []
            if selected:
                first = Path(selected[0])
                return str(first if first.is_dir() else first.parent)
            edit = self._calibration_edits.get(ftype)
            if edit is not None and edit.text().strip() and not edit.text().strip().endswith(")"):
                return edit.text().strip()
        return ""

    def _on_origin_text_edited(self) -> None:
        text = self.lights_edit.text().strip()
        if not text:
            self._selected_input_paths = []
            self.lights_edit.setToolTip("")
            self.origin_changed.emit("")
        elif not text.endswith(")"):
            self._selected_input_paths = [text]
            self.lights_edit.setToolTip(text)
            self.origin_changed.emit(text)

    def browse_origin_folder(self) -> None:
        start_dir = self.origin_folder_path() or "."
        folder = QFileDialog.getExistingDirectory(self, "Select Origin FITS Folder", start_dir)
        if folder:
            self.set_origin_folder(folder)

    def browse_origin_files(self) -> None:
        start_dir = self.origin_folder_path() or "."
        files, _selected_filter = QFileDialog.getOpenFileNames(
            self,
            "Select FITS Image Files",
            start_dir,
            FITS_FILE_DIALOG_FILTER,
        )
        if files:
            self.set_selected_files(files)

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
                # Seed untouched sliders with active Auto cutoffs so setting 1 metric doesn't unexpectedly clip others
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

    def refresh_profiles(self, select_name: str | None = None) -> None:
        """Reload saved Equipment Profiles from ./data/profiles/ into the compact dropdown."""
        target_name = select_name or self.profile_combo.currentText().strip()
        self._loading_profile = True
        try:
            self._profile_store.ensure_default_profile()
            profiles = self._profile_store.list_profiles()
            self.profile_combo.clear()
            for profile in profiles:
                self.profile_combo.addItem(profile.name)
            if target_name:
                idx = self.profile_combo.findText(target_name)
                if idx >= 0:
                    self.profile_combo.setCurrentIndex(idx)
        finally:
            self._loading_profile = False

        if self.profile_combo.count() > 0:
            self._on_profile_selected(self.profile_combo.currentText())

    def _on_profile_selected(self, name: str) -> None:
        if self._loading_profile or not name:
            return
        profile = self._profile_store.load_profile(name)
        if profile is None:
            return
        parts = [p for p in (profile.telescope, profile.camera, profile.filters) if p]
        if parts:
            self.profile_summary_lbl.setText(" · ".join(parts))
        else:
            self.profile_summary_lbl.setText("No gear details set yet — click Edit to customize.")
        self.profile_changed.emit(profile)

    def current_profile(self) -> EquipmentProfile:
        name = self.profile_combo.currentText().strip() or "Default Rig"
        loaded = self._profile_store.load_profile(name)
        return loaded if loaded is not None else EquipmentProfile(name=name)
