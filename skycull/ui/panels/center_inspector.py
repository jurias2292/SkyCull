"""Center column panel: FITS preview canvas (pan/zoom + STF), live metrics readout, and scatter plot."""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from skycull.core.models import FrameRecord
from skycull.ui.theme import PALETTE

logger = logging.getLogger("skycull.ui.center_inspector")

try:
    import pyqtgraph as pg

    HAS_PYQTGRAPH = True
except Exception as exc:  # pragma: no cover - logged fallback if pyqtgraph unavailable
    logger.warning("pyqtgraph import failed: %s", exc)
    pg = None
    HAS_PYQTGRAPH = False


def ndarray_to_pixmap(image_u8: np.ndarray) -> QPixmap:
    """Convert a contiguous 2D uint8 grayscale array into a QPixmap safely."""
    arr = np.ascontiguousarray(image_u8, dtype=np.uint8)
    h, w = arr.shape[:2]
    qimg = QImage(arr.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
    return QPixmap.fromImage(qimg)


class FitsImageView(QGraphicsView):
    """Interactive dark-mode FITS preview viewport supporting pan, wheel zoom, Fit, and 1:1."""

    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item = QGraphicsPixmapItem()
        self._scene.addItem(self._pixmap_item)
        self._has_image = False

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setBackgroundBrush(QBrush(QColor("#0b0e13")))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QFrame.Shape.Box)
        self.setStyleSheet(f"border: 1px solid {PALETTE['border']}; border-radius: 6px;")

        self._placeholder = QLabel(
            "Stretched FITS Preview Canvas\n\n"
            "Select Origin folders/files and click 'Scan & Analyze Session' to inspect frames\n"
            "(Scroll to zoom · Drag to pan · Toggle Auto-Stretch above)",
            self,
        )
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setProperty("role", "muted")
        self._placeholder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._placeholder.setGeometry(self.rect())

    def set_image(self, image_u8: np.ndarray | None, fit: bool = True) -> None:
        """Display an 8-bit stretched FITS image or restore the empty-state prompt."""
        if image_u8 is None or image_u8.size == 0:
            self._pixmap_item.setPixmap(QPixmap())
            self._has_image = False
            self._placeholder.setVisible(True)
            self.zoom_changed.emit(100.0)
            return

        pixmap = ndarray_to_pixmap(image_u8)
        self._pixmap_item.setPixmap(pixmap)
        self._scene.setSceneRect(QRectF(pixmap.rect()))
        self._has_image = True
        self._placeholder.setVisible(False)
        if fit:
            self.fit_to_view()
        else:
            self._emit_zoom()

    def fit_to_view(self) -> None:
        if not self._has_image:
            return
        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._emit_zoom()

    def zoom_one_to_one(self) -> None:
        if not self._has_image:
            return
        self.resetTransform()
        self._emit_zoom()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._has_image:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.18 if delta > 0 else (1.0 / 1.18)
        current_scale = self.transform().m11()
        next_scale = current_scale * factor
        if 0.05 <= next_scale <= 20.0:
            self.scale(factor, factor)
            self._emit_zoom()
        event.accept()

    def _emit_zoom(self) -> None:
        pct = max(1.0, self.transform().m11() * 100.0)
        self.zoom_changed.emit(pct)


