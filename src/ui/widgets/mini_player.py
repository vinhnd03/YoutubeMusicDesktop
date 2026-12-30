from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QEnterEvent,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
    QWheelEvent,
)
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.models import TrackInfo
from src.core.sleep_timer import format_sleep_remaining
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import ElidedLabel
from src.ui.widgets.now_playing_panel import _average_color, _center_crop_square_pixmap
from src.ui.widgets.player_bar import _ClickableSeekSlider, _extract_cover_pixmap, format_duration_ms
from src.utils.paths import get_resource_path

_CARD_RADIUS = 14.0
_COVER_SIZE = 56
_COVER_RADIUS = 10.0


def _make_rounded_cover_pixmap(
    source: QPixmap,
    size: int = _COVER_SIZE,
    radius: float = _COVER_RADIUS,
    theme: str = "dark",
) -> QPixmap:
    """Center-crop artwork to a crisp HiDPI 1:1 square with anti-aliased rounded corners."""
    dpr = 2.0
    px_size = int(round(size * dpr))
    cropped = _center_crop_square_pixmap(source, px_size)

    out = QPixmap(px_size, px_size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    try:
        rect = QRectF(0.5, 0.5, px_size - 1.0, px_size - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius * dpr, radius * dpr)
        p.setClipPath(clip)
        if not cropped.isNull():
            p.drawPixmap(rect.toRect(), cropped)
        p.setClipping(False)
        border = QColor(255, 255, 255, 36) if theme == "dark" else QColor(15, 23, 42, 28)
        p.setPen(QPen(border, 1.0 * dpr))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, radius * dpr, radius * dpr)
    finally:
        p.end()
    out.setDevicePixelRatio(dpr)
    return out


class _MiniPlayerCard(QFrame):
    """Custom-painted translucent glass card tinted softly from the active cover art."""

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("miniPlayerCard")
        self._theme = theme
        self._accent = QColor("#3b82f6")
        self._hovered = False

    @property
    def accent_color(self) -> QColor:
        return QColor(self._accent)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def set_accent(self, color: QColor) -> None:
        self._accent = QColor(color) if color.isValid() else QColor("#3b82f6")
        self.update()

    def set_hovered(self, hovered: bool) -> None:
        if self._hovered != bool(hovered):
            self._hovered = bool(hovered)
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
            path = QPainterPath()
            path.addRoundedRect(rect, _CARD_RADIUS, _CARD_RADIUS)

            # 1) Opaque base surface for readable contrast on any wallpaper/window behind.
            base = QColor("#12161f") if self._theme == "dark" else QColor("#f8fafc")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(base)
            p.drawPath(path)

            # 2) Cover-tinted ambient wash flowing softly from the album art corner.
            p.save()
            p.setClipPath(path)

            glow = QRadialGradient(QPointF(48.0, 44.0), self.width() * 0.72)
            a_glow = QColor(self._accent)
            a_glow.setAlpha(92 if self._theme == "dark" else 44)
            glow_mid = QColor(self._accent)
            glow_mid.setAlpha(34 if self._theme == "dark" else 16)
            glow.setColorAt(0.0, a_glow)
            glow.setColorAt(0.52, glow_mid)
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(glow)
            p.drawRect(rect)

            # 3) Subtle vertical glass sheen for tactile depth.
            sheen = QLinearGradient(0.0, rect.top(), 0.0, rect.bottom())
            if self._theme == "dark":
                sheen.setColorAt(0.0, QColor(255, 255, 255, 18 if self._hovered else 11))
                sheen.setColorAt(0.45, QColor(255, 255, 255, 0))
                sheen.setColorAt(1.0, QColor(0, 0, 0, 32))
            else:
                sheen.setColorAt(0.0, QColor(255, 255, 255, 120))
                sheen.setColorAt(0.5, QColor(255, 255, 255, 0))
                sheen.setColorAt(1.0, QColor(15, 23, 42, 10))
            p.setBrush(sheen)
            p.drawRect(rect)
            p.restore()

            # 4) Crisp hairline border gently tinted with the cover accent.
            border = QColor(self._accent)
            if self._theme == "dark":
                border.setAlpha(135 if self._hovered else 82)
            else:
                border.setAlpha(115 if self._hovered else 72)
            p.setPen(QPen(border, 1.15))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        finally:
            p.end()


