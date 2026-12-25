"""Bottom strip panel: horizontal scrollable FITS filmstrip with stretched thumbnails & badges."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QImage, QMouseEvent, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from skycull.core.models import FrameRecord
from skycull.ui.theme import PALETTE

ThumbSource = np.ndarray | Path | QPixmap


def _thumb_to_pixmap(
    source: ThumbSource,
    target_w: int = 142,
    target_h: int = 70,
) -> QPixmap:
    """Convert a uint8 ndarray, cached PNG path, or QPixmap into a smoothly scaled filmstrip pixmap."""
    if isinstance(source, QPixmap):
        pix = source
    elif isinstance(source, Path):
        pix = QPixmap(str(source))
    else:
        buf = np.ascontiguousarray(source, dtype=np.uint8)
        if buf.ndim < 2 or buf.size == 0:
            return QPixmap()
        h, w = buf.shape[:2]
        raw_bytes = buf.tobytes()
        qimg = QImage(raw_bytes, w, h, w, QImage.Format.Format_Grayscale8).copy()
        pix = QPixmap.fromImage(qimg)

    if pix.isNull():
        return QPixmap()
    return pix.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _fallback_thumb_label(frame: FrameRecord) -> str:
    """Display 'Object · Filter' when no stretched thumbnail is available yet."""
    obj = (frame.target_name or "").strip()
    flt = (frame.filter_name or "").strip()
    if obj and flt:
        return f"{obj} · {flt}"
    if obj:
        return obj
    if flt:
        return f"{frame.frame_type} · {flt}"
    return frame.frame_type or "FITS"


class FilmstripCard(QFrame):
    """Single clickable thumbnail/status card in the bottom FITS filmstrip."""

    clicked = Signal(int)

    def __init__(
        self,
        frame: FrameRecord,
        frame_id: int,
        thumbnail: ThumbSource | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.frame_id = frame_id
        self._frame = frame
        self.setProperty("role", "filmstripCard")
        self.setProperty("selected", False)
        self.setFixedSize(158, 128)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.thumb_lbl = QLabel()
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setFixedSize(144, 72)
        self.thumb_lbl.setWordWrap(True)
        self.thumb_lbl.setStyleSheet(
            "background-color: #0b0e13; border: 1px solid #263040; "
            "border-radius: 4px; color: #9aa7b8; font-family: Consolas, monospace; font-size: 8.5pt;"
        )
        self.set_thumbnail(thumbnail)

        # Subtle top-right overlay badge for elongated / trailed star frames
        self.elongated_badge = QLabel("Elongated", self.thumb_lbl)
        self.elongated_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.elongated_badge.setStyleSheet(
            "background-color: rgba(46, 34, 18, 225); color: #fde68a; "
            f"border: 1px solid {PALETTE['warn']}; border-radius: 6px; "
            "padding: 0px 4px; font-size: 6.8pt; font-weight: 700;"
        )
        self.elongated_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.elongated_badge.setFixedSize(62, 16)
        self.elongated_badge.move(79, 3)
        self.elongated_badge.setVisible(bool(frame.is_elongated))
        self.elongated_badge.raise_()

        short_name = frame.file_name or f"Frame #{frame_id}"
        if len(short_name) > 20:
            short_name = f"…{short_name[-19:]}"
        name_lbl = QLabel(short_name)
        name_lbl.setProperty("role", "mono")
        name_lbl.setToolTip(frame.file_path or frame.file_name)

        bottom_row = QHBoxLayout()
        stars_txt = f"★{frame.star_count}" if frame.star_count is not None else "—"
        meta_lbl = QLabel(stars_txt)
        meta_lbl.setProperty("role", "muted")

        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status(frame.status)

        bottom_row.addWidget(meta_lbl)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.badge)

        layout.addWidget(self.thumb_lbl)
        layout.addWidget(name_lbl)
        layout.addLayout(bottom_row)

    def set_thumbnail(self, thumbnail: ThumbSource | None) -> None:
        if thumbnail is not None:
            pix = _thumb_to_pixmap(thumbnail)
            if not pix.isNull():
                self.thumb_lbl.setText("")
                self.thumb_lbl.setPixmap(pix)
                return
        self.thumb_lbl.setPixmap(QPixmap())
        self.thumb_lbl.setText(_fallback_thumb_label(self._frame))

    def has_pixmap(self) -> bool:
        pix = self.thumb_lbl.pixmap()
        return pix is not None and not pix.isNull()

    def set_status(self, status: str) -> None:
        norm = status.upper()
        if norm == "ACCEPTED":
            text = "ACCEPT"
            bg, fg, border = PALETTE["accept_bg"], "#bbf7d0", PALETTE["accept"]
        elif norm == "REJECTED":
            text = "REJECT"
            bg, fg, border = PALETTE["reject_bg"], "#fecaca", PALETTE["reject"]
        else:
            text = "PEND"
            bg, fg, border = PALETTE["bg_input"], PALETTE["text_secondary"], PALETTE["border_strong"]
        self.badge.setText(text)
        self.badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 8px; padding: 1px 6px; font-size: 7.5pt; font-weight: 700;"
        )

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.frame_id)
        super().mousePressEvent(event)


class _HorizontalWheelScrollArea(QScrollArea):
    """QScrollArea that translates standard vertical mouse-wheel scrolling into smooth horizontal scrolling."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta_y = event.angleDelta().y()
        delta_x = event.angleDelta().x()
        hbar = self.horizontalScrollBar()
        if delta_y != 0:
            hbar.setValue(hbar.value() - delta_y)
            event.accept()
            return
        if delta_x != 0:
            hbar.setValue(hbar.value() - delta_x)
            event.accept()
            return
        super().wheelEvent(event)


