"""Lightweight offline About & Terms/Backup Disclaimer dialog."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from skycull import APP_NAME, APP_TAGLINE, APP_VERSION
from skycull.db.database import Database
from skycull.utils.paths import AppPaths

TERMS_ACK_SETTING_KEY = "terms_acknowledged_at"


class AboutDialog(QDialog):
    """Offline About dialog with data-safety & backup responsibility disclaimer."""

    def __init__(
        self,
        paths: AppPaths,
        db: Database,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._paths = paths
        self._db = db
        self.setWindowTitle(f"About {APP_NAME}")
        self.setMinimumWidth(480)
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
            "Runtime Mode: 100% Offline — no telemetry or network access required."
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
        self.ack_checkbox.toggled.connect(self._update_ack_status_label)

        self.ack_status_lbl = QLabel()
        self._update_ack_status_label(bool(acknowledged_at))

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.ack_status_lbl)
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "primary")
        close_btn.clicked.connect(self._save_and_close)
        btn_row.addWidget(close_btn)

        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(info)
        layout.addWidget(disclaimer_box)
        layout.addWidget(self.ack_checkbox)
        layout.addLayout(btn_row)

    @staticmethod
    def _extract_date_str(raw_stamp: str | None) -> str:
        if not raw_stamp:
            return datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return str(raw_stamp).strip()[:10]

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
        if self.ack_checkbox.isChecked() and not self._db.get_setting(TERMS_ACK_SETTING_KEY):
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._db.set_setting(TERMS_ACK_SETTING_KEY, stamp)
            self._stored_ack_at = stamp
        self.accept()
