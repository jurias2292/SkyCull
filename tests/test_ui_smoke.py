"""Headless PySide6 smoke and integration tests for MainWindow, worker, and About dialog."""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from skycull import APP_VERSION
from skycull.app import bootstrap_services, load_app_icon
from skycull.core.models import FrameRecord
from skycull.ui.dialogs.about_dialog import (
    TERMS_ACK_SETTING_KEY,
    AboutDialog,
    is_terms_acknowledged,
)
from skycull.ui.dialogs.equipment_profile_dialog import EquipmentProfileDialog
from skycull.ui.dialogs.session_browser_dialog import SessionBrowserDialog
from skycull.ui.dialogs.session_goals_dialog import SessionGoalsDialog
from skycull.ui.main_window import MainWindow, compute_adaptive_layout
from skycull.ui.theme import get_stylesheet
from skycull.utils.paths import get_asset_path

TEST_SAMPLES_DIR = Path(__file__).resolve().parents[1] / "test_samples"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    app.setStyleSheet(get_stylesheet())
    return app


def test_main_window_boots_and_syncs_frame_selection(qapp: QApplication, tmp_path: Path) -> None:
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)

    assert window.windowTitle() == "SkyCull"
    assert APP_VERSION == "1.3.0"
    assert window.right_panel.current_operation_mode() == "COPY"
    assert window.right_panel.open_dest_btn.isEnabled() is False
    assert get_asset_path("skycull_icon.ico").is_file()
    assert not load_app_icon().isNull()
    assert not window.windowIcon().isNull()

    # Verify 4-step workflow layout, top utility bar, unified staging queues, and collapsible drawers
    menu_titles = [act.text().replace("&", "") for act in window.menuBar().actions()]
    assert menu_titles[:2] == ["File", "Equipment Profiles"]
    assert hasattr(window, "top_bar")
    assert hasattr(window, "profile_combo")
    assert hasattr(window, "sessions_nav_btn")
    assert hasattr(window, "target_progress_nav_btn")
    assert hasattr(window, "settings_btn")
    assert hasattr(window.left_panel, "lights_queue")
    assert hasattr(window.left_panel, "flats_queue")
    assert hasattr(window.left_panel, "darks_queue")
    assert hasattr(window.left_panel, "bias_queue")
    assert window.left_panel.calibration_drawer_btn.isChecked() is False
    assert window.left_panel.advanced_toggle_btn.isChecked() is False
    assert window.left_panel.scan_btn.text() == "Scan Frames"
    assert hasattr(window.left_panel, "reset_btn")
    assert window.left_panel.cancel_btn.property("variant") == "reject"
    assert window.right_panel.export_cancel_btn.property("variant") == "reject"
    assert hasattr(window.right_panel, "convert_cal_xisf_chk")
    assert window.right_panel.convert_cal_xisf_chk.isChecked() is False
    qss = get_stylesheet()
    assert "QProgressBar::chunk" in qss and "#f59e0b" in qss and "#0b0e13" in qss
    assert hasattr(window.right_panel, "dest_edit")
    assert hasattr(window.right_panel, "start_btn")
    assert hasattr(window.right_panel, "copy_summary_btn")
    assert hasattr(window.right_panel, "profile_combo")
    assert window.right_panel.keep_original_names_chk.isChecked() is True
    assert window.right_panel.rename_dry_run_btn.text() == "Preview File Mapping"
    assert "dry-run" in window.right_panel.rename_dry_run_btn.toolTip().lower()
    assert not hasattr(window.left_panel, "dest_edit")
    assert hasattr(window.left_panel, "session_goals_btn")
    assert hasattr(window.center_panel, "shadows_slider")
    assert hasattr(window.center_panel, "midtones_slider")
    assert hasattr(window.center_panel, "highlights_slider")
    assert "JSON preset" in window.left_panel.save_preset_btn.toolTip()
    assert "Delete" in window.left_panel.delete_preset_btn.toolTip()
    assert set(window.left_panel._help_buttons.keys()) == {
        "auto",
        "sigma",
        "drift",
        "stars",
        "median",
        "fwhm",
        "ecc",
        "cloud",
        "obstruction",
        "satellites",
    }
    assert all(btn.toolTip() for btn in window.left_panel._help_buttons.values())

    # EquipmentProfileDialog creates and persists a new profile and syncs top-bar + Export rig selectors
    prof_dialog = EquipmentProfileDialog(store, add_new=True, parent=window)
    prof_dialog.name_edit.setText("Seestar S30 Pro")
    prof_dialog.telescope_edit.setText("ZWO Seestar S30 Pro")
    prof_dialog.filters_edit.setText("LP Dual-Band")
    prof_dialog.save_and_accept()
    window.refresh_profiles(select_name=prof_dialog.selected_profile_name)
    assert window.current_profile().name == "Seestar S30 Pro"
    assert window.right_panel.profile_combo.currentText() == "Seestar S30 Pro"

    # Multi-file staging queue check
    f_a = tmp_path / "a.fit"
    f_b = tmp_path / "b.fit"
    f_a.write_bytes(b"")
    f_b.write_bytes(b"")
    window.left_panel.set_selected_files([str(f_a), str(f_b)])
    assert window.left_panel.selected_intake_paths() == [str(f_a.resolve()), str(f_b.resolve())]
    assert "2 files queued" in window.left_panel.lights_queue.summary_lbl.text()

    frames = [
        FrameRecord(
            id=1,
            file_name="M31_L_120s_0001.fits",
            target_name="M31",
            filter_name="L",
            exposure_s=120.0,
            star_count=420,
            median_adu=980.5,
            bg_rms=14.2,
            fwhm_px=2.8,
            hfr_px=1.6,
            eccentricity=0.41,
            faint_cloud_score=0.4,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_name="M31_L_120s_0002.fits",
            target_name="M31",
            filter_name="L",
            exposure_s=120.0,
            star_count=35,
            median_adu=6420.0,
            bg_rms=48.1,
            fwhm_px=6.2,
            hfr_px=3.9,
            eccentricity=0.72,
            faint_cloud_score=4.8,
            bg_peak_sigma=6.55,
            status="REJECTED",
            reject_reasons=[
                "Local obstruction / gradient (6.6σ vs 0.5σ ref)",
                "Faint cloud (4.80 > 1.20)",
            ],
        ),
    ]
    window.load_frames(frames)
    assert window.center_panel.frame_title_lbl.text() == "M31_L_120s_0001.fits"
    assert window.center_panel.status_badge.text() == "ACCEPTED"
    # Fallback thumbnail label shows Object · Filter when no thumbnail is loaded yet
    assert window.filmstrip_panel._cards[1].thumb_lbl.text() == "M31 · L"

    window.select_frame(2)
    assert window.center_panel.frame_title_lbl.text() == "M31_L_120s_0002.fits"
    assert window.center_panel.status_badge.text() == "REJECTED"
    assert window.center_panel._metric_labels["peak_sigma"].text() == "6.55σ"
    # Verify FWHM arcsecond display when pixel scale is provided via Equipment Profile or header
    window.center_panel.set_fallback_pixel_scale(1.5)
    assert '9.3"' in window.center_panel._metric_labels["fwhm_hfr"].text()
    assert "Local obstruction / gradient" in window.center_panel.reject_reason_lbl.text()
    assert "M31" in window.right_panel.build_summary_text("unified")
    assert "M31" in window.right_panel.build_summary_text("astrobin")
    assert "M31" in window.right_panel.build_summary_text("social")
    window.close()


