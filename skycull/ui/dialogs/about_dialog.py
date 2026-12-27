"""Lightweight offline About, Disclaimer, and privacy-safe one-way Update Checker dialog."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from skycull import APP_NAME, APP_TAGLINE, APP_VERSION
from skycull.db.database import Database
from skycull.utils.paths import AppPaths
from skycull.utils.updater import (
    AUTO_UPDATE_SETTING_KEY,
    UpdateCheckResult,
    UpdateCheckWorker,
)

TERMS_ACK_SETTING_KEY = "terms_acknowledged_at"


def is_terms_acknowledged(db: Database) -> bool:
    """Return True if the user has already accepted SkyCull's backup/safety disclaimer."""
    return bool((db.get_setting(TERMS_ACK_SETTING_KEY) or "").strip())


def is_startup_update_check_enabled(db: Database) -> bool:
    """Return True only if the user explicitly enabled optional startup update checks."""
    return (db.get_setting(AUTO_UPDATE_SETTING_KEY) or "").strip() == "1"


def show_update_available_dialog(
    result: UpdateCheckResult,
    parent: QWidget | None = None,
) -> bool:
    """Show a simple dialog offering to open ``result.download_url`` in the default browser."""
    box = QMessageBox(parent)
    box.setWindowTitle(f"{APP_NAME} Update Available")
    box.setIcon(QMessageBox.Icon.Information)
    date_part = f" ({result.release_date})" if result.release_date else ""
    notes_part = f"\n\nWhat's new:\n{result.notes}" if result.notes else ""
    box.setText(
        f"A newer version of {APP_NAME} is available: v{result.latest_version}{date_part}\n"
        f"You are currently running v{result.current_version}.{notes_part}"
    )
    open_btn = box.addButton("Open Download Page", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is open_btn and result.download_url:
        return QDesktopServices.openUrl(QUrl(result.download_url))
    return False


class AboutDialog(QDialog):
    """Offline About dialog with backup disclaimer and optional one-way GitHub update check.

    When ``require_acceptance=True`` (used automatically on first launch before the
    disclaimer has been accepted), the user must check the acknowledgment box and
    click ``Accept & Continue`` to proceed, or click ``Exit`` to close without launching.
    """

    def __init__(
        self,
        paths: AppPaths,
        db: Database,
        require_acceptance: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._paths = paths
        self._db = db
        self._require_acceptance = require_acceptance
        self._update_worker: UpdateCheckWorker | None = None
        self.suppress_update_dialogs: bool = False
        self.last_update_feedback: str = ""
        self.setWindowTitle(
            f"Welcome to {APP_NAME} — Disclaimer & Terms"
            if require_acceptance
            else f"About {APP_NAME} & Updates"
        )
        self.setMinimumWidth(520)
        self.setModal(True)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel(f"{APP_NAME} v{APP_VERSION}")
        title.setStyleSheet("font-size: 14pt; font-weight: 700; color: #38bdf8;")
        subtitle = QLabel(APP_TAGLINE)
        subtitle.setProperty("role", "muted")

        info = QLabel(
            f"Portable Data Directory: {self._paths.data_dir}\n"
            f"SQLite Database: {self._paths.db_path.name} "
            f"(Schema v{self._db.get_schema_version()})\n"
            "Runtime Mode: 100% Offline core — zero telemetry or tracking."
        )
        info.setProperty("role", "mono")
        info.setWordWrap(True)

        disclaimer_box = QFrame()
        disclaimer_box.setProperty("role", "metricCard")
        box_layout = QVBoxLayout(disclaimer_box)
        box_layout.setContentsMargins(12, 10, 12, 10)
        box_layout.setSpacing(6)

        hdr = QLabel("Disclaimer & File Safety Terms")
        hdr.setProperty("role", "sectionHeader")
        body = QLabel(
            "SkyCull defaults to non-destructive Copy operations and never deletes original "
            "raw FITS files automatically. However, batch renaming and organizing/moving files "
            "modify filesystem state when Move mode is chosen.\n\n"
            "By using SkyCull, you acknowledge that you are solely responsible for maintaining "
            "and verifying backups of your astrophotography data before copying, moving, or "
            "renaming any files."
        )
        body.setWordWrap(True)
        box_layout.addWidget(hdr)
        box_layout.addWidget(body)

        acknowledged_at = self._db.get_setting(TERMS_ACK_SETTING_KEY)
        self._stored_ack_at = acknowledged_at
        self.ack_checkbox = QCheckBox(
            "I understand and accept responsibility for verifying backups before moving or renaming files."
        )
        self.ack_checkbox.setChecked(bool(acknowledged_at))
        self.ack_checkbox.toggled.connect(self._on_ack_toggled)

        self.ack_status_lbl = QLabel()

        # Privacy-safe one-way GitHub update checker (shown in Settings/About, hidden on first-launch gate)
        updates_box = QFrame()
        updates_box.setProperty("role", "metricCard")
        upd_layout = QVBoxLayout(updates_box)
        upd_layout.setContentsMargins(12, 10, 12, 10)
        upd_layout.setSpacing(6)

        upd_row = QHBoxLayout()
        upd_hdr = QLabel("Updates (One-Way, Privacy-Safe)")
        upd_hdr.setProperty("role", "sectionHeader")
        self.check_updates_btn = QPushButton("Check for Updates")
        self.check_updates_btn.setToolTip(
            "Fetches version.json from GitHub and compares versions locally. "
            "Sends zero user/system data and fails silently when offline."
        )
        self.check_updates_btn.clicked.connect(self.check_for_updates_now)
        upd_row.addWidget(upd_hdr, 1)
        upd_row.addWidget(self.check_updates_btn)

        self.update_status_lbl = QLabel(
            f"Current version: v{APP_VERSION} · Fetches only GitHub version.json on request."
        )
        self.update_status_lbl.setProperty("role", "muted")
        self.update_status_lbl.setWordWrap(True)

        self.startup_update_chk = QCheckBox(
            "Check for updates on startup (optional, fails silently offline)"
        )
        self.startup_update_chk.setChecked(is_startup_update_check_enabled(self._db))
        self.startup_update_chk.toggled.connect(self._on_startup_update_toggled)

        upd_layout.addLayout(upd_row)
        upd_layout.addWidget(self.update_status_lbl)
        upd_layout.addWidget(self.startup_update_chk)
        updates_box.setVisible(not self._require_acceptance)

        credits_lbl = QLabel(
            "Open-Source Libraries: Built with Python (PSF), PySide6 / Qt (LGPL v3), "
            "SEP (LGPL v3 / BSD), Astropy (BSD-3-Clause), NumPy (BSD-3-Clause), "
            "and pyqtgraph (MIT). See THIRD_PARTY_LICENSES.md for details."
        )
        credits_lbl.setProperty("role", "muted")
        credits_lbl.setWordWrap(True)
        credits_lbl.setVisible(not self._require_acceptance)
        self.credits_lbl = credits_lbl

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.ack_status_lbl)
        btn_row.addStretch(1)

        if self._require_acceptance:
            self.exit_btn = QPushButton("Exit")
            self.exit_btn.clicked.connect(self.reject)
            self.close_btn = QPushButton("Accept && Continue")
            self.close_btn.setProperty("variant", "primary")
            self.close_btn.setEnabled(bool(acknowledged_at))
            self.close_btn.clicked.connect(self._save_and_close)
            btn_row.addWidget(self.exit_btn)
            btn_row.addWidget(self.close_btn)
        else:
            self.exit_btn = None
            self.close_btn = QPushButton("Close")
            self.close_btn.setProperty("variant", "primary")
            self.close_btn.clicked.connect(self._save_and_close)
            btn_row.addWidget(self.close_btn)

        self._update_ack_status_label(bool(acknowledged_at))

        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(info)
        layout.addWidget(disclaimer_box)
        layout.addWidget(self.ack_checkbox)
        layout.addWidget(updates_box)
        layout.addWidget(self.credits_lbl)
        layout.addLayout(btn_row)

    def _on_startup_update_toggled(self, checked: bool) -> None:
        self._db.set_setting(AUTO_UPDATE_SETTING_KEY, "1" if checked else "0")

    def check_for_updates_now(self) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self.check_updates_btn.setEnabled(False)
        self.update_status_lbl.setText("Checking GitHub for the latest SkyCull release...")
        worker = UpdateCheckWorker(current_version=APP_VERSION, parent=self)
        worker.check_finished.connect(self._on_update_check_finished)
        worker.finished.connect(self._on_update_worker_done)
        self._update_worker = worker
        worker.start()

    def _on_update_check_finished(self, result: UpdateCheckResult) -> None:
        self.check_updates_btn.setEnabled(True)
        if result.status == "update_available":
            msg = (
                f"Update available: v{result.latest_version} "
                f"(released {result.release_date or 'recently'})."
            )
            self.last_update_feedback = msg
            self.update_status_lbl.setText(msg)
            if not self.suppress_update_dialogs:
                show_update_available_dialog(result, parent=self)
        elif result.status == "up_to_date":
            msg = f"You're up to date (v{result.current_version} is the latest version)."
            self.last_update_feedback = msg
            self.update_status_lbl.setText(msg)
            if not self.suppress_update_dialogs:
                QMessageBox.information(self, "Up to Date", msg)
        else:
            msg = (
                "Could not reach GitHub right now to check for updates. "
                "Please check your internet connection and try again later."
            )
            self.last_update_feedback = msg
            self.update_status_lbl.setText(msg)
            if not self.suppress_update_dialogs:
                QMessageBox.information(self, "Unable to Check for Updates", msg)

    def _on_update_worker_done(self) -> None:
        if self._update_worker is not None:
            self._update_worker.deleteLater()
            self._update_worker = None

    @staticmethod
    def _extract_date_str(raw_stamp: str | None) -> str:
        if not raw_stamp:
            return datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return str(raw_stamp).strip()[:10]

    def _on_ack_toggled(self, checked: bool) -> None:
        self._update_ack_status_label(checked)
        if self._require_acceptance:
            self.close_btn.setEnabled(checked or bool(self._stored_ack_at))

    def _update_ack_status_label(self, checked: bool) -> None:
        if self._stored_ack_at or checked:
            date_str = self._extract_date_str(self._stored_ack_at)
            self.ack_status_lbl.setText(f"Accepted on {date_str}")
            self.ack_status_lbl.setStyleSheet(
                "color: #bbf7d0; background-color: #132a1d; border: 1px solid #22c55e; "
                "border-radius: 4px; padding: 2px 8px; font-weight: 600;"
            )
        else:
            self.ack_status_lbl.setText("Not yet accepted")
            self.ack_status_lbl.setStyleSheet("")
            self.ack_status_lbl.setProperty("role", "muted")
            self.ack_status_lbl.style().unpolish(self.ack_status_lbl)
            self.ack_status_lbl.style().polish(self.ack_status_lbl)

    def _save_and_close(self) -> None:
        if self._require_acceptance and not self.ack_checkbox.isChecked():
            return
        if self.ack_checkbox.isChecked() and not self._db.get_setting(TERMS_ACK_SETTING_KEY):
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._db.set_setting(TERMS_ACK_SETTING_KEY, stamp)
            self._stored_ack_at = stamp
        self.accept()

    def closeEvent(self, event) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            self._update_worker.wait(1000)
        super().closeEvent(event)