def clamp_window_position(x: int, y: int, width: int, height: int) -> QPoint:
    """Keep a floating window inside available screen geometry."""
    screens = QGuiApplication.screens()
    if not screens:
        return QPoint(max(0, x), max(0, y))
    for screen in screens:
        geom = screen.availableGeometry()
        if geom.contains(QPoint(x + width // 2, y + height // 2)):
            clamped_x = max(geom.left(), min(x, geom.right() - width + 1))
            clamped_y = max(geom.top(), min(y, geom.bottom() - height + 1))
            return QPoint(clamped_x, clamped_y)
    primary = QGuiApplication.primaryScreen()
    if primary is None:
        return QPoint(max(0, x), max(0, y))
    geom = primary.availableGeometry()
    return QPoint(
        max(geom.left(), geom.right() - width - 24),
        max(geom.top(), geom.bottom() - height - 24),
    )


class MiniPlayerWindow(QWidget):
    """Compact floating always-on-top mini player for background listening."""

    play_pause_clicked = pyqtSignal()
    prev_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    seek_requested = pyqtSignal(int)
    mute_clicked = pyqtSignal()
    volume_changed = pyqtSignal(int)
    expand_requested = pyqtSignal()
    hide_requested = pyqtSignal()
    always_on_top_toggled = pyqtSignal(bool)
    position_moved = pyqtSignal(int, int)

    def __init__(
        self,
        theme: str = "dark",
        always_on_top: bool = True,
        initial_volume: int = 80,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._always_on_top = bool(always_on_top)
        self._is_playing = False
        self._volume = max(0, min(100, int(initial_volume)))
        self._last_nonzero_volume = max(10, self._volume)
        self._is_muted = self._volume <= 0
        self._is_user_seeking = False
        self._duration_ms = 0
        self._drag_offset: Optional[QPoint] = None
        self._current_track: Optional[TrackInfo] = None
        self._hovered = False
        self._accent_color = QColor("#3b82f6")
        self._raw_cover = _extract_cover_pixmap(None, size=_COVER_SIZE * 2)

        self.setObjectName("miniPlayerWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(tr("app.title"))
        icon_path = get_resource_path("app_icon.ico")
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setFixedSize(376, 134)
        self._apply_window_flags(show_again=False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = _MiniPlayerCard(theme=theme, parent=self)
        self._card = card
        root = QVBoxLayout(card)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(5)

        # Row 1: Rounded 1:1 artwork + full-width title/artist + subtle inline window controls
        top_row = QHBoxLayout()
        top_row.setSpacing(11)

        self.cover_label = QLabel(card)
        self.cover_label.setFixedSize(_COVER_SIZE, _COVER_SIZE)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setPixmap(_make_rounded_cover_pixmap(self._raw_cover, _COVER_SIZE, _COVER_RADIUS, theme))

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        info_col.setContentsMargins(0, 1, 0, 1)

        title_bar = QHBoxLayout()
        title_bar.setSpacing(3)
        self.title_label = ElidedLabel(tr("mini.no_track"), card)
        self.title_label.setObjectName("miniTitleLabel")
        title_bar.addWidget(self.title_label, stretch=1)

        self.pin_button = QPushButton(card)
        self.pin_button.setObjectName("miniWinButton")
        self.pin_button.setFixedSize(22, 22)
        self.pin_button.setIconSize(QSize(12, 12))
        self.pin_button.setToolTip(tr("mini.pin_tip"))
        self.pin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_button.clicked.connect(self._toggle_pin)

        self.expand_button = QPushButton(card)
        self.expand_button.setObjectName("miniWinButton")
        self.expand_button.setFixedSize(22, 22)
        self.expand_button.setIconSize(QSize(12, 12))
        self.expand_button.setToolTip(tr("mini.expand_tip"))
        self.expand_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_button.clicked.connect(self.expand_requested.emit)

        self.close_button = QPushButton(card)
        self.close_button.setObjectName("miniWinButton")
        self.close_button.setFixedSize(22, 22)
        self.close_button.setIconSize(QSize(11, 11))
        self.close_button.setToolTip(tr("mini.close_tip"))
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.hide_requested.emit)

        title_bar.addWidget(self.pin_button)
        title_bar.addWidget(self.expand_button)
        title_bar.addWidget(self.close_button)

        meta_bar = QHBoxLayout()
        meta_bar.setSpacing(6)
        self.artist_label = ElidedLabel(tr("player.empty_subtitle"), card)
        self.artist_label.setObjectName("miniMetaLabel")
        self.sleep_badge = QLabel("", card)
        self.sleep_badge.setObjectName("npSleepBadge")
        self.sleep_badge.hide()
        meta_bar.addWidget(self.artist_label, stretch=1)
        meta_bar.addWidget(self.sleep_badge, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        info_col.addStretch(1)
        info_col.addLayout(title_bar)
        info_col.addLayout(meta_bar)
        info_col.addStretch(1)

        top_row.addWidget(self.cover_label)
        top_row.addLayout(info_col, stretch=1)

        # Row 2: Full-width sleek seek bar
        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self.cur_time = QLabel("00:00", card)
        self.cur_time.setObjectName("miniTimeLabel")
        self.cur_time.setMinimumWidth(34)
        self.seek_slider = _ClickableSeekSlider(Qt.Orientation.Horizontal, card)
        self.seek_slider.setObjectName("miniSeekSlider")
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.tot_time = QLabel("00:00", card)
        self.tot_time.setObjectName("miniTimeLabel")
        self.tot_time.setMinimumWidth(34)
        self.tot_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        seek_row.addWidget(self.cur_time)
        seek_row.addWidget(self.seek_slider, stretch=1)
        seek_row.addWidget(self.tot_time)

        # Row 3: Circular primary transport on left + compact volume control on right
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)

        self.prev_button = QPushButton(card)
        self.prev_button.setObjectName("iconButton")
        self.prev_button.setFixedSize(26, 26)
        self.prev_button.setIconSize(QSize(14, 14))
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(self.prev_clicked.emit)

        self.play_pause_button = QPushButton(card)
        self.play_pause_button.setObjectName("miniPlayButton")
        self.play_pause_button.setFixedSize(32, 32)
        self.play_pause_button.setIconSize(QSize(15, 15))
        self.play_pause_button.setToolTip(tr("player.play"))
        self.play_pause_button.setAccessibleName(tr("player.play_acc"))
        self.play_pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_pause_button.clicked.connect(self.play_pause_clicked.emit)

        self.next_button = QPushButton(card)
        self.next_button.setObjectName("iconButton")
        self.next_button.setFixedSize(26, 26)
        self.next_button.setIconSize(QSize(14, 14))
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.next_clicked.emit)

        self.mute_button = QPushButton(card)
        self.mute_button.setObjectName("miniWinButton")
        self.mute_button.setFixedSize(24, 24)
        self.mute_button.setIconSize(QSize(14, 14))
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_button.clicked.connect(self._on_mute_clicked)

        self.volume_slider = _ClickableSeekSlider(Qt.Orientation.Horizontal, card)
        self.volume_slider.setObjectName("miniVolumeSlider")
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(82)
        self.volume_slider.setValue(self._volume)
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.volume_slider.setAccessibleName(tr("player.volume_acc"))
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)

        self.volume_value_label = QLabel(f"{self._volume}%", card)
        self.volume_value_label.setObjectName("miniTimeLabel")
        self.volume_value_label.setMinimumWidth(30)
        self.volume_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        bottom_row.addWidget(self.prev_button)
        bottom_row.addWidget(self.play_pause_button)
        bottom_row.addWidget(self.next_button)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.mute_button)
        bottom_row.addWidget(self.volume_slider)
        bottom_row.addWidget(self.volume_value_label)

        root.addLayout(top_row)
        root.addLayout(seek_row)
        root.addLayout(bottom_row)
        outer.addWidget(card)
        self.apply_icon_theme(theme)

    def _apply_window_flags(self, show_again: bool = True) -> None:
        # Use Window (not Tool) so Windows keeps the app icon visible on the taskbar & Alt+Tab.
        flags = Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        if show_again and was_visible:
            self.show()

    def _toggle_pin(self) -> None:
        self._always_on_top = not self._always_on_top
        self._apply_window_flags(show_again=True)
        self._refresh_pin_icon()
        self.always_on_top_toggled.emit(self._always_on_top)

    def show_at(self, x: Optional[int], y: Optional[int]) -> None:
        if x is not None and y is not None:
            pos = clamp_window_position(x, y, self.width(), self.height())
            self.move(pos)
        else:
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                geom = primary.availableGeometry()
                self.move(geom.right() - self.width() - 24, geom.bottom() - self.height() - 24)
        self.show()
        self.raise_()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("app.title"))
        self.pin_button.setToolTip(tr("mini.pin_tip"))
        self.expand_button.setToolTip(tr("mini.expand_tip"))
        self.close_button.setToolTip(tr("mini.close_tip"))
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.volume_slider.setAccessibleName(tr("player.volume_acc"))
        self._refresh_play_icon()
        self._refresh_mute_icon()
        if self._current_track is None:
            self.title_label.setText(tr("mini.no_track"))
            self.artist_label.setText(tr("player.empty_subtitle"))

    def _idle_icon_color(self) -> str:
        return "#6b7280" if self._theme == "dark" else "#9ca3af"

    def _refresh_window_controls(self) -> None:
        fg = theme_icon_color(self._theme) if self._hovered else self._idle_icon_color()
        self.expand_button.setIcon(get_icon("expand", fg, 12))
        self.close_button.setIcon(get_icon("cancel", fg, 11))
        self._refresh_pin_icon()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        self._card.set_theme(theme)
        self.cover_label.setPixmap(_make_rounded_cover_pixmap(self._raw_cover, _COVER_SIZE, _COVER_RADIUS, theme))
        fg = theme_icon_color(theme)
        self.prev_button.setIcon(get_icon("prev", fg, 14))
        self.next_button.setIcon(get_icon("next", fg, 14))
        self._refresh_window_controls()
        self._refresh_play_icon()
        self._refresh_mute_icon()

    def _refresh_pin_icon(self) -> None:
        accent = "#60a5fa" if self._theme == "dark" else "#2563eb"
        if self._always_on_top:
            color = accent if self._hovered else ("#5b8fd9" if self._theme == "dark" else "#3b82f6")
        else:
            color = theme_icon_color(self._theme) if self._hovered else self._idle_icon_color()
        self.pin_button.setIcon(get_icon("pin", color, 12))
        self.pin_button.setProperty("active", "true" if (self._always_on_top and self._hovered) else "false")
        self.pin_button.style().unpolish(self.pin_button)
        self.pin_button.style().polish(self.pin_button)

    def _refresh_play_icon(self) -> None:
        if self._is_playing:
            self.play_pause_button.setIcon(get_icon("pause", "#ffffff", 15))
            self.play_pause_button.setToolTip(tr("player.pause"))
            self.play_pause_button.setAccessibleName(tr("player.pause_acc"))
        else:
            self.play_pause_button.setIcon(get_icon("play", "#ffffff", 15))
            self.play_pause_button.setToolTip(tr("player.play"))
            self.play_pause_button.setAccessibleName(tr("player.play_acc"))

    def _refresh_mute_icon(self) -> None:
        fg = theme_icon_color(self._theme)
        self.mute_button.setIcon(get_icon("mute" if self._is_muted else "volume", fg, 14))
        self.mute_button.setToolTip(tr("player.unmute_tip") if self._is_muted else tr("player.mute_tip"))

    def update_track(self, track: Optional[TrackInfo], file_path: Optional[Path] = None) -> None:
        self._current_track = track
        if track is None:
            self.title_label.setText(tr("mini.no_track"))
            self.artist_label.setText(tr("player.empty_subtitle"))
            self._raw_cover = _extract_cover_pixmap(None, size=_COVER_SIZE * 2)
            self._accent_color = QColor("#3b82f6")
            self._card.set_accent(self._accent_color)
            self.cover_label.setPixmap(_make_rounded_cover_pixmap(self._raw_cover, _COVER_SIZE, _COVER_RADIUS, self._theme))
            return
        self.title_label.setText(track.title)
        self.artist_label.setText(track.artist or tr("common.youtube"))
        self._raw_cover = _extract_cover_pixmap(file_path, size=_COVER_SIZE * 2)
        self._accent_color = _average_color(self._raw_cover)
        self._card.set_accent(self._accent_color)
        self.cover_label.setPixmap(_make_rounded_cover_pixmap(self._raw_cover, _COVER_SIZE, _COVER_RADIUS, self._theme))

    def update_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self._is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._refresh_play_icon()

    def update_volume(self, volume: int) -> None:
        clamped = max(0, min(100, int(volume)))
        self._volume = clamped
        if clamped > 0:
            self._last_nonzero_volume = clamped
        self._is_muted = clamped <= 0
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(clamped)
        self.volume_slider.blockSignals(False)
        self.volume_value_label.setText(f"{clamped}%")
        self._refresh_mute_icon()

    def _on_volume_slider_changed(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        self._volume = clamped
        if clamped > 0:
            self._last_nonzero_volume = clamped
        self._is_muted = clamped <= 0
        self.volume_value_label.setText(f"{clamped}%")
        self._refresh_mute_icon()
        self.volume_changed.emit(clamped)

    def _on_mute_clicked(self) -> None:
        self.mute_clicked.emit()
        target = 0 if self._volume > 0 else (self._last_nonzero_volume or 80)
        self.volume_slider.setValue(target)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta_y = event.angleDelta().y()
        if delta_y != 0:
            step = 5 if delta_y > 0 else -5
            self.volume_slider.setValue(max(0, min(100, self._volume + step)))
            event.accept()
            return
        super().wheelEvent(event)

    def update_duration(self, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self.seek_slider.setRange(0, self._duration_ms)
        self.tot_time.setText(format_duration_ms(self._duration_ms))

    def update_position(self, position_ms: int) -> None:
        if self._is_user_seeking:
            return
        clamped = max(0, min(position_ms, self._duration_ms)) if self._duration_ms > 0 else max(0, position_ms)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(clamped)
        self.seek_slider.blockSignals(False)
        self.cur_time.setText(format_duration_ms(clamped))

    def update_sleep_remaining(self, seconds: int) -> None:
        if seconds <= 0:
            self.sleep_badge.hide()
            return
        text = format_sleep_remaining(seconds)
        self.sleep_badge.setText(text)
        self.sleep_badge.show()

    def _on_seek_pressed(self) -> None:
        self._is_user_seeking = True

    def _on_seek_moved(self, value: int) -> None:
        self.cur_time.setText(format_duration_ms(value))

    def _on_seek_released(self) -> None:
        target = self.seek_slider.value()
        self._is_user_seeking = False
        self.seek_requested.emit(target)

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self._card.set_hovered(True)
        self._refresh_window_controls()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._card.set_hovered(False)
        self._refresh_window_controls()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            clamped = clamp_window_position(target.x(), target.y(), self.width(), self.height())
            self.move(clamped)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            clamped = clamp_window_position(self.x(), self.y(), self.width(), self.height())
            self.move(clamped)
            self.position_moved.emit(clamped.x(), clamped.y())
            event.accept()
            return
        super().mouseReleaseEvent(event)