def test_background_worker_analyzes_seestar_samples_and_persists(
    qapp: QApplication, tmp_path: Path
) -> None:
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True
    window.right_panel.suppress_completion_dialogs = True

    # Use the 10 SH2-273 frames so the headless UI worker test stays fast even with 250+ samples
    sh2_files = sorted(TEST_SAMPLES_DIR.glob("*SH2-273*.fit*"))
    assert len(sh2_files) == 10

    loop = QEventLoop()
    window.start_analysis(sh2_files)
    assert window._worker is not None
    window._worker.finished.connect(loop.quit)
    QTimer.singleShot(30_000, loop.quit)
    loop.exec()

    assert len(window._frames) == 10
    assert window._active_session is not None
    assert re.match(r"^SH2-273 \(\d{4}-\d{2}-\d{2} \d{2}:\d{2}\)$", window._active_session.name)
    assert window.left_panel.session_name_edit.text() == window._active_session.name
    assert "loaded and analyzed" in window.statusBar().currentMessage()
    assert len(db.list_sessions()) == 1
    assert len(db.list_frames(window._active_session.id)) == len(window._frames)
    assert len(db.list_session_nights(window._active_session.id)) == 1
    assert window.center_panel.preview_view._has_image is True
    assert window.center_panel.scatter_plot._plot_widget is not None
    assert len(window.filmstrip_panel._cards) == len(window._frames)
    assert all(card.has_pixmap() for card in window.filmstrip_panel._cards.values())

    # Zero-calibration graceful no-op check
    window.right_panel.execute_organize_flats()
    assert "0 flats" in window.statusBar().currentMessage()

    # Dry-run preview table, background Copy export via Start button (auto-sorted into Destination/SkyCull/Lights/)
    export_dir = tmp_path / "export_out"
    window.right_panel.set_destination_dir(str(export_dir))
    plan = window.right_panel.preview_batch_rename()
    accepted_count = sum(1 for f in window._frames if f.status == "ACCEPTED")
    assert len(plan) == accepted_count
    assert window.right_panel.dry_run_table.rowCount() == accepted_count
    assert all(t.destination.parent == (export_dir / "SkyCull" / "Lights").resolve() for t in plan)
    # Picking a folder already named SkyCull must not nest SkyCull/SkyCull
    assert window.right_panel._resolve_skycull_output_root(export_dir / "SkyCull") == (export_dir / "SkyCull")

    export_loop = QEventLoop()
    window.right_panel.start_export()
    assert window.right_panel._transfer_worker is not None
    window.right_panel._transfer_worker.finished.connect(export_loop.quit)
    QTimer.singleShot(15_000, export_loop.quit)
    export_loop.exec()
    assert "copied" in window.statusBar().currentMessage().lower()
    assert window.right_panel.open_dest_btn.isEnabled() is True
    assert window.right_panel._last_exported_dir == (export_dir / "SkyCull")
    assert len(list((export_dir / "SkyCull" / "Lights").glob("*.fit"))) == accepted_count
    assert not (export_dir / "SkyCull" / "Flats").exists()

    # Auto-Stretch (STF) toggle -> Linear (unstretched) -> Manual slider -> STF restore
    assert window.center_panel.stretch_mode() == "stf"
    stf_img = window.center_panel.preview_view._pixmap_item.pixmap().toImage()
    stf_mean = float(np.frombuffer(stf_img.constBits(), dtype=np.uint8).mean())

    window.center_panel.auto_stretch_btn.setChecked(False)
    assert window.center_panel.is_stf_enabled() is False
    assert window.center_panel.stretch_mode() == "linear"
    lin_img = window.center_panel.preview_view._pixmap_item.pixmap().toImage()
    lin_mean = float(np.frombuffer(lin_img.constBits(), dtype=np.uint8).mean())
    assert lin_mean < stf_mean  # Raw linear FITS is substantially darker than STF auto-stretched

    window.center_panel.midtones_slider.setValue(450)
    assert window.center_panel.is_stf_enabled() is False
    assert window.center_panel.stretch_mode() == "manual"

    window.center_panel.auto_stretch_btn.setChecked(True)
    assert window.center_panel.is_stf_enabled() is True
    assert window.center_panel.stretch_mode() == "stf"

    # Filmstrip vertical wheel event scrolls horizontally
    hbar = window.filmstrip_panel.scroll_area.horizontalScrollBar()
    hbar.setRange(0, 500)
    hbar.setValue(0)
    wheel_evt = QWheelEvent(
        QPointF(50, 50),
        QPointF(50, 50),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    window.filmstrip_panel.scroll_area.wheelEvent(wheel_evt)
    assert hbar.value() > 0

    # Session Goals & Progress window persists per-filter goals into SQLite session_goals
    goals_dlg = SessionGoalsDialog(
        db=db,
        session=window._active_session,
        frames=window._frames,
        parent=window,
    )
    assert window._active_session.name in goals_dlg.windowTitle()
    assert goals_dlg.table.rowCount() == 1
    goals_dlg._on_goal_frames_changed(0, 80)
    assert db.list_session_goals(window._active_session.id)["LP"]["goal_frames"] == 80
    goals_dlg.close()

    csv_file = window.right_panel.export_csv_to_path(tmp_path / "metrics.csv")
    assert csv_file.is_file()

    # Reload saved session from SQLite into a fresh MainWindow without re-running SEP (thumbnails restored from cache!)
    saved_session_id = window._active_session.id
    window.close()

    reloaded_window = MainWindow(paths=paths, db=db, profile_store=store)
    reloaded_window.suppress_completion_dialogs = True
    browser = SessionBrowserDialog(db=db, cache_dir=paths.cache_dir, parent=reloaded_window)
    assert browser.table.rowCount() == 1
    assert browser.table.columnCount() == 8
    created_cell = browser.table.item(0, 6).text()
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", created_cell)
    browser.close()

    assert reloaded_window.load_saved_session(saved_session_id) is True
    assert len(reloaded_window._frames) == 10
    assert reloaded_window.filmstrip_panel._cards
    assert all(card.has_pixmap() for card in reloaded_window.filmstrip_panel._cards.values())
    assert "Reloaded" in reloaded_window.statusBar().currentMessage()

    # Threshold preset save/load inside LeftIntakePanel
    reloaded_window.left_panel.auto_threshold_chk.setChecked(False)
    reloaded_window.left_panel.cloud_spin.setValue(3.2)
    saved_preset = reloaded_window.left_panel.save_threshold_preset("UI Test Preset")
    assert saved_preset is not None and saved_preset.is_file()
    reloaded_window.close()


def test_separate_calibration_origins_and_reset_session(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify Lights + multi-file calibration selection, XISF calibration export, and non-destructive Reset."""
    from skycull.core.xisf_writer import read_xisf_file

    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True
    window.right_panel.suppress_completion_dialogs = True

    sh2_files = sorted(TEST_SAMPLES_DIR.glob("*SH2-273*.fit*"))[:2]
    assert len(sh2_files) == 2

    # Shared Flats folder with 4 flats (2 nights/filters) where we explicitly pick ONLY 2 via Browse Files
    flats_dir = tmp_path / "asiair_flats"
    darks_dir = tmp_path / "cal_darks"
    bias_dir = tmp_path / "cal_bias"
    for d in (flats_dir, darks_dir, bias_dir):
        d.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(7)
    for folder, name, level, flt in (
        (flats_dir, "flat_pick_1.fits", 18000, "LP"),
        (flats_dir, "flat_pick_2.fits", 18100, "LP"),
        (flats_dir, "flat_ignore_3.fits", 19000, "Ha"),
        (flats_dir, "flat_ignore_4.fits", 19100, "Ha"),
        (darks_dir, "cal_dark_1.fits", 520, ""),
        (bias_dir, "cal_bias_1.fits", 495, ""),
    ):
        arr = np.clip(level + rng.normal(0, 8.0, size=(32, 48)), 0, 65535).astype(np.uint16)
        hdu = fits.PrimaryHDU(arr)
        if flt:
            hdu.header["FILTER"] = flt
        hdu.header["DATE-OBS"] = "2026-12-22T23:00:00"
        hdu.writeto(folder / name, overwrite=True)

    picked_flats = [str((flats_dir / "flat_pick_1.fits").resolve()), str((flats_dir / "flat_pick_2.fits").resolve())]
    window.left_panel.set_selected_files([str(p) for p in sh2_files])
    window.left_panel.set_calibration_files("FLAT", picked_flats)
    window.left_panel.set_calibration_folder("DARK", str(darks_dir))
    window.left_panel.set_calibration_files("BIAS", [str(bias_dir / "cal_bias_1.fits")])

    assert "2 files queued" in window.left_panel.flats_queue.summary_lbl.text()
    assert window.left_panel.calibration_intake_paths()["FLAT"] == picked_flats

    loop = QEventLoop()
    window._on_scan_requested()
    assert window._worker is not None
    window._worker.finished.connect(loop.quit)
    QTimer.singleShot(30_000, loop.quit)
    loop.exec()

    by_type = {ft: [f for f in window._frames if f.frame_type == ft] for ft in ("LIGHT", "FLAT", "DARK", "BIAS")}
    assert len(by_type["LIGHT"]) == 2
    # Only the 2 explicitly selected flats were indexed (not the other 2 in asiair_flats!)
    assert len(by_type["FLAT"]) == 2
    assert {f.file_name for f in by_type["FLAT"]} == {"flat_pick_1.fits", "flat_pick_2.fits"}
    assert all(f.status == "ACCEPTED" and f.star_count == 0 for f in by_type["FLAT"])
    assert len(by_type["DARK"]) == 1 and by_type["DARK"][0].status == "ACCEPTED" and by_type["DARK"][0].star_count == 0
    assert len(by_type["BIAS"]) == 1 and by_type["BIAS"][0].status == "ACCEPTED" and by_type["BIAS"][0].star_count == 0

    # Enable .xisf calibration conversion and verify dry-run Calibration Mapping table shows .xisf
    export_dir = tmp_path / "sorted_export"
    window.right_panel.set_destination_dir(str(export_dir))
    window.right_panel.convert_cal_xisf_chk.setChecked(True)
    cal_plan = window.right_panel.preview_organize_calibration()
    assert len(cal_plan) == 4
    assert all(t.destination.suffix == ".xisf" and t.convert_to_xisf for t in cal_plan)
    table_dests = [
        window.right_panel.dry_run_table.item(r, 1).text()
        for r in range(window.right_panel.dry_run_table.rowCount())
    ]
    assert all(text.endswith(".xisf") for text in table_dests)

    # Export combined scope (Lights stay .fit; Flats/Darks/Bias convert to .xisf; originals untouched)
    export_loop = QEventLoop()
    window.right_panel.start_export()
    assert window.right_panel._transfer_worker is not None
    window.right_panel._transfer_worker.finished.connect(export_loop.quit)
    QTimer.singleShot(15_000, export_loop.quit)
    export_loop.exec()

    xisf_flat = export_dir / "SkyCull" / "Flats" / "flat_pick_1.xisf"
    xisf_dark = export_dir / "SkyCull" / "Darks" / "cal_dark_1.xisf"
    xisf_bias = export_dir / "SkyCull" / "Bias" / "cal_bias_1.xisf"
    assert xisf_flat.is_file()
    assert (export_dir / "SkyCull" / "Flats" / "flat_pick_2.xisf").is_file()
    assert not (export_dir / "SkyCull" / "Flats" / "flat_ignore_3.xisf").exists()
    assert xisf_dark.is_file()
    assert xisf_bias.is_file()
    # Lights stay .fit untouched
    exported_lights = list((export_dir / "SkyCull" / "Lights").glob("*.fit"))
    assert len(exported_lights) >= 1
    assert not list((export_dir / "SkyCull" / "Lights").glob("*.xisf"))
    # Originals remain untouched
    assert (flats_dir / "flat_pick_1.fits").is_file()
    assert (darks_dir / "cal_dark_1.fits").is_file()
    assert (bias_dir / "cal_bias_1.fits").is_file()

    # Verify generated .xisf header & dimensions
    px, attrs, kw = read_xisf_file(xisf_flat)
    assert px.shape == (32, 48)
    assert attrs["geometry"] == "48:32:1"
    assert attrs["sampleFormat"] == "UInt16"
    assert kw["FILTER"] == "'LP'"

    saved_sessions_before = len(db.list_sessions())
    saved_profiles_before = len(store.list_profiles())
    saved_presets_before = len(window.preset_store.list_presets())

    # Reset clears all staging queues + loaded views without deleting DB
    window.reset_session()
    assert window.left_panel.lights_queue.file_count() == 0
    assert window.left_panel.flats_queue.file_count() == 0
    assert window.left_panel.darks_queue.file_count() == 0
    assert window.left_panel.bias_queue.file_count() == 0
    assert window.right_panel.open_dest_btn.isEnabled() is False
    assert window.left_panel.calibration_intake_paths() == {}
    assert window.left_panel.session_name_edit.text() == "New Session"
    assert window._frames == []
    assert window._active_session is None
    assert window.center_panel.frame_title_lbl.text() == "No FITS frame selected"
    assert window.center_panel.preview_view._has_image is False
    assert len(window.filmstrip_panel._cards) == 0
    assert len(db.list_sessions()) == saved_sessions_before
    assert len(store.list_profiles()) == saved_profiles_before
    assert len(window.preset_store.list_presets()) == saved_presets_before
    window.close()


def test_append_to_session_xisf_export_and_telescope_renaming(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify Append-to-Session deduplication, .xisf intake & export, and {telescope} renaming."""
    from skycull.core.xisf_writer import convert_fits_to_xisf

    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True
    window.right_panel.suppress_completion_dialogs = True

    # Set an active Equipment Profile with a Telescope name
    prof_dialog = EquipmentProfileDialog(store, add_new=True, parent=window)
    prof_dialog.name_edit.setText("Seestar Rig")
    prof_dialog.telescope_edit.setText("ZWO Seestar S30 Pro")
    prof_dialog.save_and_accept()
    window.refresh_profiles(select_name="Seestar Rig")

    sh2_files = sorted(TEST_SAMPLES_DIR.glob("*SH2-273*.fit*"))[:3]
    assert len(sh2_files) == 3

    # Initial scan with 2 Lights -> creates 1 session with date+time name
    window.left_panel.set_selected_files([str(sh2_files[0]), str(sh2_files[1])])
    loop1 = QEventLoop()
    window._on_scan_requested()
    assert window._worker is not None
    window._worker.finished.connect(loop1.quit)
    QTimer.singleShot(30_000, loop1.quit)
    loop1.exec()

    assert len(db.list_sessions()) == 1
    first_session_id = window._active_session.id
    assert len(window._frames) == 2

    # Create .xisf calibration files (Flat + Dark) to append alongside 1 duplicate + 1 new Light
    xisf_flats = tmp_path / "xisf_flats"
    xisf_darks = tmp_path / "xisf_darks"
    tmp_fits = tmp_path / "cal_seed.fits"
    arr = np.full((24, 32), 15000, dtype=np.uint16)
    hdu = fits.PrimaryHDU(arr)
    hdu.header["FILTER"] = "LP"
    hdu.header["DATE-OBS"] = "2026-12-24T22:15:00"
    hdu.writeto(tmp_fits, overwrite=True)
    flat_xisf = convert_fits_to_xisf(tmp_fits, xisf_flats / "MasterFlat_LP.xisf")
    dark_xisf = convert_fits_to_xisf(tmp_fits, xisf_darks / "MasterDark_60s.xisf")

    # Enable Append to current session, include duplicate sh2_files[1] + new sh2_files[2] + .xisf calibrations
    window.left_panel.append_session_chk.setChecked(True)
    window.left_panel.set_selected_files([str(sh2_files[1]), str(sh2_files[2])])
    window.left_panel.set_calibration_folder("FLAT", str(xisf_flats))
    window.left_panel.set_calibration_folder("DARK", str(xisf_darks))

    loop2 = QEventLoop()
    window._on_scan_requested()
    assert window._worker is not None
    window._worker.finished.connect(loop2.quit)
    QTimer.singleShot(30_000, loop2.quit)
    loop2.exec()

    # Still the exact same session in SQLite; duplicate sh2_files[1] skipped -> 3 Lights + 1 Flat + 1 Dark
    assert len(db.list_sessions()) == 1
    assert window._active_session.id == first_session_id
    assert len(window._frames) == 5
    assert sum(1 for f in window._frames if f.frame_type == "LIGHT") == 3
    assert sum(1 for f in window._frames if f.frame_type == "FLAT") == 1
    assert sum(1 for f in window._frames if f.frame_type == "DARK") == 1
    assert "duplicate" in window.statusBar().currentMessage().lower()

    # Enable telescope naming on BOTH Lights and Calibration and verify Dry-Run Preview + Copy Export
    export_dir = tmp_path / "append_export"
    window.right_panel.set_destination_dir(str(export_dir))
    window.right_panel.include_telescope_lights_chk.setChecked(True)
    window.right_panel.include_telescope_cal_chk.setChecked(True)
    window.right_panel.convert_cal_xisf_chk.setChecked(True)

    cal_preview = window.right_panel.preview_organize_calibration()
    assert len(cal_preview) == 2
    assert all("ZWO_Seestar_S30_Pro_" in p.destination.name and p.destination.suffix == ".xisf" for p in cal_preview)

    combined_preview = window.right_panel.preview_current_scope()
    assert any(p.frame_type == "FLAT" and p.destination.suffix == ".xisf" for p in combined_preview)
    assert any(
        p.frame_type == "LIGHT" and p.destination.name.startswith("ZWO_Seestar_S30_Pro_")
        for p in combined_preview
    )

    exp_loop = QEventLoop()
    window.right_panel.start_export()
    assert window.right_panel._transfer_worker is not None
    window.right_panel._transfer_worker.finished.connect(exp_loop.quit)
    QTimer.singleShot(15_000, exp_loop.quit)
    exp_loop.exec()

    assert (export_dir / "SkyCull" / "Flats" / "ZWO_Seestar_S30_Pro_MasterFlat_LP.xisf").is_file()
    assert (export_dir / "SkyCull" / "Darks" / "ZWO_Seestar_S30_Pro_MasterDark_60s.xisf").is_file()
    exported_lights = list((export_dir / "SkyCull" / "Lights").glob("ZWO_Seestar_S30_Pro_*.fit"))
    assert len(exported_lights) >= 1
    # Originals remain intact in Copy mode
    assert flat_xisf.is_file() and dark_xisf.is_file()
    window.close()


def test_adaptive_initial_layout_scales_cleanly_across_resolutions() -> None:
    """Verify screen-adaptive window & splitter sizing fits cleanly across common display sizes."""
    for avail_w, avail_h in ((1366, 728), (1536, 824), (1920, 1040), (2560, 1400), (3840, 2100)):
        win_w, win_h, col_sizes, row_sizes = compute_adaptive_layout(avail_w, avail_h)
        assert win_w <= avail_w and win_h <= avail_h
        assert sum(col_sizes) == win_w or col_sizes[1] >= 360
        left_w, center_w, right_w = col_sizes
        assert left_w >= 320 and right_w >= 330 and center_w >= 360
        if avail_w >= 1920:
            assert left_w >= 410 and right_w >= 420
        top_h, strip_h = row_sizes
        assert strip_h >= 174 and top_h >= 420


def test_advanced_culling_ui_controls_reference_cutoff_and_elongated_badges(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify multi-group UI badges, sigma/drift controls, Reference-Frame cutoff, and Elongated badges."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True

    frames = [
        FrameRecord(
            id=1,
            file_name="L_30s_01.fit",
            target_name="M31",
            filter_name="L",
            exposure_s=30.0,
            star_count=900,
            median_adu=3100.0,
            bg_rms=40.0,
            fwhm_px=3.0,
            hfr_px=1.6,
            eccentricity=0.38,
            faint_cloud_score=0.10,
            date_obs="2026-12-24T21:00:00",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_name="L_30s_02.fit",
            target_name="M31",
            filter_name="L",
            exposure_s=30.0,
            star_count=880,
            median_adu=3150.0,
            bg_rms=41.0,
            fwhm_px=3.6,
            hfr_px=1.9,
            eccentricity=0.40,
            faint_cloud_score=0.25,
            date_obs="2026-12-24T21:05:00",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=3,
            file_name="L_30s_03_trailed.fit",
            target_name="M31",
            filter_name="L",
            exposure_s=30.0,
            star_count=850,
            median_adu=3180.0,
            bg_rms=42.0,
            fwhm_px=4.8,
            hfr_px=2.4,
            eccentricity=0.78,
            faint_cloud_score=0.40,
            date_obs="2026-12-24T21:10:00",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=4,
            file_name="Ha_180s_01.fit",
            target_name="M31",
            filter_name="Ha",
            exposure_s=180.0,
            star_count=180,
            median_adu=920.0,
            bg_rms=18.0,
            fwhm_px=3.1,
            hfr_px=1.6,
            eccentricity=0.37,
            faint_cloud_score=0.05,
            date_obs="2026-12-24T22:00:00",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=5,
            file_name="Ha_180s_02.fit",
            target_name="M31",
            filter_name="Ha",
            exposure_s=180.0,
            star_count=175,
            median_adu=930.0,
            bg_rms=18.5,
            fwhm_px=3.2,
            hfr_px=1.7,
            eccentricity=0.39,
            faint_cloud_score=0.08,
            date_obs="2026-12-24T22:05:00",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=6,
            file_name="Ha_180s_03.fit",
            target_name="M31",
            filter_name="Ha",
            exposure_s=180.0,
            star_count=182,
            median_adu=915.0,
            bg_rms=17.8,
            fwhm_px=3.15,
            hfr_px=1.65,
            eccentricity=0.36,
            faint_cloud_score=0.06,
            date_obs="2026-12-24T22:10:00",
            status="ACCEPTED",
        ),
    ]
    window.load_frames(frames)

    # Multi-group summary indicator visible in both LeftIntakePanel and CenterInspectorPanel
    assert "2 groups: L 30s, Ha 180s" in window.left_panel.group_summary_lbl.text()
    assert "2 groups: L 30s, Ha 180s" in window.center_panel.group_badge.text()

    # Trigger Auto evaluation via Sigma preset change (Strict 1.5σ) and check Elongated / Reason badges
    window.left_panel.sigma_combo.setCurrentIndex(0)  # Strict (1.5σ)
    assert window.left_panel.sigma_spin.value() == pytest.approx(1.5)
    assert window._frames_by_id[3].is_elongated is True
    assert window._frames_by_id[1].is_elongated is False
    card3 = window.filmstrip_panel._cards[3]
    if window._frames_by_id[3].status == "REJECTED":
        assert card3.reason_badge.isHidden() is False
        assert card3.reason_badge.text() != ""
    else:
        # Accepted cards must never show yellow carousel banners
        assert card3.reason_badge.isHidden() is True
        assert card3.elongated_badge.isHidden() is True
    assert window.filmstrip_panel._cards[1].elongated_badge.isHidden() is True
    assert window.filmstrip_panel._cards[1].reason_badge.isHidden() is True

    window.select_frame(3)
    assert window.center_panel.elongated_badge.isHidden() is False
    window.select_frame(2)
    assert window.center_panel.elongated_badge.isHidden() is True

    # Toggle rolling-median drift compensation in Auto mode
    window.left_panel.drift_comp_chk.setChecked(True)
    assert window.left_panel.current_thresholds().drift_compensation is True
    assert "Rolling Drift" in window.left_panel.effective_hint_lbl.text()

    # "Use Selected Frame as Cutoff" (frame #2: FWHM=3.6) unchecks Auto & updates Manual threshold immediately
    assert window.center_panel.request_cutoff_from_current_frame("max_fwhm_px") is True
    assert window.left_panel.auto_threshold_chk.isChecked() is False
    assert window.left_panel.fwhm_spin.value() == pytest.approx(3.6)
    # Frame #3 (FWHM=4.8 > 3.6) must now be REJECTED while frame #2 (FWHM=3.6 <= 3.6) stays ACCEPTED
    assert window._frames_by_id[3].status == "REJECTED"
    assert window._frames_by_id[2].status == "ACCEPTED"

    # Set Star Count cutoff from frame #2 (880 stars) -> rejects frames with < 880 stars
    assert window.center_panel.request_cutoff_from_current_frame("min_star_count") is True
    assert window.left_panel.star_spin.value() == 880
    assert window._frames_by_id[1].status == "ACCEPTED"
    assert window._frames_by_id[4].status == "REJECTED"
    window.close()


def test_smart_flat_matcher_ui_toggle_and_export_filtering(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify unified Auto-match Calibration Frames UI toggle matches Flats/Darks/Bias and filters export."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True

    frames = [
        FrameRecord(
            id=1,
            file_path=str(tmp_path / "Light_M33_H.fit"),
            file_name="Light_M33_H.fit",
            frame_type="LIGHT",
            target_name="M33",
            filter_name="H",
            exposure_s=60.0,
            gain=202.0,
            offset_val=50.0,
            sensor_temp_c=-10.0,
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            rotator_deg=122.0,
            star_count=600,
            median_adu=1200.0,
            bg_rms=20.0,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_path=str(tmp_path / "Flat_384_H.fit"),
            file_name="Flat_384_H.fit",
            frame_type="FLAT",
            filter_name="H",
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=384.0,
            rotator_deg=122.0,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=3,
            file_path=str(tmp_path / "Flat_714_H.fit"),
            file_name="Flat_714_H.fit",
            frame_type="FLAT",
            filter_name="H",
            obs_night="2026-08-18",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            focal_length_mm=714.0,
            rotator_deg=122.0,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=4,
            file_path=str(tmp_path / "Dark_60s_G202.fit"),
            file_name="Dark_60s_G202.fit",
            frame_type="DARK",
            exposure_s=60.0,
            gain=202.0,
            offset_val=50.0,
            sensor_temp_c=-10.0,
            obs_night="2026-08-10",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=5,
            file_path=str(tmp_path / "Dark_180s_G202.fit"),
            file_name="Dark_180s_G202.fit",
            frame_type="DARK",
            exposure_s=180.0,
            gain=202.0,
            offset_val=50.0,
            sensor_temp_c=-10.0,
            obs_night="2026-08-10",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=6,
            file_path=str(tmp_path / "Bias_585MM_G202.fit"),
            file_name="Bias_585MM_G202.fit",
            frame_type="BIAS",
            gain=202.0,
            offset_val=50.0,
            obs_night="2026-08-10",
            width=3840,
            height=2160,
            binning=1,
            camera_name="ZWO ASI585MM Air",
            status="ACCEPTED",
        ),
        FrameRecord(
            id=7,
            file_path=str(tmp_path / "Bias_2600MC_G100.fit"),
            file_name="Bias_2600MC_G100.fit",
            frame_type="BIAS",
            gain=100.0,
            obs_night="2026-08-10",
            width=6248,
            height=4176,
            binning=1,
            bayer_pattern="RGGB",
            camera_name="ZWO ASI2600MC Pro",
            status="ACCEPTED",
        ),
    ]
    window.load_frames(frames)

    # Toggle Auto-match Calibration Frames ON -> matches Flat #2, Dark #4, Bias #6; rejects #3, #5, #7
    window.left_panel.auto_match_calibration_chk.setChecked(True)
    assert window._frames_by_id[2].status == "ACCEPTED"
    assert window._frames_by_id[3].status == "REJECTED"
    assert window._frames_by_id[4].status == "ACCEPTED"
    assert window._frames_by_id[5].status == "REJECTED"
    assert window._frames_by_id[6].status == "ACCEPTED"
    assert window._frames_by_id[7].status == "REJECTED"

    count_txt = window.right_panel.flats_count_lbl.text()
    assert "1/2 matched flats" in count_txt
    assert "1/2 matched darks" in count_txt
    assert "1/2 matched biases" in count_txt

    window.select_frame(2)
    assert window.center_panel.match_note_lbl.isHidden() is False
    assert "384mm" in window.center_panel.match_note_lbl.text()

    window.select_frame(4)
    assert window.center_panel.match_note_lbl.isHidden() is False
    assert "Matched Dark" in window.center_panel.match_note_lbl.text()

    window.select_frame(5)
    assert window.center_panel.reject_reason_lbl.isHidden() is False
    assert "exposure" in window.center_panel.reject_reason_lbl.text()

    # Dry-run calibration mapping includes ONLY the 3 matched calibration frames (1 flat, 1 dark, 1 bias)
    cal_plan = window.right_panel.preview_organize_calibration()
    assert {p.source.name for p in cal_plan} == {
        "Flat_384_H.fit",
        "Dark_60s_G202.fit",
        "Bias_585MM_G202.fit",
    }
    window.close()


def test_about_dialog_persists_terms_acknowledgment(qapp: QApplication, tmp_path: Path) -> None:
    paths, db, _store = bootstrap_services(base_dir=tmp_path)
    assert is_terms_acknowledged(db) is False

    # First-launch startup gate requires checking the box before "Accept & Continue" enables
    first_launch = AboutDialog(paths=paths, db=db, require_acceptance=True)
    assert not first_launch.ack_checkbox.isChecked()
    assert first_launch.close_btn.isEnabled() is False
    assert first_launch.exit_btn is not None
    assert "Not yet accepted" in first_launch.ack_status_lbl.text()

    first_launch.ack_checkbox.setChecked(True)
    assert first_launch.close_btn.isEnabled() is True
    assert first_launch.ack_status_lbl.text().startswith("Accepted on ")
    first_launch._save_and_close()

    stored = db.get_setting(TERMS_ACK_SETTING_KEY)
    assert stored is not None
    assert is_terms_acknowledged(db) is True
    first_launch.close()

    # Subsequent Help -> About shows Accepted on YYYY-MM-DD and won't trigger startup gate again
    reopened = AboutDialog(paths=paths, db=db, require_acceptance=False)
    assert reopened.ack_checkbox.isChecked()
    assert reopened.close_btn.isEnabled() is True
    assert reopened.ack_status_lbl.text() == f"Accepted on {stored[:10]}"
    reopened.close()
