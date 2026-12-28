from __future__ import annotations

import math
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QHideEvent, QLinearGradient, QPainter, QPaintEvent, QPen, QShowEvent
from PyQt6.QtWidgets import QWidget

_FRAME_INTERVAL_MS = 16  # ~60 fps
_SPINNER_SPEED_DEG_PER_SEC = 320.0
_BAR_CYCLE_SEC = 1.25
_BAR_SEGMENT_RATIO = 0.36

_BAR_THEME_COLORS = {
    "dark": {
        "track": QColor(59, 130, 246, 46),
        "edge": QColor(59, 130, 246, 0),
        "mid": QColor(59, 130, 246, 220),
        "peak": QColor(147, 197, 253, 255),
    },
    "light": {
        "track": QColor(37, 99, 235, 34),
        "edge": QColor(37, 99, 235, 0),
        "mid": QColor(37, 99, 235, 225),
        "peak": QColor(96, 165, 250, 255),
    },
}


class _AnimatedOverlay(QWidget):
    """Base transparent overlay driven by a monotonic 60fps QTimer (0% CPU when idle)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._running = False
        self._last_tick = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_INTERVAL_MS)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)
        self.hide()

    @property
    def is_running(self) -> bool:
        return self._running

    def _reset_animation(self) -> None:
        pass

    def _advance(self, _dt: float) -> None:
        pass

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._reset_animation()
        self._last_tick = time.monotonic()
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def stop(self) -> None:
        if not self._running and not self.isVisible():
            return
        self._running = False
        self._timer.stop()
        self.hide()

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._advance(dt)
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._running and not self._timer.isActive():
            self._last_tick = time.monotonic()
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)


class LoadingSpinner(_AnimatedOverlay):
    """Lightweight 60fps QPainter rotating arc spinner with zero idle CPU usage."""

    def __init__(
        self,
        size: int = 20,
        color: str = "#ffffff",
        track_alpha: int = 64,
        stroke_width: float = 2.4,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._color = QColor(color)
        self._track_alpha = max(0, min(255, track_alpha))
        self._stroke_width = stroke_width
        self._angle_deg = 0.0

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        if self.isVisible():
            self.update()

    def _advance(self, dt: float) -> None:
        self._angle_deg = (self._angle_deg + _SPINNER_SPEED_DEG_PER_SEC * dt) % 360.0

    def paintEvent(self, _event: QPaintEvent) -> None:
        if not self._running:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            pad = self._stroke_width * 0.5 + 1.0
            rect = QRectF(pad, pad, self.width() - 2 * pad, self.height() - 2 * pad)

            track_color = QColor(self._color)
            track_color.setAlpha(self._track_alpha)
            track_pen = QPen(track_color, self._stroke_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(track_pen)
            painter.drawEllipse(rect)

            arc_pen = QPen(self._color, self._stroke_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            start_angle_qt = int(round(-self._angle_deg * 16))
            span_angle_qt = int(round(-100 * 16))
            painter.drawArc(rect, start_angle_qt, span_angle_qt)
        finally:
            painter.end()


class IndeterminateProgressBar(_AnimatedOverlay):
    """Subtle 3px edge-to-edge indeterminate loading bar with eased gradient sweep."""

    def __init__(self, theme: str = "dark", height: int = 3, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(height)
        self._theme = theme if theme in _BAR_THEME_COLORS else "dark"
        self._phase = 0.0

    def set_theme(self, theme: str) -> None:
        self._theme = theme if theme in _BAR_THEME_COLORS else "dark"
        if self.isVisible():
            self.update()

    def _reset_animation(self) -> None:
        self._phase = 0.0

    def _advance(self, dt: float) -> None:
        self._phase = (self._phase + dt / _BAR_CYCLE_SEC) % 1.0

    def paintEvent(self, _event: QPaintEvent) -> None:
        if not self._running or self.width() <= 0:
            return
        palette = _BAR_THEME_COLORS[self._theme]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        try:
            w = float(self.width())
            h = float(self.height())
            painter.fillRect(QRectF(0.0, 0.0, w, h), palette["track"])

            # Smooth ease-in-out sweep from just off the left edge to past the right edge.
            eased = 0.5 - 0.5 * math.cos(self._phase * math.pi)
            seg_w = max(48.0, w * _BAR_SEGMENT_RATIO)
            x_start = -seg_w + (w + seg_w) * eased
            x_end = x_start + seg_w

            gradient = QLinearGradient(x_start, 0.0, x_end, 0.0)
            gradient.setColorAt(0.0, palette["edge"])
            gradient.setColorAt(0.32, palette["mid"])
            gradient.setColorAt(0.55, palette["peak"])
            gradient.setColorAt(0.78, palette["mid"])
            gradient.setColorAt(1.0, palette["edge"])
            painter.fillRect(QRectF(x_start, 0.0, seg_w, h), gradient)
        finally:
            painter.end()
