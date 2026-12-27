"""Bottom strip panel: Step 3 Review filmstrip carousel with stretched thumbnails & rejection banners."""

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


def _classify_reject_reason(reason: str, frame: FrameRecord) -> tuple[int, str]:
    """Map a raw metric rejection string to ``(priority, plain_english_label)``."""
    low = (reason or "").strip().lower()
    if "extreme gradient" in low:
        return (1, "Extreme Gradient")
    if "obstruction" in low:
        return (1, "Obstruction")
    if "faint cloud" in low or "cloud" in low:
        return (2, "Light Clouds")
    if "high median" in low or "drift baseline" in low:
        if (frame.bg_peak_sigma or 0.0) >= 2.0:
            return (3, "Extreme Gradient")
        return (3, "Bright Sky")
    if "low stars" in low:
        return (4, "Low Stars")
    if "eccentricity" in low or "elongat" in low or "trail" in low:
        return (5, "Elongated Stars")
    if "fwhm" in low or "hfr" in low or "bloat" in low:
        return (6, "Bloated Stars")
    if "flat mismatch" in low:
        return (7, "Flat Mismatch")
    if "dark mismatch" in low:
        return (7, "Dark Mismatch")
    if "bias mismatch" in low:
        return (7, "Bias Mismatch")
    short = (reason or "Rejected").split("(")[0].strip()
    return (8, short[:18] if short else "Rejected")


def summarize_rejection_reasons(frame: FrameRecord) -> tuple[str, str]:
    """Return ``(banner_label, hover_tooltip)`` for an auto-rejected frame, or ``('', '')``.

    When multiple rules fire, the banner displays the highest-priority plain-English
    label plus a compact count (e.g. ``'Obstruction +1'``), while the hover tooltip lists
    every triggered rule and its exact metric detail.
    """
    if (frame.status or "").upper() != "REJECTED" or not frame.reject_reasons:
        return "", ""

    ranked: list[tuple[int, str, str]] = []
    for raw in frame.reject_reasons:
        cleaned = (raw or "").strip()
        if not cleaned:
            continue
        prio, label = _classify_reject_reason(cleaned, frame)
        ranked.append((prio, label, cleaned))

    if not ranked:
        return "", ""

    ranked.sort(key=lambda item: item[0])
    unique_labels: list[str] = []
    for _prio, label, _raw in ranked:
        if label not in unique_labels:
            unique_labels.append(label)

    primary = unique_labels[0]
    extra = len(unique_labels) - 1
    banner_text = f"{primary} +{extra}" if extra > 0 else primary

    header = (
        f"Auto-Rejection Reasons ({len(ranked)}):"
        if len(ranked) > 1
        else "Auto-Rejection Reason:"
    )
    lines = [header] + [f"• {label} — {raw}" for _prio, label, raw in ranked]
    return banner_text, "\n".join(lines)