class MedianStarScatterWidget(QFrame):
    """Interactive Median vs. Star Count scatter plot (clickable points, color-coded by status)."""

    frame_selected = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "viewport")
        self._frames: list[FrameRecord] = []
        self._selected_id: int | None = None
        self._plot_widget = None
        self._scatter_item = None
        self._highlight_item = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        header = QHBoxLayout()
        title = QLabel("Median vs. Star Count")
        title.setProperty("role", "sectionHeader")
        legend = QLabel(
            f"<span style='color:{PALETTE['accept']};'>●</span> Accepted   "
            f"<span style='color:{PALETTE['reject']};'>●</span> Rejected   "
            f"<span style='color:{PALETTE['accent']};'>○</span> Selected"
        )
        legend.setProperty("role", "muted")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(legend)
        layout.addLayout(header)

        if HAS_PYQTGRAPH:
            pg.setConfigOptions(antialias=True)
            self._plot_widget = pg.PlotWidget(background="#0b0e13")
            self._plot_widget.showGrid(x=True, y=True, alpha=0.2)
            self._plot_widget.setLabel("bottom", "Background Median", units="ADU")
            self._plot_widget.setLabel("left", "Star Count")
            self._scatter_item = pg.ScatterPlotItem(size=10, hoverable=True)
            self._scatter_item.sigClicked.connect(self._on_points_clicked)
            self._highlight_item = pg.ScatterPlotItem(
                size=16,
                pen=pg.mkPen(PALETTE["accent"], width=2),
                brush=pg.mkBrush(0, 0, 0, 0),
            )
            self._plot_widget.addItem(self._scatter_item)
            self._plot_widget.addItem(self._highlight_item)
            layout.addWidget(self._plot_widget, 1)
        else:
            fallback = QLabel(
                "Interactive pyqtgraph scatter plot placeholder\n"
                "(Install pyqtgraph via `pip install -r requirements.txt` to activate live plot)"
            )
            fallback.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fallback.setProperty("role", "muted")
            fallback.setWordWrap(True)
            layout.addWidget(fallback, 1)

    def set_frames(self, frames: list[FrameRecord]) -> None:
        """Render frame points colored by Accepted/Rejected/Pending status."""
        self._frames = list(frames)
        if not HAS_PYQTGRAPH or self._scatter_item is None:
            return

        spots = []
        for idx, frame in enumerate(self._frames):
            if frame.frame_type not in ("LIGHT", "UNKNOWN"):
                continue
            if frame.median_adu is None or frame.star_count is None:
                continue
            color = PALETTE["text_muted"]
            if frame.status == "ACCEPTED":
                color = PALETTE["accept"]
            elif frame.status == "REJECTED":
                color = PALETTE["reject"]
            frame_id = frame.id if frame.id is not None else idx
            spots.append(
                {
                    "pos": (frame.median_adu, frame.star_count),
                    "brush": pg.mkBrush(color),
                    "pen": pg.mkPen("#0b0e13", width=1),
                    "data": frame_id,
                }
            )
        self._scatter_item.setData(spots)
        self.highlight_frame(self._selected_id)

    def highlight_frame(self, frame_id: int | None) -> None:
        """Highlight the currently selected frame on the scatter plot."""
        self._selected_id = frame_id
        if not HAS_PYQTGRAPH or self._highlight_item is None:
            return
        if frame_id is None:
            self._highlight_item.setData([])
            return
        for idx, frame in enumerate(self._frames):
            fid = frame.id if frame.id is not None else idx
            if fid == frame_id and frame.median_adu is not None and frame.star_count is not None:
                self._highlight_item.setData(pos=[(frame.median_adu, frame.star_count)])
                return
        self._highlight_item.setData([])

    def _on_points_clicked(self, _plot: object, points: list[object]) -> None:
        if not points:
            return
        frame_id = points[0].data()
        if isinstance(frame_id, int):
            self.highlight_frame(frame_id)
            self.frame_selected.emit(frame_id)


