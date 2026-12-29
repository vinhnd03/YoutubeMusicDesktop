from __future__ import annotations

import math
import time

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QWidget

from src.i18n import tr

_FRAME_INTERVAL_MS = 16  # ~60 fps
_DEFAULT_DURATION_SEC = 1.35
_FADE_OUT_MS = 320
_SKIP_FADE_MS = 160

_PALETTES = {
    "dark": {
        "bg": QColor("#0e1117"),
        "glow_inner": QColor(37, 99, 235, 62),
        "glow_outer": QColor(37, 99, 235, 0),
        "badge_bg": QColor("#171c26"),
        "badge_border": QColor(59, 130, 246, 120),
        "ring": QColor(96, 165, 250, 75),
        "bar_start": QColor("#2563eb"),
        "bar_end": QColor("#60a5fa"),
        "title": QColor("#f3f4f6"),
        "subtitle": QColor("#9ca3af"),
        "track": QColor(255, 255, 255, 22),
    },
    "light": {
        "bg": QColor("#f8fafc"),
        "glow_inner": QColor(37, 99, 235, 34),
        "glow_outer": QColor(37, 99, 235, 0),
        "badge_bg": QColor("#ffffff"),
        "badge_border": QColor(37, 99, 235, 110),
        "ring": QColor(37, 99, 235, 58),
        "bar_start": QColor("#1d4ed8"),
        "bar_end": QColor("#3b82f6"),
        "title": QColor("#111827"),
        "subtitle": QColor("#6b7280"),
        "track": QColor(15, 23, 42, 22),
    },
}


