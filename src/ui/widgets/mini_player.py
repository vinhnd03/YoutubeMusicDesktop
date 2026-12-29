from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QMouseEvent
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
from src.ui.widgets.player_bar import _ClickableSeekSlider, _extract_cover_pixmap, format_duration_ms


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
    expand_requested = pyqtSignal()
    hide_requested = pyqtSignal()
    always_on_top_toggled = pyqtSignal(bool)
    position_moved = pyqtSignal(int, int)

    def __init__(
        self,
        theme: str = "dark",
        always_on_top: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._always_on_top = bool(always_on_top)
        self._is_playing = False
        self._is_muted = False
        self._is_user_seeking = False
        self._duration_ms = 0
        self._drag_offset: Optional[QPoint] = None
        self._current_track: Optional[TrackInfo] = None

        self.setObjectName("miniPlayerWindow")
        self.setFixedSize(376, 134)
        self._apply_window_flags(show_again=False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = QFrame(self)
        card.setObjectName("miniPlayerCard")
        root = QVBoxLayout(card)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.cover_label = QLabel(card)
        self.cover_label.setFixedSize(56, 56)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setPixmap(_extract_cover_pixmap(None, size=56))

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self.title_label = ElidedLabel(tr("mini.no_track"), card)
        self.title_label.setObjectName("trackTitleLabel")
        self.artist_label = ElidedLabel(tr("player.empty_subtitle"), card)
        self.artist_label.setObjectName("mutedLabel")
        self.sleep_badge = QLabel("", card)
        self.sleep_badge.setObjectName("npSleepBadge")
        self.sleep_badge.hide()

        info_col.addWidget(self.title_label)
        info_col.addWidget(self.artist_label)
        info_col.addWidget(self.sleep_badge, 0, Qt.AlignmentFlag.AlignLeft)

        win_btns = QVBoxLayout()
        win_btns.setSpacing(2)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        self.pin_button = QPushButton(card)
        self.pin_button.setObjectName("iconButton")
        self.pin_button.setFixedSize(26, 26)
        self.pin_button.setIconSize(QSize(14, 14))
        self.pin_button.setToolTip(tr("mini.pin_tip"))
        self.pin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_button.clicked.connect(self._toggle_pin)

        self.expand_button = QPushButton(card)
        self.expand_button.setObjectName("iconButton")
        self.expand_button.setFixedSize(26, 26)
        self.expand_button.setIconSize(QSize(14, 14))
        self.expand_button.setToolTip(tr("mini.expand_tip"))
        self.expand_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_button.clicked.connect(self.expand_requested.emit)

        self.close_button = QPushButton(card)
        self.close_button.setObjectName("iconButton")
        self.close_button.setFixedSize(26, 26)
        self.close_button.setIconSize(QSize(14, 14))
        self.close_button.setToolTip(tr("mini.close_tip"))
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.hide_requested.emit)

        btn_row.addWidget(self.pin_button)
        btn_row.addWidget(self.expand_button)
        btn_row.addWidget(self.close_button)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(4)
        self.prev_button = QPushButton(card)
        self.prev_button.setObjectName("iconButton")
        self.prev_button.setFixedSize(28, 28)
        self.prev_button.setIconSize(QSize(15, 15))
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(self.prev_clicked.emit)

        self.play_pause_button = QPushButton(card)
        self.play_pause_button.setObjectName("primaryIconButton")
        self.play_pause_button.setFixedSize(32, 28)
        self.play_pause_button.setIconSize(QSize(16, 16))
        self.play_pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_pause_button.clicked.connect(self.play_pause_clicked.emit)

        self.next_button = QPushButton(card)
        self.next_button.setObjectName("iconButton")
        self.next_button.setFixedSize(28, 28)
        self.next_button.setIconSize(QSize(15, 15))
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.next_clicked.emit)

        self.mute_button = QPushButton(card)
        self.mute_button.setObjectName("iconButton")
        self.mute_button.setFixedSize(26, 26)
        self.mute_button.setIconSize(QSize(14, 14))
        self.mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_button.clicked.connect(self.mute_clicked.emit)

        ctrl_row.addWidget(self.prev_button)
        ctrl_row.addWidget(self.play_pause_button)
        ctrl_row.addWidget(self.next_button)
        ctrl_row.addWidget(self.mute_button)

        win_btns.addLayout(btn_row)
        win_btns.addLayout(ctrl_row)

        top_row.addWidget(self.cover_label)
        top_row.addLayout(info_col, stretch=1)
        top_row.addLayout(win_btns)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(6)
        self.cur_time = QLabel("00:00", card)
        self.cur_time.setObjectName("mutedLabel")
        self.cur_time.setMinimumWidth(38)
        self.seek_slider = _ClickableSeekSlider(Qt.Orientation.Horizontal, card)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.tot_time = QLabel("00:00", card)
        self.tot_time.setObjectName("mutedLabel")
        self.tot_time.setMinimumWidth(38)
        self.tot_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        seek_row.addWidget(self.cur_time)
        seek_row.addWidget(self.seek_slider, stretch=1)
        seek_row.addWidget(self.tot_time)

        root.addLayout(top_row)
        root.addLayout(seek_row)
        outer.addWidget(card)
        self.apply_icon_theme(theme)

    def _apply_window_flags(self, show_again: bool = True) -> None:
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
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
        self.pin_button.setToolTip(tr("mini.pin_tip"))
        self.expand_button.setToolTip(tr("mini.expand_tip"))
        self.close_button.setToolTip(tr("mini.close_tip"))
        if self._current_track is None:
            self.title_label.setText(tr("mini.no_track"))
            self.artist_label.setText(tr("player.empty_subtitle"))

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        self.prev_button.setIcon(get_icon("prev", fg, 15))
        self.next_button.setIcon(get_icon("next", fg, 15))
        self.expand_button.setIcon(get_icon("expand", fg, 14))
        self.close_button.setIcon(get_icon("cancel", fg, 13))
        self._refresh_pin_icon()
        self._refresh_play_icon()
        self._refresh_mute_icon()

    def _refresh_pin_icon(self) -> None:
        accent = "#60a5fa" if self._theme == "dark" else "#2563eb"
        color = accent if self._always_on_top else theme_icon_color(self._theme)
        self.pin_button.setIcon(get_icon("pin", color, 14))
        self.pin_button.setProperty("active", "true" if self._always_on_top else "false")
        self.pin_button.style().unpolish(self.pin_button)
        self.pin_button.style().polish(self.pin_button)

    def _refresh_play_icon(self) -> None:
        self.play_pause_button.setIcon(get_icon("pause" if self._is_playing else "play", "#ffffff", 16))

    def _refresh_mute_icon(self) -> None:
        fg = theme_icon_color(self._theme)
        self.mute_button.setIcon(get_icon("mute" if self._is_muted else "volume", fg, 14))

    def update_track(self, track: Optional[TrackInfo], file_path: Optional[Path] = None) -> None:
        self._current_track = track
        if track is None:
            self.title_label.setText(tr("mini.no_track"))
            self.artist_label.setText(tr("player.empty_subtitle"))
            self.cover_label.setPixmap(_extract_cover_pixmap(None, size=56))
            return
        self.title_label.setText(track.title)
        self.artist_label.setText(track.artist or tr("common.youtube"))
        self.cover_label.setPixmap(_extract_cover_pixmap(file_path, size=56))

    def update_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self._is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._refresh_play_icon()

    def update_volume(self, volume: int) -> None:
        self._is_muted = int(volume) <= 0
        self._refresh_mute_icon()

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

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(target)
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
