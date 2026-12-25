"""Dedicated Session Goals & Progress window with per-filter horizontal progress bar chart."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from skycull.core.models import FrameRecord, SessionRecord
from skycull.db.database import Database
from skycull.ui.theme import PALETTE

_FILTER_COLORS: dict[str, str] = {
    "HA": "#f43f5e",
    "H-ALPHA": "#f43f5e",
    "OIII": "#06b6d4",
    "O3": "#06b6d4",
    "SII": "#f59e0b",
    "S2": "#f59e0b",
    "LP": "#38bdf8",
    "L": "#cbd5e1",
    "LUM": "#cbd5e1",
    "R": "#ef4444",
    "RED": "#ef4444",
    "G": "#22c55e",
    "GREEN": "#22c55e",
    "B": "#3b82f6",
    "BLUE": "#3b82f6",
}


def _color_for_filter(filter_name: str) -> QColor:
    key = filter_name.strip().upper()
    if key in _FILTER_COLORS:
        return QColor(_FILTER_COLORS[key])
    for prefix, hex_color in _FILTER_COLORS.items():
        if key.startswith(prefix):
            return QColor(hex_color)
    return QColor("#38bdf8")


@dataclass(slots=True)
class FilterGoalProgress:
    """Computed acquired vs. goal progress for a single filter in the active session."""

    filter_name: str
    acquired_frames: int
    acquired_hours: float
    avg_exposure_s: float
    goal_frames: int
    goal_hours: float


class FilterGoalsChartWidget(QWidget):
    """Custom dark-mode horizontal bar chart showing solid acquired + lighter remaining extension."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[FilterGoalProgress] = []
        self._unit_mode: str = "FRAMES"
        self.setMinimumHeight(180)

    def set_data(self, items: list[FilterGoalProgress], unit_mode: str) -> None:
        self._items = list(items)
        self._unit_mode = unit_mode.upper()
        row_h = 46
        self.setMinimumHeight(max(160, 48 + len(self._items) * row_h))
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.fillRect(rect, QColor("#0b0e13"))
        painter.setPen(QPen(QColor(PALETTE["border"]), 1))
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 6, 6)

        if not self._items:
            painter.setPen(QColor(PALETTE["text_secondary"]))
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter,
                "No light frames loaded in the active session yet.",
            )
            return

        left_margin = 92
        right_margin = 210
        top_margin = 24
        bar_area_w = max(80, rect.width() - left_margin - right_margin)
        row_h = 44
        bar_h = 22

        # Compute shared horizontal scale so bar lengths are directly comparable across filters
        max_val = 1.0
        for item in self._items:
            if self._unit_mode == "HOURS":
                max_val = max(max_val, item.acquired_hours, item.goal_hours)
            else:
                max_val = max(max_val, float(item.acquired_frames), float(item.goal_frames))

        label_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        mono_font = QFont("Consolas", 9)

        for idx, item in enumerate(self._items):
            y_top = top_margin + idx * row_h
            bar_y = y_top + (row_h - bar_h) // 2

            acquired = item.acquired_hours if self._unit_mode == "HOURS" else float(item.acquired_frames)
            goal = item.goal_hours if self._unit_mode == "HOURS" else float(item.goal_frames)
            remaining = max(0.0, goal - acquired)
            pct = (acquired / goal * 100.0) if goal > 0 else 100.0

            base_color = _color_for_filter(item.filter_name)
            solid_color = QColor("#22c55e") if acquired >= goal and goal > 0 else base_color
            rem_color = QColor(base_color)
            rem_color.setAlpha(68)

            # Filter label on the left
            painter.setFont(label_font)
            painter.setPen(QColor(PALETTE["text_primary"]))
            painter.drawText(
                QRectF(10, bar_y, left_margin - 18, bar_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                item.filter_name,
            )

            # Subtle full track
            track_rect = QRectF(left_margin, bar_y, bar_area_w, bar_h)
            track_path = QPainterPath()
            track_path.addRoundedRect(track_rect, 5, 5)
            painter.fillPath(track_path, QColor("#171c24"))

            # Lighter-colored total goal extension bar (represents acquired + remaining)
            total_span = max(acquired, goal)
            goal_w = (total_span / max_val) * bar_area_w
            if goal_w > 1.0:
                rem_rect = QRectF(left_margin, bar_y, goal_w, bar_h)
                rem_path = QPainterPath()
                rem_path.addRoundedRect(rem_rect, 5, 5)
                painter.fillPath(rem_path, rem_color)
                border_col = QColor(base_color)
                border_col.setAlpha(140)
                painter.setPen(QPen(border_col, 1))
                painter.drawPath(rem_path)

            # Solid acquired bar
            acq_w = (acquired / max_val) * bar_area_w
            if acq_w > 1.0:
                acq_rect = QRectF(left_margin, bar_y, acq_w, bar_h)
                acq_path = QPainterPath()
                acq_path.addRoundedRect(acq_rect, 5, 5)
                painter.fillPath(acq_path, solid_color)

            # Right-side progress text
            painter.setFont(mono_font)
            painter.setPen(QColor(PALETTE["text_primary"]))
            if self._unit_mode == "HOURS":
                if remaining > 0.005:
                    summary = f"{acquired:.2f}h / {goal:.2f}h ({pct:.0f}% · {remaining:.2f}h left)"
                else:
                    summary = f"{acquired:.2f}h / {goal:.2f}h ({pct:.0f}% · Goal met)"
            else:
                rem_i = int(round(remaining))
                if rem_i > 0:
                    summary = f"{int(acquired)} / {int(goal)} ({pct:.0f}% · {rem_i} left)"
                else:
                    summary = f"{int(acquired)} / {int(goal)} ({pct:.0f}% · Goal met)"

            painter.drawText(
                QRectF(left_margin + bar_area_w + 10, bar_y, right_margin - 16, bar_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                summary,
            )


class SessionGoalsDialog(QDialog):
    """Dedicated Session Goals & Progress window with editable per-filter goals persisted in SQLite."""

    def __init__(
        self,
        db: Database,
        session: SessionRecord | None,
        frames: list[FrameRecord],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._session = session
        self._frames = list(frames)
        self._items: list[FilterGoalProgress] = []
        self._unit_mode = "FRAMES"
        self._goal_widgets: dict[str, QSpinBox | QDoubleSpinBox] = {}

        session_title = session.name if session is not None else "Current Session"
        self.setWindowTitle(f"Session Goals & Progress — {session_title}")
        self.resize(780, 520)
        self._build_items()
        self._build_ui(session_title)
        self._populate_table_and_chart()

    def _build_items(self) -> None:
        saved_goals = (
            self._db.list_session_goals(self._session.id)
            if (self._session is not None and self._session.id is not None)
            else {}
        )

        # Pick initial unit mode from saved goals if any exist
        for g in saved_goals.values():
            if g.get("goal_unit") in ("FRAMES", "HOURS"):
                self._unit_mode = str(g["goal_unit"])
                break

        by_filter: dict[str, list[FrameRecord]] = defaultdict(list)
        for frame in self._frames:
            if frame.frame_type not in ("LIGHT", "UNKNOWN"):
                continue
            flt = (frame.filter_name or "").strip() or "NoFilter"
            by_filter[flt].append(frame)

        # Also include any filters that already have saved goals even if not currently loaded
        for flt in saved_goals:
            by_filter.setdefault(flt, [])

        self._items = []
        for flt in sorted(by_filter.keys()):
            grp = by_filter[flt]
            accepted = [f for f in grp if f.status == "ACCEPTED"]
            total_s = sum(float(f.exposure_s or 0.0) for f in accepted)
            exps = [float(f.exposure_s) for f in grp if f.exposure_s is not None and f.exposure_s > 0]
            avg_exp = (sum(exps) / len(exps)) if exps else 60.0

            saved = saved_goals.get(flt)
            if saved is not None:
                goal_frames = int(saved["goal_frames"])
                goal_hours = float(saved["goal_hours"])
            else:
                # Sensible starter goal: round up above current accepted frames
                default_frames = max(60, ((len(accepted) // 50) + 1) * 50) if accepted else 60
                goal_frames = default_frames
                goal_hours = round(max(1.0, (default_frames * avg_exp) / 3600.0), 2)

            self._items.append(
                FilterGoalProgress(
                    filter_name=flt,
                    acquired_frames=len(accepted),
                    acquired_hours=total_s / 3600.0,
                    avg_exposure_s=avg_exp,
                    goal_frames=goal_frames,
                    goal_hours=goal_hours,
                )
            )

    def _build_ui(self, session_title: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_lbl = QLabel(f"Session Goals — {session_title}")
        title_lbl.setProperty("role", "sectionHeader")
        subtitle = QLabel(
            "Solid bar = accepted frames/hours acquired · Lighter extension = remaining to reach your goal. "
            "Goals are saved persistently in ./data/skycull.db."
        )
        subtitle.setProperty("role", "muted")
        subtitle.setWordWrap(True)
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle)

        unit_row = QHBoxLayout()
        self.frames_radio = QRadioButton("Frames")
        self.hours_radio = QRadioButton("Hours")
        self._unit_group = QButtonGroup(self)
        self._unit_group.addButton(self.frames_radio)
        self._unit_group.addButton(self.hours_radio)
        self.frames_radio.setChecked(self._unit_mode == "FRAMES")
        self.hours_radio.setChecked(self._unit_mode == "HOURS")
        self.frames_radio.toggled.connect(self._on_unit_toggled)
        unit_row.addWidget(QLabel("Goal Unit:"))
        unit_row.addWidget(self.frames_radio)
        unit_row.addWidget(self.hours_radio)

        header_row.addLayout(title_col, 1)
        header_row.addLayout(unit_row)

        self.chart_widget = FilterGoalsChartWidget()

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Filter", "Accepted Frames", "Accepted Hours", "Goal", "Remaining", "Progress"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.status_lbl = QLabel("")
        self.status_lbl.setProperty("role", "muted")

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.status_lbl, 1)
        self.save_btn = QPushButton("Save Goals")
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.clicked.connect(self.save_goals)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(close_btn)

        layout.addLayout(header_row)
        layout.addWidget(self.chart_widget, 2)
        layout.addWidget(self.table, 2)
        layout.addLayout(btn_row)

    def _on_unit_toggled(self) -> None:
        self._unit_mode = "FRAMES" if self.frames_radio.isChecked() else "HOURS"
        self._populate_table_and_chart()
        self.save_goals(silent=True)

    def _populate_table_and_chart(self) -> None:
        self._goal_widgets.clear()
        self.table.setRowCount(len(self._items))
        self.table.setHorizontalHeaderItem(
            3, QTableWidgetItem("Goal (Frames)" if self._unit_mode == "FRAMES" else "Goal (Hours)")
        )

        for row, item in enumerate(self._items):
            self.table.setItem(row, 0, QTableWidgetItem(item.filter_name))
            self.table.setItem(row, 1, QTableWidgetItem(str(item.acquired_frames)))
            self.table.setItem(row, 2, QTableWidgetItem(f"{item.acquired_hours:.2f} h"))

            if self._unit_mode == "FRAMES":
                spin = QSpinBox()
                spin.setRange(1, 100000)
                spin.setSingleStep(10)
                spin.setValue(item.goal_frames)
                spin.valueChanged.connect(
                    lambda val, r=row: self._on_goal_frames_changed(r, val)
                )
                self.table.setCellWidget(row, 3, spin)
                self._goal_widgets[item.filter_name] = spin
            else:
                dspin = QDoubleSpinBox()
                dspin.setRange(0.1, 500.0)
                dspin.setDecimals(2)
                dspin.setSingleStep(0.5)
                dspin.setValue(item.goal_hours)
                dspin.valueChanged.connect(
                    lambda val, r=row: self._on_goal_hours_changed(r, val)
                )
                self.table.setCellWidget(row, 3, dspin)
                self._goal_widgets[item.filter_name] = dspin

            self._update_row_progress(row)

        self.chart_widget.set_data(self._items, self._unit_mode)
        total_acc_h = sum(i.acquired_hours for i in self._items)
        total_acc_f = sum(i.acquired_frames for i in self._items)
        self.status_lbl.setText(
            f"{len(self._items)} filter(s) · {total_acc_f} accepted light(s) ({total_acc_h:.2f}h total)"
        )

    def _update_row_progress(self, row: int) -> None:
        item = self._items[row]
        if self._unit_mode == "FRAMES":
            rem = max(0, item.goal_frames - item.acquired_frames)
            pct = (item.acquired_frames / item.goal_frames * 100.0) if item.goal_frames > 0 else 100.0
            rem_txt = f"{rem} frames" if rem > 0 else "Goal met!"
        else:
            rem_h = max(0.0, item.goal_hours - item.acquired_hours)
            pct = (item.acquired_hours / item.goal_hours * 100.0) if item.goal_hours > 0 else 100.0
            rem_txt = f"{rem_h:.2f} h" if rem_h > 0.005 else "Goal met!"
        self.table.setItem(row, 4, QTableWidgetItem(rem_txt))
        self.table.setItem(row, 5, QTableWidgetItem(f"{pct:.1f}%"))

    def _on_goal_frames_changed(self, row: int, val: int) -> None:
        item = self._items[row]
        item.goal_frames = int(val)
        item.goal_hours = round(max(0.1, (item.goal_frames * item.avg_exposure_s) / 3600.0), 2)
        self._update_row_progress(row)
        self.chart_widget.set_data(self._items, self._unit_mode)
        self.save_goals(silent=True)

    def _on_goal_hours_changed(self, row: int, val: float) -> None:
        item = self._items[row]
        item.goal_hours = float(val)
        item.goal_frames = max(1, int(round((item.goal_hours * 3600.0) / max(item.avg_exposure_s, 1.0))))
        self._update_row_progress(row)
        self.chart_widget.set_data(self._items, self._unit_mode)
        self.save_goals(silent=True)

    def save_goals(self, silent: bool = False) -> bool:
        """Persist all filter goals to session_goals in ./data/skycull.db."""
        if self._session is None or self._session.id is None:
            if not silent:
                self.status_lbl.setText("Load or scan a session first to persist goals to SQLite.")
            return False
        for item in self._items:
            self._db.upsert_session_goal(
                session_id=self._session.id,
                filter_name=item.filter_name,
                goal_frames=item.goal_frames,
                goal_hours=item.goal_hours,
                goal_unit=self._unit_mode,
            )
        if not silent:
            self.status_lbl.setText(f"Saved {len(self._items)} filter goal(s) to ./data/skycull.db.")
        return True