class BottomFilmstripPanel(QWidget):
    """Horizontal scrollable filmstrip of loaded FITS frames synchronized with the inspector."""

    frame_selected = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._frames: list[FrameRecord] = []
        self._thumbnails: dict[int, ThumbSource] = {}
        self._cards: dict[int, FilmstripCard] = {}
        self._selected_id: int | None = None
        self._active_filter = "ALL"
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("FITS Filmstrip")
        title.setProperty("role", "sectionHeader")
        self.counts_lbl = QLabel("Total: 0  |  Accepted: 0  |  Rejected: 0")
        self.counts_lbl.setProperty("role", "muted")

        self.filter_all_btn = QPushButton("All")
        self.filter_acc_btn = QPushButton("Accepted")
        self.filter_rej_btn = QPushButton("Rejected")
        for btn, mode in (
            (self.filter_all_btn, "ALL"),
            (self.filter_acc_btn, "ACCEPTED"),
            (self.filter_rej_btn, "REJECTED"),
        ):
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, m=mode: self._set_filter(m))
        self.filter_all_btn.setChecked(True)

        header.addWidget(title)
        header.addSpacing(12)
        header.addWidget(self.counts_lbl)
        header.addStretch(1)
        header.addWidget(self.filter_all_btn)
        header.addWidget(self.filter_acc_btn)
        header.addWidget(self.filter_rej_btn)

        self.scroll_area = _HorizontalWheelScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setMinimumHeight(144)
        self.scroll_area.viewport().installEventFilter(self)

        self._strip_container = QWidget()
        self._strip_layout = QHBoxLayout(self._strip_container)
        self._strip_layout.setContentsMargins(4, 4, 4, 4)
        self._strip_layout.setSpacing(8)

        self._empty_lbl = QLabel(
            "No FITS/XISF frames loaded yet — select Origin folders or files in the left panel."
        )
        self._empty_lbl.setProperty("role", "muted")
        self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._strip_layout.addWidget(self._empty_lbl, 1)

        self.scroll_area.setWidget(self._strip_container)

        layout.addLayout(header)
        layout.addWidget(self.scroll_area)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.scroll_area.viewport() and event.type() == QEvent.Type.Wheel:
            self.scroll_area.wheelEvent(event)  # type: ignore[arg-type]
            return True
        return super().eventFilter(watched, event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.scroll_area.wheelEvent(event)

    def _set_filter(self, mode: str) -> None:
        self._active_filter = mode
        self.filter_all_btn.setChecked(mode == "ALL")
        self.filter_acc_btn.setChecked(mode == "ACCEPTED")
        self.filter_rej_btn.setChecked(mode == "REJECTED")
        self._rebuild_cards()

    def set_frames(
        self,
        frames: list[FrameRecord],
        thumbnails: Mapping[int, ThumbSource] | None = None,
    ) -> None:
        """Populate the filmstrip with the current session's frames and stretched thumbnails."""
        self._frames = list(frames)
        if thumbnails is not None:
            self._thumbnails = dict(thumbnails)
        accepted = sum(1 for f in self._frames if f.status == "ACCEPTED")
        rejected = sum(1 for f in self._frames if f.status == "REJECTED")
        self.counts_lbl.setText(
            f"Total: {len(self._frames)}  |  Accepted: {accepted}  |  Rejected: {rejected}"
        )
        self._rebuild_cards()

    def update_frame_thumbnail(self, frame_id: int, thumbnail: ThumbSource) -> None:
        """Attach or refresh a single frame's thumbnail without rebuilding the whole strip."""
        self._thumbnails[frame_id] = thumbnail
        card = self._cards.get(frame_id)
        if card is not None:
            card.set_thumbnail(thumbnail)

    def _clear_strip(self) -> None:
        self._cards.clear()
        while self._strip_layout.count():
            item = self._strip_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._empty_lbl:
                widget.deleteLater()

    def _rebuild_cards(self) -> None:
        self._clear_strip()
        visible = [
            (idx, frame)
            for idx, frame in enumerate(self._frames)
            if self._active_filter == "ALL" or frame.status == self._active_filter
        ]
        if not visible:
            self._empty_lbl.setVisible(True)
            self._strip_layout.addWidget(self._empty_lbl, 1)
            return

        self._empty_lbl.setVisible(False)
        for idx, frame in visible:
            fid = frame.id if frame.id is not None else idx
            card = FilmstripCard(frame, fid, thumbnail=self._thumbnails.get(fid))
            card.set_selected(fid == self._selected_id)
            card.clicked.connect(self._on_card_clicked)
            self._cards[fid] = card
            self._strip_layout.addWidget(card)
        self._strip_layout.addStretch(1)

    def _on_card_clicked(self, frame_id: int) -> None:
        self.select_frame(frame_id)
        self.frame_selected.emit(frame_id)

    def select_frame(self, frame_id: int | None) -> None:
        """Highlight the card matching ``frame_id`` without re-emitting selection."""
        self._selected_id = frame_id
        for fid, card in self._cards.items():
            card.set_selected(fid == frame_id)