def _thumb_to_pixmap(
    source: ThumbSource,
    target_w: int = 178,
    target_h: int = 72,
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
        self.setFixedSize(196, 134)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.thumb_lbl = QLabel()
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setFixedSize(182, 74)
        self.thumb_lbl.setWordWrap(True)
        self.thumb_lbl.setStyleSheet(
            "background-color: #0b0e13; border: 1px solid #263040; "
            "border-radius: 4px; color: #9aa7b8; font-family: Consolas, monospace; font-size: 8.5pt;"
        )
        self.set_thumbnail(thumbnail)

        # Top-right overlay badge for elongated accepted frames (rejected frames use reason_badge below)
        self.elongated_badge = QLabel("Elongated", self.thumb_lbl)
        self.elongated_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.elongated_badge.setStyleSheet(
            "background-color: rgba(46, 34, 18, 225); color: #fde68a; "
            f"border: 1px solid {PALETTE['warn']}; border-radius: 6px; "
            "padding: 0px 4px; font-size: 6.8pt; font-weight: 700;"
        )
        self.elongated_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.elongated_badge.setFixedSize(62, 16)
        self.elongated_badge.move(117, 3)
        self.elongated_badge.setVisible(
            bool(frame.is_elongated) and (frame.status or "").upper() != "REJECTED"
        )
        self.elongated_badge.raise_()

        short_name = frame.file_name or f"Frame #{frame_id}"
        if len(short_name) > 25:
            short_name = f"…{short_name[-24:]}"
        name_lbl = QLabel(short_name)
        name_lbl.setProperty("role", "mono")
        name_lbl.setToolTip(frame.file_path or frame.file_name)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(4)

        stars_txt = f"★{frame.star_count}" if frame.star_count is not None else "—"
        self.meta_lbl = QLabel(stars_txt)
        self.meta_lbl.setProperty("role", "muted")

        # Yellow plain-English rejection-reason banner right next to the red REJECT badge
        self.reason_badge = QLabel()
        self.reason_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reason_badge.setStyleSheet(
            "background-color: #2e2212; color: #fde68a; "
            f"border: 1px solid {PALETTE['warn']}; border-radius: 8px; "
            "padding: 1px 5px; font-size: 7pt; font-weight: 700;"
        )
        self.reason_badge.setVisible(False)

        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status(frame.status)

        bottom_row.addWidget(self.meta_lbl)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.reason_badge)
        bottom_row.addWidget(self.badge)

        layout.addWidget(self.thumb_lbl)
        layout.addWidget(name_lbl)
        layout.addLayout(bottom_row)

    def update_frame(self, frame: FrameRecord, thumbnail: ThumbSource | None = None) -> None:
        """Refresh status, rejection reason banner, star count, and optional thumbnail in-place."""
        self._frame = frame
        self.meta_lbl.setText(f"★{frame.star_count}" if frame.star_count is not None else "—")
        if thumbnail is not None and not self.has_pixmap():
            self.set_thumbnail(thumbnail)
        self.set_status(frame.status)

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
            "border-radius: 8px; padding: 1px 6px; font-size: 7.2pt; font-weight: 700;"
        )

        # Sync the yellow rejection-reason banner for all auto-rejected frames
        banner_text, tooltip_text = summarize_rejection_reasons(self._frame)
        if norm == "REJECTED" and banner_text:
            self.reason_badge.setText(banner_text)
            self.reason_badge.setToolTip(tooltip_text)
            self.reason_badge.setVisible(True)
            self.elongated_badge.setVisible(False)
        else:
            self.reason_badge.setText("")
            self.reason_badge.setToolTip("")
            self.reason_badge.setVisible(False)
            self.elongated_badge.setVisible(bool(self._frame.is_elongated) and norm != "REJECTED")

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
        title = QLabel("3. Review — Filmstrip Carousel")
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
        self.scroll_area.setMinimumHeight(150)
        self.scroll_area.viewport().installEventFilter(self)

        self._strip_container = QWidget()
        self._strip_layout = QHBoxLayout(self._strip_container)
        self._strip_layout.setContentsMargins(4, 4, 4, 4)
        self._strip_layout.setSpacing(8)

        self._empty_lbl = QLabel(
            "No FITS/XISF frames loaded yet — drag folders/files into '1. Load Frames' and click 'Scan Frames'."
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
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_cards(self) -> None:
        visible = [
            (idx, frame)
            for idx, frame in enumerate(self._frames)
            if self._active_filter == "ALL" or frame.status == self._active_filter
        ]
        visible_ids = [(frame.id if frame.id is not None else idx) for idx, frame in visible]

        # Fast path: update existing cards in-place when the visible frame list hasn't changed
        # (eliminates widget churn & top-level flashing on Windows during Auto-Filter/preset changes).
        if visible and visible_ids == list(self._cards.keys()):
            for (idx, frame), fid in zip(visible, visible_ids):
                card = self._cards[fid]
                card.update_frame(frame, thumbnail=self._thumbnails.get(fid))
                card.set_selected(fid == self._selected_id)
            return

        self._strip_container.setUpdatesEnabled(False)
        try:
            self._clear_strip()
            if not visible:
                self._empty_lbl.setVisible(True)
                self._strip_layout.addWidget(self._empty_lbl, 1)
                return

            self._empty_lbl.setVisible(False)
            for idx, frame in visible:
                fid = frame.id if frame.id is not None else idx
                # Pass parent explicitly so child setVisible() calls never flash an unparented top-level window
                card = FilmstripCard(
                    frame,
                    fid,
                    thumbnail=self._thumbnails.get(fid),
                    parent=self._strip_container,
                )
                card.set_selected(fid == self._selected_id)
                card.clicked.connect(self._on_card_clicked)
                self._cards[fid] = card
                self._strip_layout.addWidget(card)
            self._strip_layout.addStretch(1)
        finally:
            self._strip_container.setUpdatesEnabled(True)

    def _on_card_clicked(self, frame_id: int) -> None:
        self.select_frame(frame_id)
        self.frame_selected.emit(frame_id)

    def select_frame(self, frame_id: int | None) -> None:
        """Highlight the card matching ``frame_id`` without re-emitting selection."""
        self._selected_id = frame_id
        for fid, card in self._cards.items():
            card.set_selected(fid == frame_id)
