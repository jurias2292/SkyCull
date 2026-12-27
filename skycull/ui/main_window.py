"""Main application window implementing SkyCull's ImPPG-style three-column dark workspace."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from skycull import APP_NAME, APP_VERSION
from skycull.core.analyzer import (
    compute_auto_thresholds,
    compute_relative_cloud_scores,
    evaluate_thresholds,
    format_filter_exposure_group,
)
from skycull.core.exporter import ExecutionResult
from skycull.core.fits_parser import (
    auto_stretch_image,
    compute_pixel_scale_arcsec,
    compute_stf_parameters,
    group_frames_by_night,
    load_fits_frame,
    prepare_preview_luminance,
    stretch_normalized_image,
)
from skycull.core.flat_matcher import (
    match_calibration_to_lights,
    reset_calibration_matches,
)
from skycull.core.models import (
    EffectiveThresholds,
    EquipmentProfile,
    FrameRecord,
    SessionRecord,
    ThresholdConfig,
)
from skycull.core.worker import (
    FitsAnalysisWorker,
    load_session_thumbnails_from_cache,
    save_thumbnail_to_cache,
)
from skycull.db.database import Database
from skycull.ui.dialogs.about_dialog import (
    AboutDialog,
    show_update_available_dialog,
)
from skycull.ui.dialogs.equipment_profile_dialog import EquipmentProfileDialog
from skycull.ui.dialogs.session_browser_dialog import SessionBrowserDialog
from skycull.ui.dialogs.session_goals_dialog import SessionGoalsDialog
from skycull.ui.panels.bottom_filmstrip import BottomFilmstripPanel, ThumbSource
from skycull.ui.panels.center_inspector import CenterInspectorPanel
from skycull.ui.panels.left_intake import LeftIntakePanel
from skycull.ui.panels.right_export import RightExportPanel
from skycull.ui.theme import PALETTE
from skycull.utils.paths import AppPaths, get_asset_path
from skycull.utils.presets import ThresholdPresetStore
from skycull.utils.profiles import ProfileStore
from skycull.utils.updater import UpdateCheckResult, UpdateCheckWorker

logger = logging.getLogger("skycull.ui.main_window")


def compute_adaptive_layout(
    avail_w: int,
    avail_h: int,
) -> tuple[int, int, list[int], list[int]]:
    """Compute screen-adaptive initial window size and splitter widths/heights.

    Ensures all controls in the Left and Right panes fit cleanly on first open across
    common resolutions & Windows DPI scales (1366x768, 1080p, 1080p@125%, 1440p, 4K)
    while leaving the user completely free to resize the window and splitters afterward.
    """
    safe_w = max(960, int(avail_w))
    safe_h = max(680, int(avail_h))

    win_w = min(safe_w, max(1240, min(2160, int(safe_w * 0.94))))
    win_h = min(safe_h, max(760, min(1320, int(safe_h * 0.92))))
    if safe_w > 1000:
        win_w = min(win_w, safe_w - 20)
    if safe_h > 720:
        win_h = min(win_h, safe_h - 20)

    if win_w >= 1650:
        left_w = max(410, min(470, int(win_w * 0.255)))
        right_w = max(420, min(490, int(win_w * 0.265)))
    elif win_w >= 1360:
        left_w = max(385, min(430, int(win_w * 0.285)))
        right_w = max(395, min(440, int(win_w * 0.29)))
    else:
        left_w = max(320, int(win_w * 0.29))
        right_w = max(330, int(win_w * 0.30))

    center_w = max(360, win_w - left_w - right_w)
    filmstrip_h = max(174, min(205, int(win_h * 0.21)))
    top_h = max(420, win_h - filmstrip_h)
    return win_w, win_h, [left_w, center_w, right_w], [top_h, filmstrip_h]


class MainWindow(QMainWindow):
    """Top-level SkyCull window with three-column workspace and bottom FITS filmstrip."""

    def __init__(
        self,
        paths: AppPaths,
        db: Database,
        profile_store: ProfileStore,
        preset_store: ThresholdPresetStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.paths = paths
        self.db = db
        self.profile_store = profile_store
        self.preset_store = preset_store or ThresholdPresetStore(paths.presets_dir)
        self._active_session: SessionRecord | None = None
        self._frames: list[FrameRecord] = []
        self._frames_by_id: dict[int, FrameRecord] = {}
        self._thumbnails_by_id: dict[int, ThumbSource] = {}
        self._norm_preview_cache: dict[str, np.ndarray] = {}
        self._selected_frame_id: int | None = None
        self._selecting_frame: bool = False
        self._worker: FitsAnalysisWorker | None = None
        self._update_worker: UpdateCheckWorker | None = None
        self._update_silent_mode: bool = False
        self._loading_profile: bool = False
        self.suppress_completion_dialogs: bool = False

        self.setWindowTitle(APP_NAME)
        for icon_name in ("skycull_icon.ico", "skycull_icon.png"):
            icon_path = get_asset_path(icon_name)
            if icon_path.is_file():
                icon = QIcon(str(icon_path))
                if not icon.isNull():
                    self.setWindowIcon(icon)
                    break
        self.setMinimumSize(960, 640)

        self._build_menu_bar()
        self._build_workspace()
        self._build_status_bar()
        self._connect_signals()
        self._apply_adaptive_initial_layout()

        # Populate top-bar & Export rig selectors (defaulting cleanly to Default Rig)
        self.refresh_profiles()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")
        open_origin_act = QAction("Select Origin Folder...", self)
        open_origin_act.triggered.connect(lambda: self.left_panel.browse_origin_folder())
        open_files_act = QAction("Select Origin Files...", self)
        open_files_act.triggered.connect(lambda: self.left_panel.browse_origin_files())
        open_dest_act = QAction("Select Destination Folder...", self)
        open_dest_act.triggered.connect(lambda: self.right_panel.browse_destination())
        export_csv_act = QAction("Export Metrics CSV...", self)
        export_csv_act.triggered.connect(lambda: self.right_panel.export_csv_dialog())
        exit_act = QAction("Exit", self)
        exit_act.triggered.connect(self.close)
        file_menu.addAction(open_origin_act)
        file_menu.addAction(open_files_act)
        file_menu.addAction(open_dest_act)
        file_menu.addAction(export_csv_act)
        file_menu.addSeparator()
        file_menu.addAction(exit_act)

        profiles_menu = menu_bar.addMenu("&Equipment Profiles")
        add_prof_act = QAction("Add New Profile...", self)
        add_prof_act.triggered.connect(lambda: self.show_equipment_profiles_dialog(add_new=True))
        edit_prof_act = QAction("Edit Active Profile...", self)
        edit_prof_act.triggered.connect(lambda: self.show_equipment_profiles_dialog(add_new=False))
        manage_prof_act = QAction("Manage Saved Profiles...", self)
        manage_prof_act.triggered.connect(lambda: self.show_equipment_profiles_dialog(add_new=False))
        profiles_menu.addAction(add_prof_act)
        profiles_menu.addAction(edit_prof_act)
        profiles_menu.addSeparator()
        profiles_menu.addAction(manage_prof_act)

        session_menu = menu_bar.addMenu("&Session")
        scan_act = QAction("Scan Frames", self)
        scan_act.triggered.connect(self._on_scan_requested)
        browse_sessions_act = QAction("Browse / Reload Saved Sessions...", self)
        browse_sessions_act.triggered.connect(self.show_session_browser)
        goals_act = QAction("Target Progress...", self)
        goals_act.triggered.connect(self.show_session_goals)
        session_menu.addAction(scan_act)
        session_menu.addAction(browse_sessions_act)
        session_menu.addSeparator()
        session_menu.addAction(goals_act)

        help_menu = menu_bar.addMenu("&Help")
        check_upd_act = QAction("Check for Updates...", self)
        check_upd_act.triggered.connect(lambda: self.check_for_updates_async(silent_if_current=False))
        about_act = QAction("About SkyCull & Disclaimer...", self)
        about_act.triggered.connect(self.show_about_dialog)
        help_menu.addAction(check_upd_act)
        help_menu.addSeparator()
        help_menu.addAction(about_act)

    def _build_top_bar(self) -> QFrame:
        """Compact top navigation bar: 4-step guide on left, Rig/Sessions/Target Progress/Settings on right."""
        bar = QFrame()
        bar.setStyleSheet(
            f"QFrame {{ background-color: {PALETTE['bg_panel']}; "
            f"border-bottom: 1px solid {PALETTE['border']}; }}"
        )
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(8)

        self.workflow_guide_lbl = QLabel(
            f"<span style='color:{PALETTE['accent']}; font-weight:700;'>1. Load Frames</span>"
            f" <span style='color:{PALETTE['text_muted']};'>›</span> "
            f"<span style='color:{PALETTE['accent']}; font-weight:700;'>2. Auto-Filter</span>"
            f" <span style='color:{PALETTE['text_muted']};'>›</span> "
            f"<span style='color:{PALETTE['accent']}; font-weight:700;'>3. Review</span>"
            f" <span style='color:{PALETTE['text_muted']};'>›</span> "
            f"<span style='color:{PALETTE['accent']}; font-weight:700;'>4. Export</span>"
        )
        self.workflow_guide_lbl.setStyleSheet("border: none; background: transparent; font-size: 9pt;")
        layout.addWidget(self.workflow_guide_lbl)
        layout.addStretch(1)

        # Secondary tools moved cleanly out of the active 4-step pipeline
        rig_lbl = QLabel("Rig:")
        rig_lbl.setProperty("role", "muted")
        rig_lbl.setStyleSheet("border: none; background: transparent;")
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(145)
        self.profile_combo.setMaximumWidth(210)
        self.profile_combo.setToolTip(
            "Active Equipment Profile (defaults to 'Default Rig'; also selectable in 4. Export)."
        )
        self.profile_combo.currentTextChanged.connect(self._on_top_profile_selected)

        self.edit_rig_btn = QPushButton("Edit Rig")
        self.edit_rig_btn.setProperty("variant", "compact")
        self.edit_rig_btn.setToolTip("Add or edit saved Equipment Profiles.")
        self.edit_rig_btn.clicked.connect(lambda: self.show_equipment_profiles_dialog(add_new=False))

        self.sessions_nav_btn = QPushButton("Sessions")
        self.sessions_nav_btn.setProperty("variant", "compact")
        self.sessions_nav_btn.setToolTip("Browse or reload saved multi-night sessions from ./data/skycull.db.")
        self.sessions_nav_btn.clicked.connect(self.show_session_browser)

        self.target_progress_nav_btn = QPushButton("Target Progress")
        self.target_progress_nav_btn.setProperty("variant", "compact")
        self.target_progress_nav_btn.setToolTip("Open Target Progress horizontal bar chart per filter.")
        self.target_progress_nav_btn.clicked.connect(self.show_session_goals)

        self.settings_btn = QPushButton("⚙ Settings")
        self.settings_btn.setProperty("variant", "compact")
        settings_menu = QMenu(self)
        m_prof = settings_menu.addAction("Equipment Profiles...")
        m_prof.triggered.connect(lambda: self.show_equipment_profiles_dialog(add_new=False))
        m_upd = settings_menu.addAction("Check for Updates...")
        m_upd.triggered.connect(lambda: self.check_for_updates_async(silent_if_current=False))
        settings_menu.addSeparator()
        m_about = settings_menu.addAction("About & Disclaimer...")
        m_about.triggered.connect(self.show_about_dialog)
        self.settings_btn.setMenu(settings_menu)

        layout.addWidget(rig_lbl)
        layout.addWidget(self.profile_combo)
        layout.addWidget(self.edit_rig_btn)
        layout.addSpacing(6)
        layout.addWidget(self.sessions_nav_btn)
        layout.addWidget(self.target_progress_nav_btn)
        layout.addWidget(self.settings_btn)
        return bar

    def _build_workspace(self) -> None:
        central = QWidget()
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.top_bar = self._build_top_bar()
        root_layout.addWidget(self.top_bar)

        self.left_panel = LeftIntakePanel(preset_store=self.preset_store)
        self.center_panel = CenterInspectorPanel()
        self.right_panel = RightExportPanel(manifest_dir=self.paths.logs_dir)
        self.filmstrip_panel = BottomFilmstripPanel()

        self.left_panel.setMinimumWidth(250)
        self.center_panel.setMinimumWidth(320)
        self.right_panel.setMinimumWidth(260)

        self.columns_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.columns_splitter.addWidget(self.left_panel)
        self.columns_splitter.addWidget(self.center_panel)
        self.columns_splitter.addWidget(self.right_panel)
        self.columns_splitter.setChildrenCollapsible(False)
        self.columns_splitter.setStretchFactor(0, 0)
        self.columns_splitter.setStretchFactor(1, 1)
        self.columns_splitter.setStretchFactor(2, 0)

        self.main_splitter = QSplitter(Qt.Orientation.Vertical)
        self.main_splitter.addWidget(self.columns_splitter)
        self.main_splitter.addWidget(self.filmstrip_panel)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)

        root_layout.addWidget(self.main_splitter)
        self.setCentralWidget(central)

    def _apply_adaptive_initial_layout(self) -> None:
        """Size window & panes adaptively to the current screen's available resolution."""
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            avail_w, avail_h = avail.width(), avail.height()
            origin_x, origin_y = avail.x(), avail.y()
        else:
            avail_w, avail_h = 1920, 1040
            origin_x, origin_y = 0, 0

        win_w, win_h, col_sizes, row_sizes = compute_adaptive_layout(avail_w, avail_h)
        self.resize(win_w, win_h)
        self.move(
            origin_x + max(0, (avail_w - win_w) // 2),
            origin_y + max(0, (avail_h - win_h) // 2),
        )
        self.columns_splitter.setSizes(col_sizes)
        self.main_splitter.setSizes(row_sizes)

    def _build_status_bar(self) -> None:
        bar = QStatusBar()
        self.setStatusBar(bar)

        self.mode_badge_lbl = QLabel("Mode: Copy (Safe)")
        self.mode_badge_lbl.setStyleSheet(
            "color: #bbf7d0; background-color: #132a1d; border: 1px solid #22c55e; "
            "border-radius: 4px; padding: 1px 8px; font-weight: 600;"
        )
        self.db_status_lbl = QLabel(
            f"DB: ./data/{self.paths.db_path.name} (v{self.db.get_schema_version()})  |  Offline"
        )
        self.db_status_lbl.setProperty("role", "mono")

        bar.addPermanentWidget(self.mode_badge_lbl)
        bar.addPermanentWidget(self.db_status_lbl)
        bar.showMessage(f"{APP_NAME} v{APP_VERSION} ready — non-destructive defaults active.")

    def _connect_signals(self) -> None:
        self.left_panel.origin_changed.connect(self._on_origin_changed)
        self.left_panel.thresholds_changed.connect(self._on_thresholds_changed)
        self.left_panel.scan_requested.connect(self._on_scan_requested)
        self.left_panel.reset_session_requested.connect(self.reset_session)
        self.left_panel.cancel_requested.connect(self._on_cancel_requested)
        self.left_panel.auto_match_calibration_toggled.connect(
            self._on_auto_match_calibration_toggled
        )
        self.left_panel.browse_sessions_requested.connect(self.show_session_browser)
        self.left_panel.session_goals_requested.connect(self.show_session_goals)

        self.filmstrip_panel.frame_selected.connect(
            lambda fid: self.select_frame(fid, scroll_carousel=False)
        )
        self.center_panel.frame_selected.connect(
            lambda fid: self.select_frame(fid, scroll_carousel=True)
        )
        self.center_panel.frame_status_requested.connect(self._on_frame_status_requested)
        self.center_panel.cutoff_from_frame_requested.connect(self._on_cutoff_from_frame_requested)
        self.center_panel.stretch_toggled.connect(self._on_stretch_toggled)
        self.center_panel.manual_stretch_changed.connect(self._on_manual_stretch_changed)

        self.right_panel.destination_changed.connect(self._on_destination_changed)
        self.right_panel.operation_mode_changed.connect(self._on_operation_mode_changed)
        self.right_panel.transfers_completed.connect(self._on_transfers_completed)
        self.right_panel.status_message.connect(self.statusBar().showMessage)
        self.right_panel.profile_selected.connect(self.select_equipment_profile)
        self.right_panel.edit_profile_requested.connect(
            lambda: self.show_equipment_profiles_dialog(add_new=False)
        )

    def refresh_profiles(self, select_name: str | None = None) -> None:
        """Reload saved Equipment Profiles into both the top bar and 4. Export dropdown."""
        target_name = select_name or self.profile_combo.currentText().strip() or "Default Rig"
        self._loading_profile = True
        try:
            self.profile_store.ensure_default_profile()
            profiles = self.profile_store.list_profiles()
            names = [p.name for p in profiles]
            self.profile_combo.clear()
            for name in names:
                self.profile_combo.addItem(name)
            idx = self.profile_combo.findText(target_name)
            if idx < 0:
                idx = self.profile_combo.findText("Default Rig")
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
            active_name = self.profile_combo.currentText().strip() or "Default Rig"
            self.right_panel.set_profile_choices(names, active_name)
        finally:
            self._loading_profile = False

        if self.profile_combo.count() > 0:
            self._on_top_profile_selected(self.profile_combo.currentText())

    def select_equipment_profile(self, name: str) -> None:
        """Select a saved Equipment Profile by name across top bar and 4. Export."""
        idx = self.profile_combo.findText(name)
        if idx >= 0 and self.profile_combo.currentIndex() != idx:
            self.profile_combo.setCurrentIndex(idx)
        elif idx >= 0:
            self._on_top_profile_selected(name)

    def current_profile(self) -> EquipmentProfile:
        name = self.profile_combo.currentText().strip() or "Default Rig"
        loaded = self.profile_store.load_profile(name)
        return loaded if loaded is not None else EquipmentProfile(name=name)

    def _on_top_profile_selected(self, name: str) -> None:
        if self._loading_profile or not name:
            return
        profile = self.profile_store.load_profile(name)
        if profile is None:
            return
        self._on_profile_changed(profile)

    def _on_origin_changed(self, path: str) -> None:
        self.right_panel.set_origin_dir(path)
        self.statusBar().showMessage(f"Origin set: {path or '(none)'}")

    def _on_destination_changed(self, path: str) -> None:
        self.statusBar().showMessage(f"Destination folder set: {path or '(none)'}")

    def _sync_filter_exposure_groups(self, frames: Sequence[FrameRecord]) -> list[str]:
        """Extract unique Filter + Exposure group labels and update Left/Center group indicators."""
        labels: list[str] = []
        seen: set[str] = set()
        for f in frames:
            if f.frame_type not in ("LIGHT", "UNKNOWN"):
                continue
            label = format_filter_exposure_group(f)
            if label not in seen:
                seen.add(label)
                labels.append(label)
        self.left_panel.set_filter_exposure_groups(labels)
        self.center_panel.set_filter_exposure_groups(labels)
        return labels

    def _clear_in_memory_session_state(self) -> None:
        """Clear active in-memory frames, preview, metrics, scatter plot, and filmstrip without touching DB."""
        self._active_session = None
        self._frames = []
        self._frames_by_id = {}
        self._thumbnails_by_id = {}
        self._norm_preview_cache.clear()
        self._selected_frame_id = None
        self.center_panel.set_frames([])
        self.center_panel.display_frame(None)
        self.center_panel.set_filter_exposure_groups([])
        self.filmstrip_panel.set_frames([])
        self.right_panel.set_session(None)
        self.right_panel.set_frames([])
        self.left_panel.set_nights_summary({})
        self.left_panel.set_filter_exposure_groups([])

    def reset_session(self) -> None:
        """Reset all origin selectors and loaded session views while preserving SQLite, profiles, and presets."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(3000)
            self.left_panel.set_busy(False)
        self._clear_in_memory_session_state()
        self.left_panel.reset_session_ui()
        self.right_panel.set_origin_dir("")
        self.right_panel.reset_export_state()
        self.statusBar().showMessage(
            "Session cleared — saved sessions, equipment profiles, and presets remain intact."
        )

    def start_analysis(
        self,
        input_paths: Sequence[str | Path],
        calibration_paths: Mapping[str, Sequence[str | Path]] | None = None,
        append_to_session: bool = False,
        light_sources: Sequence[str | Path] | None = None,
        cal_sources: Mapping[str, Sequence[str | Path]] | None = None,
    ) -> None:
        """Launch background FITS/XISF parsing & SEP analysis on Lights plus optional Calibration folders.

        When ``append_to_session=True`` and a session is currently loaded, newly discovered
        frames are appended to the active session (skipping duplicate file paths) instead
        of clearing the workspace and creating a new session.
        """
        if self._worker is not None and self._worker.isRunning():
            self.statusBar().showMessage("Analysis is already running — cancel it first to start a new batch.")
            return

        cleaned_lights = [Path(p) for p in input_paths if str(p).strip()]
        cleaned_cal: dict[str, list[Path]] = {}
        if calibration_paths:
            for ftype in ("FLAT", "DARK", "BIAS"):
                paths = [Path(p) for p in (calibration_paths.get(ftype) or ()) if str(p).strip()]
                if paths:
                    cleaned_cal[ftype] = paths

        if not cleaned_lights and not cleaned_cal:
            self.statusBar().showMessage(
                "Select a Lights folder/files or calibration folder(s) first."
            )
            return

        use_append = bool(
            append_to_session
            and self._active_session is not None
            and self._active_session.id is not None
        )
        existing_session = self._active_session if use_append else None
        existing_frames = list(self._frames) if use_append else []

        if not use_append:
            # Clear previous target's in-memory frames before loading the new batch
            self._clear_in_memory_session_state()

        origin_dir = self.left_panel.origin_folder_path()
        if not origin_dir:
            first_source = (
                cleaned_lights[0]
                if cleaned_lights
                else next(iter(cleaned_cal.values()))[0]
            )
            origin_dir = str(first_source if first_source.is_dir() else first_source.parent)
            if cleaned_lights:
                self.left_panel.set_origin_folder(origin_dir)
        self.right_panel.set_origin_dir(origin_dir)

        self.left_panel.set_busy(True)
        self.statusBar().showMessage(
            f"Appending frames to '{existing_session.name}'..."
            if use_append and existing_session is not None
            else "Starting background FITS & SEP analysis..."
        )

        resolved_light_sources = (
            [str(p) for p in light_sources if str(p).strip()]
            if light_sources is not None
            else [str(p) for p in cleaned_lights]
        )
        resolved_cal_sources: dict[str, list[str]] = {}
        if cal_sources is not None:
            for ftype in ("FLAT", "DARK", "BIAS"):
                vals = [str(p) for p in (cal_sources.get(ftype) or ()) if str(p).strip()]
                if vals:
                    resolved_cal_sources[ftype] = vals
        else:
            for ftype, paths in cleaned_cal.items():
                resolved_cal_sources[ftype] = [str(p) for p in paths]

        worker = FitsAnalysisWorker(
            input_paths=cleaned_lights,
            calibration_paths=cleaned_cal,
            source_paths=resolved_light_sources,
            calibration_sources=resolved_cal_sources,
            db_path=self.paths.db_path,
            session_name=self.left_panel.session_name_edit.text(),
            origin_dir=origin_dir,
            destination_dir=self.right_panel.destination_dir(),
            equipment_profile=self.current_profile().name,
            threshold_config=self.left_panel.current_thresholds(),
            auto_name_session=self.left_panel.should_auto_name_session(),
            cache_dir=self.paths.cache_dir,
            existing_session=existing_session,
            existing_frames=existing_frames,
            auto_match_calibration=self.left_panel.auto_match_calibration_enabled(),
            parent=self,
        )
        worker.progress.connect(self._on_worker_progress)
        worker.finished_batch.connect(self._on_worker_finished)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(self._on_worker_cleanup)
        self._worker = worker
        worker.start()

    def _on_worker_progress(self, current: int, total: int, message: str) -> None:
        self.left_panel.update_progress(current, total, message)
        self.statusBar().showMessage(message)

    def _on_worker_finished(
        self,
        session: SessionRecord,
        frames: list[FrameRecord],
        thumbs_by_id: dict[int, np.ndarray],
        effective: EffectiveThresholds,
    ) -> None:
        was_append = bool(self._worker.was_append) if self._worker is not None else False
        added_count = int(self._worker.added_count) if self._worker is not None else len(frames)
        skipped_dups = int(self._worker.skipped_duplicates) if self._worker is not None else 0

        self._active_session = session
        self.left_panel.set_busy(False)
        self.left_panel.set_auto_session_name(session.name)
        if was_append and (session.source_paths or session.calibration_sources):
            self.left_panel.restore_staged_sources(
                session.source_paths,
                session.calibration_sources,
            )
        self.left_panel.set_nights_summary(group_frames_by_night(frames))
        self._sync_filter_exposure_groups(frames)
        self.left_panel.set_effective_thresholds_hint(effective)
        self.right_panel.set_session(session)

        merged_thumbs: dict[int, ThumbSource] = (
            dict(self._thumbnails_by_id) if was_append else {}
        )
        merged_thumbs.update(thumbs_by_id)
        self.load_frames(frames, thumbnails=merged_thumbs)

        lights = [f for f in frames if f.frame_type in ("LIGHT", "UNKNOWN")]
        total_flats = sum(1 for f in frames if f.frame_type == "FLAT")
        matched_flats = sum(1 for f in frames if f.frame_type == "FLAT" and f.status != "REJECTED")
        total_darks = sum(1 for f in frames if f.frame_type == "DARK")
        matched_darks = sum(1 for f in frames if f.frame_type == "DARK" and f.status != "REJECTED")
        total_biases = sum(1 for f in frames if f.frame_type == "BIAS")
        matched_biases = sum(1 for f in frames if f.frame_type == "BIAS" and f.status != "REJECTED")
        accepted = sum(1 for f in lights if f.status == "ACCEPTED")
        rejected = sum(1 for f in lights if f.status == "REJECTED")

        flats_txt = (
            f"{matched_flats}/{total_flats} matched flats"
            if matched_flats != total_flats
            else f"{total_flats} flats"
        )
        darks_txt = (
            f"{matched_darks}/{total_darks} matched darks"
            if matched_darks != total_darks
            else f"{total_darks} darks"
        )
        biases_txt = (
            f"{matched_biases}/{total_biases} matched biases"
            if matched_biases != total_biases
            else f"{total_biases} biases"
        )

        if was_append:
            dup_note = f" ({skipped_dups} duplicate(s) skipped)" if skipped_dups else ""
            summary_msg = (
                f"Appended {added_count} new frame(s) to '{session.name}'{dup_note} — "
                f"total: {len(lights)} lights ({accepted} accepted, {rejected} rejected), "
                f"{flats_txt}, {darks_txt}, {biases_txt}."
            )
            dialog_title = "Frames Appended"
            dialog_body = (
                f"Added {added_count} new frame(s) to the current session{dup_note}.\n\n"
                f"Session: {session.name}\n"
                f"Total light frames: {len(lights)} ({accepted} accepted, {rejected} rejected)\n"
                f"Total calibration frames: {flats_txt}, {darks_txt}, {biases_txt}"
            )
        else:
            summary_msg = (
                f"Your files have been loaded and analyzed — '{session.name}': "
                f"{len(lights)} lights ({accepted} accepted, {rejected} rejected), "
                f"{flats_txt}, {darks_txt}, {biases_txt}."
            )
            dialog_title = "Analysis Complete"
            dialog_body = (
                f"Your files have been loaded and analyzed.\n\n"
                f"Session: {session.name}\n"
                f"Light frames: {len(lights)} ({accepted} accepted, {rejected} rejected)\n"
                f"Calibration frames: {flats_txt}, {darks_txt}, {biases_txt}"
            )

        self.statusBar().showMessage(summary_msg)
        if not self.suppress_completion_dialogs:
            QMessageBox.information(self, dialog_title, dialog_body)

    def _on_worker_cancelled(self) -> None:
        self.left_panel.set_busy(False)
        self.statusBar().showMessage("FITS analysis cancelled.")

    def _on_worker_failed(self, error_text: str) -> None:
        self.left_panel.set_busy(False)
        self.statusBar().showMessage(f"Analysis failed: {error_text}")

    def _on_worker_cleanup(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def _on_cancel_requested(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self.statusBar().showMessage("Cancelling FITS analysis...")

    def load_frames(
        self,
        frames: list[FrameRecord],
        thumbnails: Mapping[int, ThumbSource] | None = None,
    ) -> None:
        """Synchronize loaded frames across Center inspector, scatter plot, filmstrip, and summaries."""
        self._frames = list(frames)
        self._frames_by_id = {
            (frame.id if frame.id is not None else idx): frame
            for idx, frame in enumerate(self._frames)
        }
        if thumbnails is not None:
            self._thumbnails_by_id = dict(thumbnails)

        self._sync_filter_exposure_groups(self._frames)
        self.center_panel.set_frames(self._frames)
        self.filmstrip_panel.set_frames(self._frames, thumbnails=self._thumbnails_by_id)
        self.right_panel.set_frames(self._frames)
        if self._frames:
            first_id = self._frames[0].id if self._frames[0].id is not None else 0
            self.select_frame(first_id)
        else:
            self._selected_frame_id = None
            self.center_panel.display_frame(None)

    def select_frame(self, frame_id: int, *, scroll_carousel: bool = False) -> None:
        """Select a frame across filmstrip, center preview/readout, and scatter plot cleanly."""
        if self._selecting_frame:
            return
        self._selecting_frame = True
        try:
            self._selected_frame_id = frame_id
            frame = self._frames_by_id.get(frame_id)
            self.filmstrip_panel.select_frame(frame_id, ensure_visible=scroll_carousel)
            self.center_panel.display_frame(frame)
            self._render_frame_preview(frame)
        finally:
            self._selecting_frame = False

    def _load_normalized_preview(self, frame: FrameRecord) -> np.ndarray | None:
        norm = self._norm_preview_cache.get(frame.file_path)
        if norm is not None:
            return norm
        path = Path(frame.file_path)
        if not path.is_file():
            return None
        try:
            header, raw = load_fits_frame(path, load_data=True)
            if raw is None:
                return None
            bayer = frame.bayer_pattern or header.bayer_pattern
            norm = prepare_preview_luminance(raw, bayer_pattern=bayer, max_dim=1600)
            if len(self._norm_preview_cache) >= 16:
                self._norm_preview_cache.pop(next(iter(self._norm_preview_cache)))
            self._norm_preview_cache[frame.file_path] = norm

            # Lazily populate filmstrip thumbnail if not yet cached for this frame
            fid = frame.id if frame.id is not None else self._selected_frame_id
            if fid is not None and fid not in self._thumbnails_by_id:
                thumb = auto_stretch_image(raw, bayer_pattern=bayer, max_dim=160, stf=True)
                self._thumbnails_by_id[fid] = thumb
                self.filmstrip_panel.update_frame_thumbnail(fid, thumb)
                if (
                    self._active_session is not None
                    and self._active_session.id is not None
                    and frame.id is not None
                ):
                    save_thumbnail_to_cache(
                        self.paths.cache_dir,
                        self._active_session.id,
                        frame.id,
                        thumb,
                    )
            return norm
        except Exception as exc:
            logger.warning("Failed to load FITS preview '%s': %s", path, exc)
            return None

    def _render_frame_preview(self, frame: FrameRecord | None, fit: bool = True) -> None:
        if frame is None or not frame.file_path:
            self.center_panel.set_preview_image(None)
            return

        norm = self._load_normalized_preview(frame)
        if norm is None:
            fallback_thumb = self._thumbnails_by_id.get(frame.id or -1)
            preview = fallback_thumb if isinstance(fallback_thumb, np.ndarray) else None
            self.center_panel.set_preview_image(preview, fit=fit)
            return

        mode = self.center_panel.stretch_mode()
        if mode == "stf":
            s, m, h = compute_stf_parameters(norm)
            self.center_panel.set_manual_stretch_values(s, m, h)
            preview = stretch_normalized_image(norm, stf=False, shadows=s, midtone=m, highlights=h)
        elif mode == "linear":
            # Auto-Stretch unchecked cleanly: display raw linear (unstretched) image
            preview = stretch_normalized_image(norm, stf=False, shadows=0.0, midtone=0.5, highlights=1.0)
        else:
            # Explicit manual stretch adjusted by the user's sliders
            s, m, h = self.center_panel.manual_stretch_values()
            preview = stretch_normalized_image(norm, stf=False, shadows=s, midtone=m, highlights=h)

        self.center_panel.set_preview_image(preview, fit=fit)

    def _on_stretch_toggled(self, _enabled: bool) -> None:
        if self._selected_frame_id is not None:
            self._render_frame_preview(self._frames_by_id.get(self._selected_frame_id), fit=False)

    def _on_manual_stretch_changed(self, _shadows: float, _midtone: float, _highlights: float) -> None:
        if self._selected_frame_id is not None:
            self._render_frame_preview(self._frames_by_id.get(self._selected_frame_id), fit=False)

    def _on_frame_status_requested(self, frame_id: int, new_status: str) -> None:
        frame = self._frames_by_id.get(frame_id)
        if frame is None:
            return
        frame.status = new_status
        frame.status_locked = True
        if new_status == "ACCEPTED":
            frame.reject_reasons = []
        if frame.id is not None:
            self.db.update_frame_statuses([frame])
        self.center_panel.set_frames(self._frames)
        self.center_panel.display_frame(frame)
        self.filmstrip_panel.set_frames(self._frames, thumbnails=self._thumbnails_by_id)
        self.filmstrip_panel.select_frame(frame_id)
        self.right_panel.set_frames(self._frames)
        self.statusBar().showMessage(f"Frame '{frame.file_name}' manually marked {new_status}.")

    def _on_transfers_completed(self, result: ExecutionResult) -> None:
        """Keep in-memory frame paths valid when the user explicitly chose Move mode."""
        if result.mode != "MOVE" or not result.transfers:
            return
        moved_map = {
            str(t.source.resolve()): t.destination
            for t in result.transfers
            if not t.convert_to_xisf
        }
        if not moved_map:
            return
        for frame in self._frames:
            if not frame.file_path:
                continue
            resolved = str(Path(frame.file_path).resolve())
            if resolved in moved_map:
                new_path = moved_map[resolved]
                frame.file_path = str(new_path)
                frame.file_name = new_path.name
        self._norm_preview_cache.clear()
        self.filmstrip_panel.set_frames(self._frames, thumbnails=self._thumbnails_by_id)
        if self._selected_frame_id is not None:
            self.select_frame(self._selected_frame_id)

    def _on_cutoff_from_frame_requested(self, metric_key: str, value: object) -> None:
        """Copy the currently inspected frame's metric(s) into Manual threshold sliders and re-evaluate."""
        self.left_panel.set_manual_cutoff_from_frame(metric_key, value)  # type: ignore[arg-type]
        if metric_key == "all":
            self.statusBar().showMessage(
                "Manual cutoffs set from selected reference frame — thresholds re-evaluated."
            )
        else:
            friendly = {
                "min_star_count": "Min Star Count",
                "max_median_adu": "Max Median / BG",
                "max_fwhm_px": "Max FWHM / HFR",
                "max_eccentricity": "Max Eccentricity",
                "max_faint_cloud": "Max Faint-Cloud Score",
            }.get(metric_key, metric_key)
            self.statusBar().showMessage(
                f"Set manual {friendly} cutoff to {value:g} from selected frame."
                if isinstance(value, (int, float))
                else f"Set manual {friendly} cutoff from selected frame."
            )

    def _on_thresholds_changed(self, config: ThresholdConfig) -> None:
        if not self._frames:
            mode = f"Auto ({config.sigma_multiplier:.1f}σ)" if config.auto_mode else "Manual"
            self.statusBar().showMessage(
                f"Thresholds updated ({mode}): Stars≥{config.min_star_count}, "
                f"Median≤{config.max_median_adu:.0f}, FWHM≤{config.max_fwhm_px:.1f}px"
            )
            return

        self.left_panel.set_filtering_busy(True, "Updating Auto-Filter...")
        if len(self._frames) >= 40:
            QApplication.processEvents()
        try:
            compute_relative_cloud_scores(
                self._frames,
                drift_compensation=config.drift_compensation if config.auto_mode else False,
                drift_window=config.drift_window,
            )
            effective = evaluate_thresholds(self._frames, config, respect_locked=True)
            if self.left_panel.auto_match_calibration_enabled():
                match_calibration_to_lights(self._frames, respect_locked=True)
            self.db.update_frame_statuses(self._frames)
            self.left_panel.set_effective_thresholds_hint(effective)
            self.center_panel.set_frames(self._frames)
            if self._selected_frame_id is not None:
                self.center_panel.display_frame(self._frames_by_id.get(self._selected_frame_id))
            self.filmstrip_panel.set_frames(self._frames, thumbnails=self._thumbnails_by_id)
            self.filmstrip_panel.select_frame(self._selected_frame_id)
            self.right_panel.set_frames(self._frames)
        finally:
            self.left_panel.set_filtering_busy(False)

        lights = [f for f in self._frames if f.frame_type in ("LIGHT", "UNKNOWN")]
        accepted = sum(1 for f in lights if f.status == "ACCEPTED")
        rejected = sum(1 for f in lights if f.status == "REJECTED")
        mode = (
            f"Auto ({effective.sigma_multiplier:.1f}σ)"
            if effective.auto_mode
            else "Manual"
        )
        self.statusBar().showMessage(
            f"{mode} thresholds applied: {accepted} accepted, {rejected} rejected "
            f"(Cloud ≤ {effective.max_faint_cloud:.2f})."
        )

    @staticmethod
    def _parse_profile_float(raw: str) -> float | None:
        cleaned = (raw or "").strip()
        if not cleaned:
            return None
        # Allow entries like "3.76 um", "400mm", "2.9"
        import re

        match = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
        if not match:
            return None
        try:
            return float(match.group(0))
        except ValueError:
            return None

    def _sync_profile_pixel_scale(self, profile: EquipmentProfile) -> None:
        px = self._parse_profile_float(profile.pixel_size_um)
        fl = self._parse_profile_float(profile.focal_length_mm)
        self.center_panel.set_fallback_pixel_scale(compute_pixel_scale_arcsec(px, fl))

    def _on_profile_changed(self, profile: EquipmentProfile) -> None:
        self.right_panel.set_equipment_profile(profile)
        self._sync_profile_pixel_scale(profile)
        self.statusBar().showMessage(f"Active equipment profile: {profile.name}")

    def _on_operation_mode_changed(self, mode: str) -> None:
        if mode == "MOVE":
            self.mode_badge_lbl.setText("Mode: Move (Confirm Required)")
            self.mode_badge_lbl.setStyleSheet(
                "color: #fde68a; background-color: #2e2212; border: 1px solid #f59e0b; "
                "border-radius: 4px; padding: 1px 8px; font-weight: 600;"
            )
        else:
            self.mode_badge_lbl.setText("Mode: Copy (Safe)")
            self.mode_badge_lbl.setStyleSheet(
                "color: #bbf7d0; background-color: #132a1d; border: 1px solid #22c55e; "
                "border-radius: 4px; padding: 1px 8px; font-weight: 600;"
            )

    def _on_auto_match_calibration_toggled(self, enabled: bool) -> None:
        if not self._frames:
            self.statusBar().showMessage(
                "Auto-match Calibration Frames enabled — Flats, Darks, and Bias will match Lights on scan."
                if enabled
                else "Auto-match Calibration Frames disabled."
            )
            return

        if enabled:
            summary = match_calibration_to_lights(self._frames, respect_locked=True)
            parts: list[str] = []
            if summary.flats.total_flats:
                ftxt = f"{summary.flats.matched_flats}/{summary.flats.total_flats} flats"
                if summary.flats.matched_filters:
                    ftxt += f" ({', '.join(summary.flats.matched_filters)})"
                parts.append(ftxt)
            if summary.darks.total_darks:
                dtxt = f"{summary.darks.matched_darks}/{summary.darks.total_darks} darks"
                if summary.darks.matched_exposures:
                    dtxt += f" ({', '.join(summary.darks.matched_exposures)})"
                parts.append(dtxt)
            if summary.biases.total_biases:
                parts.append(f"{summary.biases.matched_biases}/{summary.biases.total_biases} biases")

            msg = (
                "Calibration Match: " + " · ".join(parts)
                if parts
                else "Auto-match Calibration Frames enabled (no calibration frames loaded yet)."
            )
            missing_bits: list[str] = []
            if summary.flats.total_flats and summary.flats.missing_filters:
                missing_bits.append(f"flats: {', '.join(summary.flats.missing_filters)}")
            if summary.darks.total_darks and summary.darks.missing_exposures:
                missing_bits.append(f"darks: {', '.join(summary.darks.missing_exposures)}")
            if missing_bits:
                msg += " · Missing " + "; ".join(missing_bits)
        else:
            reset_calibration_matches(self._frames, respect_locked=True)
            total_cal = sum(
                1 for f in self._frames if f.frame_type in ("FLAT", "DARK", "BIAS")
            )
            msg = (
                f"Auto-match Calibration Frames disabled — {total_cal} calibration frame(s) restored to Accepted."
            )

        self.db.update_frame_statuses(self._frames)
        if self._selected_frame_id is not None:
            self.center_panel.display_frame(self._frames_by_id.get(self._selected_frame_id))
        self.filmstrip_panel.set_frames(self._frames, thumbnails=self._thumbnails_by_id)
        self.filmstrip_panel.select_frame(self._selected_frame_id)
        self.right_panel.set_frames(self._frames)
        self.statusBar().showMessage(msg)

    def _on_auto_match_flats_toggled(self, enabled: bool) -> None:
        self._on_auto_match_calibration_toggled(enabled)

    def _on_scan_requested(self) -> None:
        lights = self.left_panel.selected_intake_paths()
        cal_paths = self.left_panel.calibration_intake_paths()
        if not lights and not cal_paths:
            self.statusBar().showMessage(
                "Choose a Lights folder/files or calibration folder(s) to scan."
            )
            return
        self.start_analysis(
            lights,
            calibration_paths=cal_paths,
            append_to_session=self.left_panel.append_to_session_enabled(),
            light_sources=self.left_panel.staged_light_source_paths(),
            cal_sources=self.left_panel.staged_calibration_source_paths(),
        )

    def show_equipment_profiles_dialog(self, add_new: bool = False) -> None:
        """Open the Equipment Profiles popup dialog to add, edit, or delete saved profiles."""
        active_name = self.current_profile().name
        dialog = EquipmentProfileDialog(
            self.profile_store,
            initial_profile_name=active_name,
            add_new=add_new,
            parent=self,
        )
        dialog.exec()
        self.refresh_profiles(select_name=dialog.selected_profile_name)

    def load_saved_session(self, session_id: int) -> bool:
        """Reload a previously persisted session from SQLite without re-running SEP."""
        session = self.db.get_session(session_id)
        if session is None:
            self.statusBar().showMessage(f"Session #{session_id} not found in database.")
            return False

        frames = self.db.list_frames(session_id)
        self._active_session = session
        self._norm_preview_cache.clear()
        self._thumbnails_by_id.clear()

        self.left_panel.set_auto_session_name(session.name)

        # Restore ALL persisted light and calibration sources (deduplicated) into 1. Load Frames.
        # When v11+ `session.source_paths` is populated, use it directly so individual file selections
        # are preserved accurately; fall back to session_nights / origin_dir for legacy sessions.
        restored_lights: list[str] = []
        seen_lights: set[str] = set()
        light_candidates = (
            list(session.source_paths)
            if session.source_paths
            else [
                str(n.get("source_dir") or "") for n in self.db.list_session_nights(session_id)
            ]
            + ([session.origin_dir] if session.origin_dir else [])
        )
        for candidate in light_candidates:
            cleaned = str(candidate or "").strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen_lights:
                seen_lights.add(key)
                restored_lights.append(cleaned)
        if not restored_lights:
            for f in frames:
                if f.frame_type in ("LIGHT", "UNKNOWN") and f.file_path:
                    parent_dir = str(Path(f.file_path).parent)
                    if parent_dir.lower() not in seen_lights:
                        seen_lights.add(parent_dir.lower())
                        restored_lights.append(parent_dir)

        restored_cal: dict[str, list[str]] = {
            ft: list(paths)
            for ft, paths in session.calibration_sources.items()
            if ft in ("FLAT", "DARK", "BIAS") and paths
        }
        for ft in ("FLAT", "DARK", "BIAS"):
            if ft not in restored_cal:
                seen_c: set[str] = set()
                dirs_c: list[str] = []
                for f in frames:
                    if f.frame_type == ft and f.file_path:
                        parent_dir = str(Path(f.file_path).parent)
                        if parent_dir.lower() not in seen_c:
                            seen_c.add(parent_dir.lower())
                            dirs_c.append(parent_dir)
                if dirs_c:
                    restored_cal[ft] = dirs_c

        self.left_panel.restore_staged_sources(restored_lights, restored_cal)
        self.left_panel.set_nights_summary(group_frames_by_night(frames))

        if session.equipment_profile:
            self.refresh_profiles(select_name=session.equipment_profile)

        self.right_panel.set_origin_dir(session.origin_dir)
        self.right_panel.set_destination_dir(session.destination_dir)
        self.right_panel.set_session(session)

        self._sync_filter_exposure_groups(frames)
        effective = evaluate_thresholds(
            frames,
            self.left_panel.current_thresholds(),
            respect_locked=True,
        )
        self.left_panel.set_effective_thresholds_hint(effective)

        cached_thumbs = load_session_thumbnails_from_cache(
            self.paths.cache_dir,
            session_id,
            [f.id for f in frames if f.id is not None],
        )
        self.load_frames(frames, thumbnails=cached_thumbs)

        lights = [f for f in frames if f.frame_type in ("LIGHT", "UNKNOWN")]
        accepted = sum(1 for f in lights if f.status == "ACCEPTED")
        rejected = sum(1 for f in lights if f.status == "REJECTED")
        self.statusBar().showMessage(
            f"Reloaded '{session.name}' from SQLite (no SEP re-run) — "
            f"{len(lights)} lights ({accepted} accepted, {rejected} rejected)."
        )
        return True

    def show_session_browser(self) -> None:
        """Open the saved sessions browser dialog and reload the chosen session."""
        dialog = SessionBrowserDialog(
            self.db,
            cache_dir=self.paths.cache_dir,
            parent=self,
        )
        if dialog.exec() == SessionBrowserDialog.DialogCode.Accepted and dialog.selected_session_id is not None:
            self.load_saved_session(dialog.selected_session_id)

    def show_session_goals(self) -> None:
        """Open the dedicated Session Goals & Progress horizontal bar chart window."""
        dialog = SessionGoalsDialog(
            db=self.db,
            session=self._active_session,
            frames=self._frames,
            parent=self,
        )
        dialog.exec()

    def show_about_dialog(self) -> None:
        """Open the lightweight offline About, Disclaimer & Update Checker dialog."""
        dialog = AboutDialog(self.paths, self.db, parent=self)
        dialog.exec()

    def check_for_updates_async(self, silent_if_current: bool = False) -> None:
        """Run a privacy-safe, one-way GitHub version.json check in the background."""
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self._update_silent_mode = bool(silent_if_current)
        if not silent_if_current:
            self.statusBar().showMessage("Checking GitHub for SkyCull updates...")
        worker = UpdateCheckWorker(current_version=APP_VERSION, parent=self)
        worker.check_finished.connect(self._on_update_check_finished)
        worker.finished.connect(self._on_update_worker_cleanup)
        self._update_worker = worker
        worker.start()

    def _on_update_check_finished(self, result: UpdateCheckResult) -> None:
        if result.status == "update_available":
            self.statusBar().showMessage(
                f"Update available: SkyCull v{result.latest_version} (current: v{result.current_version})."
            )
            if not self.suppress_completion_dialogs:
                show_update_available_dialog(result, parent=self)
        elif not self._update_silent_mode:
            if result.status == "up_to_date":
                msg = f"You're up to date (v{result.current_version} is the latest version)."
                self.statusBar().showMessage(msg)
                if not self.suppress_completion_dialogs:
                    QMessageBox.information(self, "Up to Date", msg)
            else:
                msg = (
                    "Could not reach GitHub right now to check for updates. "
                    "Please check your internet connection and try again later."
                )
                self.statusBar().showMessage(msg)
                if not self.suppress_completion_dialogs:
                    QMessageBox.information(self, "Unable to Check for Updates", msg)

    def _on_update_worker_cleanup(self) -> None:
        if self._update_worker is not None:
            self._update_worker.deleteLater()
            self._update_worker = None

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(3000)
        if self._update_worker is not None and self._update_worker.isRunning():
            self._update_worker.wait(1000)
        self.right_panel.wait_for_transfer(3000)
        super().closeEvent(event)