class WelcomeOverlay(QWidget):
    """Full-window animated welcome splash overlay with 60fps equalizer wave and smooth fade-out."""

    finished = pyqtSignal()

    def __init__(
        self,
        theme: str = "dark",
        duration_sec: float = _DEFAULT_DURATION_SEC,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme if theme in _PALETTES else "dark"
        self._duration_sec = max(0.3, float(duration_sec))
        self._active = False
        self._fading = False
        self._elapsed = 0.0
        self._last_tick = 0.0

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity_effect)

        self._fade_anim = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.finished.connect(self._on_fade_finished)

        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_INTERVAL_MS)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)

        self.hide()

    @property
    def is_active(self) -> bool:
        return self._active

    def set_theme(self, theme: str) -> None:
        self._theme = theme if theme in _PALETTES else "dark"
        if self.isVisible():
            self.update()

    def start(self) -> None:
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self._fade_anim.stop()
        self._opacity_effect.setOpacity(1.0)
        self._elapsed = 0.0
        self._fading = False
        self._active = True
        self._last_tick = time.monotonic()
        self.show()
        self.raise_()
        self.setFocus()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def skip(self) -> None:
        if not self._active or self._fading:
            return
        self._begin_fade_out(_SKIP_FADE_MS)

    def stop_immediately(self) -> None:
        self._timer.stop()
        self._fade_anim.stop()
        self._active = False
        self._fading = False
        self.hide()

    def _begin_fade_out(self, duration_ms: int) -> None:
        if self._fading:
            return
        self._fading = True
        self._fade_anim.stop()
        self._fade_anim.setDuration(duration_ms)
        self._fade_anim.setStartValue(float(self._opacity_effect.opacity()))
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_fade_finished(self) -> None:
        self._timer.stop()
        self._active = False
        self._fading = False
        self.hide()
        self.finished.emit()

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._elapsed += dt
        if self._elapsed >= self._duration_sec and not self._fading:
            self._begin_fade_out(_FADE_OUT_MS)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.skip()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self.skip()
        event.accept()

    def paintEvent(self, _event: QPaintEvent) -> None:
        palette = _PALETTES[self._theme]
        w = float(self.width())
        h = float(self.height())
        if w <= 0 or h <= 0:
            return

        cx = w * 0.5
        cy = h * 0.44
        progress = min(1.0, self._elapsed / self._duration_sec)
        # Smooth ease-out progress for visual bar
        eased_progress = 1.0 - (1.0 - progress) ** 3

        # Entry settle animation over first 0.45s
        entry = min(1.0, self._elapsed / 0.45)
        entry_ease = 1.0 - (1.0 - entry) ** 3
        lift_y = (1.0 - entry_ease) * 14.0

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.fillRect(QRectF(0.0, 0.0, w, h), palette["bg"])

            # Soft ambient radial glow behind center emblem
            glow_radius = min(w, h) * 0.36
            glow = QRadialGradient(cx, cy, glow_radius)
            glow.setColorAt(0.0, palette["glow_inner"])
            glow.setColorAt(1.0, palette["glow_outer"])
            painter.fillRect(QRectF(0.0, 0.0, w, h), glow)

            # Pulsing concentric ring
            pulse = (self._elapsed * 0.85) % 1.0
            ring_radius = 44.0 + pulse * 30.0
            ring_color = QColor(palette["ring"])
            ring_color.setAlpha(int(ring_color.alpha() * (1.0 - pulse)))
            painter.setPen(QPen(ring_color, 1.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(cx - ring_radius, cy - ring_radius + lift_y, ring_radius * 2, ring_radius * 2))

            # Center circular badge
            badge_r = 42.0
            badge_rect = QRectF(cx - badge_r, cy - badge_r + lift_y, badge_r * 2, badge_r * 2)
            painter.setBrush(palette["badge_bg"])
            painter.setPen(QPen(palette["badge_border"], 1.6))
            painter.drawEllipse(badge_rect)

            # Animated 5-bar equalizer wave inside badge
            bar_count = 5
            bar_w = 5.4
            gap = 4.6
            total_bw = bar_count * bar_w + (bar_count - 1) * gap
            start_x = cx - total_bw * 0.5
            bar_grad = QLinearGradient(0.0, cy - 22.0 + lift_y, 0.0, cy + 22.0 + lift_y)
            bar_grad.setColorAt(0.0, palette["bar_end"])
            bar_grad.setColorAt(1.0, palette["bar_start"])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bar_grad)
            for i in range(bar_count):
                phase = self._elapsed * 6.2 - i * 0.65
                env = 1.0 - abs(i - 2) * 0.16
                bar_h = (12.0 + 26.0 * (0.5 + 0.5 * math.sin(phase))) * env * (0.45 + 0.55 * entry_ease)
                bx = start_x + i * (bar_w + gap)
                by = cy - bar_h * 0.5 + lift_y
                painter.drawRoundedRect(QRectF(bx, by, bar_w, bar_h), bar_w * 0.5, bar_w * 0.5)

            # Title
            title_color = QColor(palette["title"])
            title_color.setAlpha(int(255 * entry_ease))
            title_font = QFont("Segoe UI", 22, QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(title_color)
            title_rect = QRectF(cx - 280.0, cy + 58.0 + lift_y, 560.0, 48.0)
            painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "YouTube Music Desktop")

            # Subtitle
            if progress < 0.72:
                status_text = tr("welcome.preparing")
            else:
                status_text = tr("welcome.ready")
            sub_color = QColor(palette["subtitle"])
            sub_color.setAlpha(int(230 * entry_ease))
            sub_font = QFont("Segoe UI", 10)
            painter.setFont(sub_font)
            painter.setPen(sub_color)
            sub_rect = QRectF(cx - 280.0, cy + 104.0 + lift_y, 560.0, 30.0)
            painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, status_text)

            # Smooth progress pill bar
            prog_w = 180.0
            prog_h = 3.5
            px = cx - prog_w * 0.5
            py = cy + 142.0 + lift_y
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette["track"])
            painter.drawRoundedRect(QRectF(px, py, prog_w, prog_h), prog_h * 0.5, prog_h * 0.5)

            fill_w = max(prog_h, prog_w * eased_progress)
            fill_grad = QLinearGradient(px, py, px + fill_w, py)
            fill_grad.setColorAt(0.0, palette["bar_start"])
            fill_grad.setColorAt(1.0, palette["bar_end"])
            painter.setBrush(fill_grad)
            painter.drawRoundedRect(QRectF(px, py, fill_w, prog_h), prog_h * 0.5, prog_h * 0.5)

            # Subtle skip hint
            hint_color = QColor(palette["subtitle"])
            hint_color.setAlpha(int(120 * entry_ease))
            painter.setFont(QFont("Segoe UI", 9))
            painter.setPen(hint_color)
            painter.drawText(
                QRectF(cx - 240.0, h - 46.0, 480.0, 28.0),
                Qt.AlignmentFlag.AlignCenter,
                tr("welcome.skip_hint"),
            )
        finally:
            painter.end()