class CenterInspectorPanel(QWidget):
    """Center column: stretched FITS preview, manual stretch sliders, live quality readout, and scatter plot."""

    frame_selected = Signal(int)
    frame_status_requested = Signal(int, str)
    stretch_toggled = Signal(bool)
    manual_stretch_changed = Signal(float, float, float)  # shadows, midtone, highlights

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_frame_id: int | None = None
        self._metric_labels: dict[str, QLabel] = {}
        self._updating_stretch_controls = False
        self._stretch_mode: str = "stf"  # "stf" | "linear" | "manual"
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 8, 6, 8)
        outer.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self._build_preview_section())
        splitter.addWidget(self._build_metrics_section())
        splitter.addWidget(self._build_plot_section())
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 3)

        outer.addWidget(splitter)

    def _build_preview_section(self) -> QWidget:
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        toolbar = QHBoxLayout()
        self.frame_title_lbl = QLabel("No FITS frame selected")
        self.frame_title_lbl.setProperty("role", "sectionHeader")

        self.auto_stretch_btn = QPushButton("Auto-Stretch (STF)")
        self.auto_stretch_btn.setCheckable(True)
        self.auto_stretch_btn.setChecked(True)
        self.auto_stretch_btn.setToolTip(
            "Checked: apply STF auto-stretch. Unchecked: show raw linear (unstretched) image. "
            "Drag any manual stretch slider below to apply a custom manual stretch."
        )
        self.auto_stretch_btn.toggled.connect(self._on_auto_stretch_toggled)

        self.fit_btn = QPushButton("Fit")
        self.one_to_one_btn = QPushButton("1:1")
        self.zoom_lbl = QLabel("100%")
        self.zoom_lbl.setProperty("role", "mono")

        toolbar.addWidget(self.frame_title_lbl, 1)
        toolbar.addWidget(self.auto_stretch_btn)
        toolbar.addWidget(self.fit_btn)
        toolbar.addWidget(self.one_to_one_btn)
        toolbar.addWidget(self.zoom_lbl)

        # Manual Stretch Controls (Shadows / Midtones / Highlights) alongside Auto-Stretch (STF)
        stretch_bar = QHBoxLayout()
        stretch_bar.setSpacing(8)
        stretch_lbl = QLabel("Manual Stretch:")
        stretch_lbl.setProperty("role", "muted")

        self.shadows_slider = QSlider(Qt.Orientation.Horizontal)
        self.shadows_slider.setRange(0, 900)
        self.shadows_slider.setValue(0)
        self.shadows_slider.setToolTip("Shadows (black point): raise to darken sky background.")
        self.shadows_val_lbl = QLabel("0.00")
        self.shadows_val_lbl.setProperty("role", "mono")
        self.shadows_val_lbl.setFixedWidth(36)

        self.midtones_slider = QSlider(Qt.Orientation.Horizontal)
        self.midtones_slider.setRange(0, 1000)
        self.midtones_slider.setValue(600)
        self.midtones_slider.setToolTip(
            "Midtones (MTF): slide left for stronger stretch (faint clouds/nebulae), right for gentler stretch (bright cores)."
        )
        self.midtones_val_lbl = QLabel("0.063")
        self.midtones_val_lbl.setProperty("role", "mono")
        self.midtones_val_lbl.setFixedWidth(42)

        self.highlights_slider = QSlider(Qt.Orientation.Horizontal)
        self.highlights_slider.setRange(100, 1000)
        self.highlights_slider.setValue(1000)
        self.highlights_slider.setToolTip("Highlights (white point): lower to boost bright structures.")
        self.highlights_val_lbl = QLabel("1.00")
        self.highlights_val_lbl.setProperty("role", "mono")
        self.highlights_val_lbl.setFixedWidth(36)

        self.reset_stretch_btn = QPushButton("Reset")
        self.reset_stretch_btn.setToolTip("Re-enable Auto-Stretch (STF) defaults.")
        self.reset_stretch_btn.clicked.connect(self._reset_stretch)

        for slider in (self.shadows_slider, self.midtones_slider, self.highlights_slider):
            slider.valueChanged.connect(self._on_manual_slider_changed)

        stretch_bar.addWidget(stretch_lbl)
        stretch_bar.addWidget(QLabel("Shadows"))
        stretch_bar.addWidget(self.shadows_slider, 1)
        stretch_bar.addWidget(self.shadows_val_lbl)
        stretch_bar.addWidget(QLabel("Midtones"))
        stretch_bar.addWidget(self.midtones_slider, 1)
        stretch_bar.addWidget(self.midtones_val_lbl)
        stretch_bar.addWidget(QLabel("Highlights"))
        stretch_bar.addWidget(self.highlights_slider, 1)
        stretch_bar.addWidget(self.highlights_val_lbl)
        stretch_bar.addWidget(self.reset_stretch_btn)

        self.preview_view = FitsImageView()
        self.preview_view.setMinimumHeight(210)
        self.preview_view.zoom_changed.connect(
            lambda pct: self.zoom_lbl.setText(f"{pct:.0f}%")
        )
        self.fit_btn.clicked.connect(self.preview_view.fit_to_view)
        self.one_to_one_btn.clicked.connect(self.preview_view.zoom_one_to_one)

        layout.addLayout(toolbar)
        layout.addLayout(stretch_bar)
        layout.addWidget(self.preview_view, 1)
        return wrapper

    def _build_metrics_section(self) -> QFrame:
        card = QFrame()
        card.setProperty("role", "metricCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("Live Frame Quality Readout")
        title.setProperty("role", "sectionHeader")

        self.status_badge = QLabel("PENDING")
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_badge.setFixedWidth(92)
        self._style_status_badge("PENDING")

        self.accept_btn = QPushButton("Accept")
        self.accept_btn.setProperty("variant", "accept")
        self.accept_btn.clicked.connect(lambda: self._emit_status("ACCEPTED"))
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setProperty("variant", "reject")
        self.reject_btn.clicked.connect(lambda: self._emit_status("REJECTED"))

        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.status_badge)
        header.addWidget(self.accept_btn)
        header.addWidget(self.reject_btn)

        self.reject_reason_lbl = QLabel("")
        self.reject_reason_lbl.setStyleSheet(
            f"background-color: {PALETTE['warn_bg']}; color: #fde68a; "
            f"border: 1px solid {PALETTE['warn']}; border-radius: 4px; "
            "padding: 3px 8px; font-size: 8.5pt; font-weight: 600;"
        )
        self.reject_reason_lbl.setVisible(False)
        self.reject_reason_lbl.setWordWrap(True)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)

        fields = [
            ("target", "Target"),
            ("filter", "Filter"),
            ("exposure", "Exposure"),
            ("gain_offset", "Gain / Offset"),
            ("temp", "Sensor Temp"),
            ("date_obs", "Date / Time"),
            ("obs_night", "Night"),
            ("stars", "Star Count"),
            ("median", "Median ADU"),
            ("rms", "RMS / BG"),
            ("fwhm_hfr", "FWHM / HFR"),
            ("eccentricity", "Eccentricity"),
            ("faint_cloud", "Faint-Cloud"),
            ("peak_sigma", "Peak Grad (σ)"),
        ]
        for idx, (key, caption) in enumerate(fields):
            row = (idx // 7) * 2
            col = idx % 7
            cap_lbl = QLabel(caption)
            cap_lbl.setProperty("role", "muted")
            val_lbl = QLabel("—")
            val_lbl.setProperty("role", "mono")
            grid.addWidget(cap_lbl, row, col)
            grid.addWidget(val_lbl, row + 1, col)
            self._metric_labels[key] = val_lbl

        layout.addLayout(header)
        layout.addWidget(self.reject_reason_lbl)
        layout.addLayout(grid)
        return card

    def _build_plot_section(self) -> MedianStarScatterWidget:
        self.scatter_plot = MedianStarScatterWidget()
        self.scatter_plot.setMinimumHeight(170)
        self.scatter_plot.frame_selected.connect(self.frame_selected.emit)
        return self.scatter_plot

    def _style_status_badge(self, status: str) -> None:
        normalized = status.upper()
        self.status_badge.setText(normalized)
        if normalized == "ACCEPTED":
            style = (
                f"background-color: {PALETTE['accept_bg']}; color: #bbf7d0; "
                f"border: 1px solid {PALETTE['accept']}; border-radius: 10px; "
                "padding: 2px 8px; font-weight: 700;"
            )
        elif normalized == "REJECTED":
            style = (
                f"background-color: {PALETTE['reject_bg']}; color: #fecaca; "
                f"border: 1px solid {PALETTE['reject']}; border-radius: 10px; "
                "padding: 2px 8px; font-weight: 700;"
            )
        else:
            style = (
                f"background-color: {PALETTE['bg_input']}; color: {PALETTE['text_secondary']}; "
                f"border: 1px solid {PALETTE['border_strong']}; border-radius: 10px; "
                "padding: 2px 8px; font-weight: 700;"
            )
        self.status_badge.setStyleSheet(style)

    def _emit_status(self, new_status: str) -> None:
        if self._current_frame_id is not None:
            self.frame_status_requested.emit(self._current_frame_id, new_status)

    @staticmethod
    def _slider_to_midtone(pos: int) -> float:
        # Logarithmic mapping 0..1000 -> 0.001..0.950 for fine astronomy MTF control
        t = max(0.0, min(1.0, pos / 1000.0))
        return float(min(0.95, 10.0 ** (-3.0 + 2.978 * t)))

    @staticmethod
    def _midtone_to_slider(midtone: float) -> int:
        clamped = max(0.001, min(0.95, float(midtone)))
        import math

        t = (math.log10(clamped) + 3.0) / 2.978
        return int(round(max(0.0, min(1.0, t)) * 1000.0))

    def manual_stretch_values(self) -> tuple[float, float, float]:
        """Return ``(shadows, midtone, highlights)`` from the manual stretch sliders."""
        shadows = self.shadows_slider.value() / 1000.0
        midtone = self._slider_to_midtone(self.midtones_slider.value())
        highlights = self.highlights_slider.value() / 1000.0
        return shadows, midtone, highlights

    def set_manual_stretch_values(self, shadows: float, midtone: float, highlights: float) -> None:
        """Seed the manual stretch sliders without emitting a stretch change loop."""
        self._updating_stretch_controls = True
        try:
            self.shadows_slider.setValue(int(round(max(0.0, min(0.9, shadows)) * 1000.0)))
            self.midtones_slider.setValue(self._midtone_to_slider(midtone))
            self.highlights_slider.setValue(int(round(max(0.1, min(1.0, highlights)) * 1000.0)))
            self._update_stretch_labels()
        finally:
            self._updating_stretch_controls = False

    def _update_stretch_labels(self) -> None:
        s, m, h = self.manual_stretch_values()
        self.shadows_val_lbl.setText(f"{s:.2f}")
        self.midtones_val_lbl.setText(f"{m:.3f}")
        self.highlights_val_lbl.setText(f"{h:.2f}")

    def _on_auto_stretch_toggled(self, enabled: bool) -> None:
        if self._updating_stretch_controls:
            return
        if enabled:
            self._stretch_mode = "stf"
            self.stretch_toggled.emit(True)
        else:
            # Toggling Auto-Stretch off cleanly returns to raw linear (unstretched) view
            self._stretch_mode = "linear"
            self.set_manual_stretch_values(0.0, 0.5, 1.0)
            self.stretch_toggled.emit(False)

    def _on_manual_slider_changed(self, _val: int) -> None:
        self._update_stretch_labels()
        if self._updating_stretch_controls:
            return
        # Moving any manual stretch slider switches explicitly to manual stretch mode
        self._stretch_mode = "manual"
        if self.auto_stretch_btn.isChecked():
            self._updating_stretch_controls = True
            try:
                self.auto_stretch_btn.setChecked(False)
            finally:
                self._updating_stretch_controls = False
        s, m, h = self.manual_stretch_values()
        self.manual_stretch_changed.emit(s, m, h)

    def _reset_stretch(self) -> None:
        self._stretch_mode = "stf"
        if not self.auto_stretch_btn.isChecked():
            self.auto_stretch_btn.setChecked(True)
        else:
            self.stretch_toggled.emit(True)

    def stretch_mode(self) -> str:
        """Return active preview stretch mode: ``'stf'``, ``'linear'``, or ``'manual'``."""
        return self._stretch_mode

    def is_stf_enabled(self) -> bool:
        return self._stretch_mode == "stf"

    def set_preview_image(self, image_u8: np.ndarray | None, fit: bool = True) -> None:
        """Render an 8-bit auto-stretched or linear preview in the FITS canvas."""
        self.preview_view.set_image(image_u8, fit=fit)

    def set_frames(self, frames: list[FrameRecord]) -> None:
        """Update the scatter plot with all frames in the current session."""
        self.scatter_plot.set_frames(frames)

    def display_frame(self, frame: FrameRecord | None) -> None:
        """Synchronize preview header, metrics readout, and scatter highlight for ``frame``."""
        if frame is None:
            self._current_frame_id = None
            self.frame_title_lbl.setText("No FITS frame selected")
            self._style_status_badge("PENDING")
            self.reject_reason_lbl.setVisible(False)
            for label in self._metric_labels.values():
                label.setText("—")
            self.preview_view.set_image(None)
            self.scatter_plot.highlight_frame(None)
            return

        self._current_frame_id = frame.id
        self.frame_title_lbl.setText(frame.file_name or "Unnamed FITS")
        self._style_status_badge(frame.status)

        if frame.status == "REJECTED" and frame.reject_reasons:
            self.reject_reason_lbl.setText("Flags: " + " · ".join(frame.reject_reasons))
            self.reject_reason_lbl.setVisible(True)
        else:
            self.reject_reason_lbl.setVisible(False)

        self._metric_labels["target"].setText(frame.target_name or "—")
        self._metric_labels["filter"].setText(frame.filter_name or "—")
        self._metric_labels["exposure"].setText(
            f"{frame.exposure_s:.1f}s" if frame.exposure_s is not None else "—"
        )
        gain_txt = f"{frame.gain:g}" if frame.gain is not None else "—"
        off_txt = f"{frame.offset_val:g}" if frame.offset_val is not None else "—"
        self._metric_labels["gain_offset"].setText(f"{gain_txt} / {off_txt}")
        self._metric_labels["temp"].setText(
            f"{frame.sensor_temp_c:.1f} °C" if frame.sensor_temp_c is not None else "—"
        )
        self._metric_labels["date_obs"].setText(
            frame.date_obs[:19].replace("T", " ") if frame.date_obs else "—"
        )
        self._metric_labels["obs_night"].setText(frame.obs_night or "—")
        self._metric_labels["stars"].setText(
            str(frame.star_count) if frame.star_count is not None else "—"
        )
        self._metric_labels["median"].setText(
            f"{frame.median_adu:.1f}" if frame.median_adu is not None else "—"
        )
        self._metric_labels["rms"].setText(
            f"{frame.bg_rms:.2f}" if frame.bg_rms is not None else "—"
        )
        fwhm_txt = f"{frame.fwhm_px:.2f}" if frame.fwhm_px is not None else "—"
        hfr_txt = f"{frame.hfr_px:.2f}" if frame.hfr_px is not None else "—"
        self._metric_labels["fwhm_hfr"].setText(f"{fwhm_txt} / {hfr_txt}")
        self._metric_labels["eccentricity"].setText(
            f"{frame.eccentricity:.2f}" if frame.eccentricity is not None else "—"
        )
        self._metric_labels["faint_cloud"].setText(
            f"{frame.faint_cloud_score:.2f}" if frame.faint_cloud_score is not None else "—"
        )
        peak_lbl = self._metric_labels["peak_sigma"]
        if frame.bg_peak_sigma is not None:
            peak_lbl.setText(f"{frame.bg_peak_sigma:.2f}σ")
            if frame.bg_peak_sigma >= 3.0:
                peak_lbl.setStyleSheet(f"color: {PALETTE['warn']}; font-weight: 700;")
            else:
                peak_lbl.setStyleSheet("")
        else:
            peak_lbl.setText("—")
            peak_lbl.setStyleSheet("")

        self.scatter_plot.highlight_frame(frame.id)
