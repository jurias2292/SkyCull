"""Application bootstrap for SkyCull."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from skycull import APP_NAME, APP_VERSION
from skycull.db.database import Database
from skycull.ui.dialogs.about_dialog import (
    AboutDialog,
    is_startup_update_check_enabled,
    is_terms_acknowledged,
)
from skycull.ui.main_window import MainWindow
from skycull.ui.theme import get_stylesheet
from skycull.utils.logging_setup import configure_logging
from skycull.utils.paths import AppPaths, get_asset_path, resolve_app_paths
from skycull.utils.presets import ThresholdPresetStore
from skycull.utils.profiles import ProfileStore


def bootstrap_services(base_dir: Path | None = None) -> tuple[AppPaths, Database, ProfileStore]:
    """Initialize portable ./data/ directories, logging, SQLite DB migrations, profiles, and presets."""
    paths = resolve_app_paths(base_dir=base_dir, create=True)
    logger = configure_logging(paths.log_file)
    db = Database(paths.db_path)
    schema_version = db.initialize()
    profile_store = ProfileStore(paths.profiles_dir)
    profile_store.ensure_default_profile()
    preset_store = ThresholdPresetStore(paths.presets_dir)
    preset_store.ensure_default_presets()
    logger.info(
        "Bootstrapped %s v%s (data=%s, schema=v%d)",
        APP_NAME,
        APP_VERSION,
        paths.data_dir,
        schema_version,
    )
    return paths, db, profile_store


def _parse_cli_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=APP_NAME, add_help=False)
    parser.add_argument(
        "--smoke-test",
        dest="smoke_test_path",
        default=None,
        help="Optional non-interactive verification path (FITS file or folder) for packaged builds.",
    )
    parser.add_argument(
        "--smoke-base-dir",
        dest="smoke_base_dir",
        default=None,
        help="Optional isolated base directory for --smoke-test so real ./data/ is left untouched.",
    )
    args, _unknown = parser.parse_known_args(argv[1:])
    return args


def load_app_icon() -> QIcon:
    """Load the bundled Cygnus SkyCull icon from assets/ (preferring multi-size .ico)."""
    for filename in ("skycull_icon.ico", "skycull_icon.png"):
        candidate = get_asset_path(filename)
        if candidate.is_file():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    return QIcon()


def _set_windows_app_user_model_id() -> None:
    """Ensure Windows 11 taskbar groups SkyCull under its own Cygnus icon."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"SkyCull.{APP_NAME}.{APP_VERSION}"
            )
        except Exception:
            pass


def run(argv: list[str] | None = None) -> int:
    """Create the QApplication, apply dark QSS styling, initialize ./data/skycull.db, and run."""
    raw_argv = argv if argv is not None else sys.argv
    cli_args = _parse_cli_args(raw_argv)

    _set_windows_app_user_model_id()
    app = QApplication(raw_argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    app.setStyleSheet(get_stylesheet())

    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    base_override = Path(cli_args.smoke_base_dir) if cli_args.smoke_base_dir else None
    paths, db, profile_store = bootstrap_services(base_dir=base_override)
    preset_store = ThresholdPresetStore(paths.presets_dir)
    window = MainWindow(
        paths=paths,
        db=db,
        profile_store=profile_store,
        preset_store=preset_store,
    )
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)

    if cli_args.smoke_test_path:
        from skycull.ui.panels.center_inspector import HAS_PYQTGRAPH

        window.suppress_completion_dialogs = True
        window.right_panel.suppress_completion_dialogs = True
        target = Path(cli_args.smoke_test_path)
        window.show()
        app.processEvents()
        if target.exists():
            loop = QEventLoop()
            window.start_analysis([target])
            if window._worker is not None:
                window._worker.finished.connect(loop.quit)
                QTimer.singleShot(60_000, loop.quit)
                loop.exec()
        app.processEvents()

        has_live_plot = (
            HAS_PYQTGRAPH and window.center_panel.scatter_plot._plot_widget is not None
        )
        has_filmstrip_thumbs = (
            bool(window.filmstrip_panel._cards)
            and all(card.has_pixmap() for card in window.filmstrip_panel._cards.values())
        ) if target.exists() else True

        window.close()
        app.processEvents()
        if not paths.db_path.is_file():
            return 1
        if not has_live_plot:
            return 2
        if not has_filmstrip_thumbs:
            return 3
        if app_icon.isNull():
            return 4
        return 0

    if not is_terms_acknowledged(db):
        disclaimer = AboutDialog(
            paths=paths,
            db=db,
            require_acceptance=True,
        )
        if not app_icon.isNull():
            disclaimer.setWindowIcon(app_icon)
        if disclaimer.exec() != AboutDialog.DialogCode.Accepted:
            return 0

    window.show()
    if is_startup_update_check_enabled(db):
        QTimer.singleShot(1500, lambda: window.check_for_updates_async(silent_if_current=True))
    return app.exec()
