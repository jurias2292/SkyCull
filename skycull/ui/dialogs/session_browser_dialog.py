"""Lightweight dialog to browse, reload, and delete saved sessions from ./data/skycull.db."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from skycull.core.worker import delete_session_thumbnail_cache
from skycull.db.database import Database


class SessionBrowserDialog(QDialog):
    """Browse saved multi-night sessions in SQLite and reload them without re-running SEP."""

    def __init__(
        self,
        db: Database,
        cache_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.selected_session_id: int | None = None
        self._sessions: list[dict[str, object]] = []

        self.setWindowTitle("Saved Sessions — ./data/skycull.db")
        self.resize(940, 460)
        self.setModal(True)
        self._build_ui()
        self.refresh_sessions()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QLabel("Saved Multi-Night Sessions")
        header.setProperty("role", "sectionHeader")
        subtitle = QLabel(
            "Reload any saved session directly from SQLite into the inspector, scatter plot, "
            "and filmstrip without re-running SEP."
        )
        subtitle.setProperty("role", "muted")
        subtitle.setWordWrap(True)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            [
                "Session",
                "Target",
                "Nights",
                "Lights (Acc / Rej)",
                "Cal (F/D/B)",
                "Profile",
                "Created",
                "Updated",
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemDoubleClicked.connect(lambda _item: self._load_selected())
        self.table.itemSelectionChanged.connect(self._update_button_state)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 8):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)

        self.status_lbl = QLabel("")
        self.status_lbl.setProperty("role", "muted")

        btn_row = QHBoxLayout()
        self.delete_btn = QPushButton("Delete Session")
        self.delete_btn.setProperty("variant", "reject")
        self.delete_btn.clicked.connect(self._delete_selected)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_sessions)

        self.load_btn = QPushButton("Load Session")
        self.load_btn.setProperty("variant", "primary")
        self.load_btn.clicked.connect(self._load_selected)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)

        btn_row.addWidget(self.delete_btn)
        btn_row.addWidget(self.refresh_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(self.load_btn)

        layout.addWidget(header)
        layout.addWidget(subtitle)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.status_lbl)
        layout.addLayout(btn_row)

    @staticmethod
    def _format_local_timestamp(raw_iso: str) -> str:
        text = str(raw_iso or "").strip()
        if not text:
            return "—"
        try:
            iso = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is not None:
                dt = dt.astimezone()
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return text.replace("T", " ").rstrip("Z")[:16]

    def refresh_sessions(self) -> None:
        self._sessions = self._db.list_session_summaries()
        self.table.setRowCount(len(self._sessions))
        for row, info in enumerate(self._sessions):
            session_id = int(info["id"])  # type: ignore[arg-type]
            nights = info["obs_nights"]
            if isinstance(nights, list) and nights:
                nights_txt = nights[0] if len(nights) == 1 else f"{nights[0]}..{nights[-1]} ({len(nights)})"
            else:
                nights_txt = "—"

            acc = int(info["accepted_lights"])  # type: ignore[arg-type]
            rej = int(info["rejected_lights"])  # type: ignore[arg-type]
            flats = int(info["flat_count"])  # type: ignore[arg-type]
            darks = int(info.get("dark_count", 0))  # type: ignore[arg-type]
            biases = int(info.get("bias_count", 0))  # type: ignore[arg-type]
            created = self._format_local_timestamp(str(info.get("created_at", "")))
            updated = self._format_local_timestamp(str(info.get("updated_at", "")))

            values = [
                str(info["name"]),
                str(info["target_name"] or "—"),
                nights_txt,
                f"{acc + rej} ({acc} / {rej})",
                f"{flats}/{darks}/{biases}",
                str(info["equipment_profile"] or "—"),
                created,
                updated,
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, session_id)
                self.table.setItem(row, col, item)

        self.status_lbl.setText(f"{len(self._sessions)} saved session(s) in {self._db.db_path.name}.")
        if self._sessions:
            self.table.selectRow(0)
        self._update_button_state()

    def _current_session_info(self) -> dict[str, object] | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._sessions):
            return self._sessions[row]
        return None

    def _update_button_state(self) -> None:
        has_sel = self._current_session_info() is not None
        self.load_btn.setEnabled(has_sel)
        self.delete_btn.setEnabled(has_sel)

    def _load_selected(self) -> None:
        info = self._current_session_info()
        if info is None:
            return
        self.selected_session_id = int(info["id"])  # type: ignore[arg-type]
        self.accept()

    def delete_session_by_id(self, session_id: int) -> bool:
        """Delete a session cleanly from SQLite (and its cached thumbnails) and refresh the table."""
        deleted = self._db.delete_session(session_id)
        if deleted:
            if self._cache_dir is not None:
                delete_session_thumbnail_cache(self._cache_dir, session_id)
            self.refresh_sessions()
        return deleted

    def _delete_selected(self) -> None:
        info = self._current_session_info()
        if info is None:
            return
        sid = int(info["id"])  # type: ignore[arg-type]
        name = str(info["name"])
        reply = QMessageBox.warning(
            self,
            "Delete Saved Session",
            f"Remove session '{name}' from ./data/skycull.db?\n\n"
            "This deletes only the saved database metrics — your raw FITS files on disk are never touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.delete_session_by_id(sid)
