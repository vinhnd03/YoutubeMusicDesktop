from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent, QPixmap
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from src.core.models import VALID_REPEAT_MODES, TrackInfo
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import ElidedLabel
from src.utils.paths import get_resource_path


class _ClickableSeekSlider(QSlider):
    """Horizontal slider that jumps directly to clicked positions without breaking drag."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            groove = self.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self
            )
            handle = self.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self
            )
            if not handle.contains(event.position().toPoint()):
                pos = int(event.position().x())
                span = max(1, groove.width() - handle.width())
                new_val = QStyle.sliderValueFromPosition(
                    self.minimum(),
                    self.maximum(),
                    pos - groove.left() - handle.width() // 2,
                    span,
                    opt.upsideDown,
                )
                self.sliderPressed.emit()
                self.setValue(new_val)
                self.sliderMoved.emit(new_val)
                self.sliderReleased.emit()
                event.accept()
                return
        super().mousePressEvent(event)


def format_duration_ms(ms: int) -> str:
    total_sec = max(0, int(ms) // 1000)
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _extract_cover_pixmap(mp3_path: Optional[Path], size: int = 64) -> QPixmap:
    pixmap = QPixmap()
    if mp3_path and mp3_path.is_file():
        try:
            from mutagen.id3 import ID3

            tags = ID3(str(mp3_path))
            apic_frames = tags.getall("APIC")
            if apic_frames:
                pixmap.loadFromData(apic_frames[0].data)
        except (Exception, OSError):
            pass

    if pixmap.isNull():
        fallback = get_resource_path("default_cover.png")
        if fallback.is_file():
            pixmap.load(str(fallback))

    if pixmap.isNull():
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.darkGray)
        return pixmap

    return pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )


class PlayerBar(QFrame):
    """Bottom audio control bar with anti-jitter seek slider and vector icon controls."""

    play_pause_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()
    prev_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    shuffle_toggled = pyqtSignal(bool)
    repeat_mode_changed = pyqtSignal(str)
    seek_requested = pyqtSignal(int)
    volume_changed = pyqtSignal(int)
    open_now_playing_requested = pyqtSignal()
    mini_player_requested = pyqtSignal()

    def __init__(
        self,
        initial_volume: int = 80,
        theme: str = "dark",
        shuffle_enabled: bool = False,
        repeat_mode: str = "off",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("playerBar")
        self._is_user_seeking = False
        self._duration_ms = 0
        self._theme = theme
        self._is_playing = False
        self._current_track: Optional[TrackInfo] = None
        self._shuffle_enabled = bool(shuffle_enabled)
        self._repeat_mode = repeat_mode if repeat_mode in VALID_REPEAT_MODES else "off"
        self._last_nonzero_volume = max(10, initial_volume)
        self._cover_cache: dict[str, QPixmap] = {}
        self._default_cover = _extract_cover_pixmap(None)

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(16)

        # Left: Cover + Track Info
        info_container = QWidget(self)
        info_layout = QHBoxLayout(info_container)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(12)

        self.cover_label = QLabel(self)
        self.cover_label.setFixedSize(64, 64)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setPixmap(self._default_cover)
        self.cover_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cover_label.setToolTip(tr("player.open_now_playing"))
        self.cover_label.mousePressEvent = self._on_cover_clicked

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        self.title_label = ElidedLabel(tr("player.no_track"), self)
        self.title_label.setObjectName("trackTitleLabel")
        self.title_label.setMinimumWidth(140)
        self.title_label.setMaximumWidth(280)
        self.title_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title_label.setToolTip(tr("player.open_now_playing"))
        self.title_label.mousePressEvent = self._on_cover_clicked

        self.artist_label = ElidedLabel(tr("player.empty_subtitle"), self)
        self.artist_label.setObjectName("mutedLabel")
        self.artist_label.setMinimumWidth(140)
        self.artist_label.setMaximumWidth(280)

        text_layout.addStretch()
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.artist_label)
        text_layout.addStretch()

        info_layout.addWidget(self.cover_label)
        info_layout.addLayout(text_layout)

        # Center: Icon Transport buttons + Anti-jitter Seek Bar
        center_layout = QVBoxLayout()
        center_layout.setSpacing(6)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)
        controls_row.addStretch()

        self.shuffle_button = QPushButton(self)
        self.shuffle_button.setObjectName("iconButton")
        self.shuffle_button.setFixedSize(34, 34)
        self.shuffle_button.setIconSize(QSize(16, 16))
        self.shuffle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shuffle_button.setAccessibleName(tr("player.shuffle"))
        self.shuffle_button.clicked.connect(self._on_shuffle_clicked)

        self.prev_button = QPushButton(self)
        self.prev_button.setObjectName("iconButton")
        self.prev_button.setFixedSize(34, 34)
        self.prev_button.setIconSize(QSize(17, 17))
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.prev_button.clicked.connect(self.prev_clicked.emit)

        self.play_pause_button = QPushButton(self)
        self.play_pause_button.setObjectName("primaryIconButton")
        self.play_pause_button.setFixedSize(40, 36)
        self.play_pause_button.setIconSize(QSize(20, 20))
        self.play_pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_pause_button.setToolTip(tr("player.play"))
        self.play_pause_button.setAccessibleName(tr("player.play_acc"))
        self.play_pause_button.clicked.connect(self.play_pause_clicked.emit)

        self.next_button = QPushButton(self)
        self.next_button.setObjectName("iconButton")
        self.next_button.setFixedSize(34, 34)
        self.next_button.setIconSize(QSize(17, 17))
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.next_button.clicked.connect(self.next_clicked.emit)

        self.stop_button = QPushButton(self)
        self.stop_button.setObjectName("iconButton")
        self.stop_button.setFixedSize(34, 34)
        self.stop_button.setIconSize(QSize(16, 16))
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setToolTip(tr("player.stop"))
        self.stop_button.setAccessibleName(tr("player.stop_acc"))
        self.stop_button.clicked.connect(self.stop_clicked.emit)

        self.repeat_button = QPushButton(self)
        self.repeat_button.setObjectName("iconButton")
        self.repeat_button.setFixedSize(34, 34)
        self.repeat_button.setIconSize(QSize(16, 16))
        self.repeat_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.repeat_button.setAccessibleName(tr("player.repeat_acc"))
        self.repeat_button.clicked.connect(self._on_repeat_clicked)

        controls_row.addWidget(self.shuffle_button)
        controls_row.addWidget(self.prev_button)
        controls_row.addWidget(self.play_pause_button)
        controls_row.addWidget(self.next_button)
        controls_row.addWidget(self.stop_button)
        controls_row.addWidget(self.repeat_button)
        controls_row.addStretch()

        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)

        self.current_time_label = QLabel("00:00", self)
        self.current_time_label.setObjectName("mutedLabel")
        self.current_time_label.setMinimumWidth(46)

        self.seek_slider = _ClickableSeekSlider(Qt.Orientation.Horizontal, self)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)

        self.total_time_label = QLabel("00:00", self)
        self.total_time_label.setObjectName("mutedLabel")
        self.total_time_label.setMinimumWidth(46)
        self.total_time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        seek_row.addWidget(self.current_time_label)
        seek_row.addWidget(self.seek_slider, stretch=1)
        seek_row.addWidget(self.total_time_label)

        center_layout.addLayout(controls_row)
        center_layout.addLayout(seek_row)

        # Right: Mute toggle icon + Volume slider
        volume_layout = QHBoxLayout()
        volume_layout.setSpacing(8)

        self.mute_button = QPushButton(self)
        self.mute_button.setObjectName("iconButton")
        self.mute_button.setFixedSize(34, 34)
        self.mute_button.setIconSize(QSize(18, 18))
        self.mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.mute_button.clicked.connect(self._toggle_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(100)
        self.volume_slider.setValue(max(0, min(100, initial_volume)))
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)

        self.volume_value_label = QLabel(f"{self.volume_slider.value()}%", self)
        self.volume_value_label.setObjectName("mutedLabel")
        self.volume_value_label.setMinimumWidth(38)

        self.mini_player_button = QPushButton(self)
        self.mini_player_button.setObjectName("iconButton")
        self.mini_player_button.setFixedSize(34, 34)
        self.mini_player_button.setIconSize(QSize(17, 17))
        self.mini_player_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mini_player_button.setToolTip(tr("mini.open_tip"))
        self.mini_player_button.setAccessibleName(tr("mini.open_tip"))
        self.mini_player_button.clicked.connect(self.mini_player_requested.emit)

        volume_layout.addWidget(self.mute_button)
        volume_layout.addWidget(self.volume_slider)
        volume_layout.addWidget(self.volume_value_label)
        volume_layout.addWidget(self.mini_player_button)

        root.addWidget(info_container)
        root.addLayout(center_layout, stretch=1)
        root.addLayout(volume_layout)
        self.apply_icon_theme(theme)

    @property
    def is_user_seeking(self) -> bool:
        return self._is_user_seeking

    def set_volume(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        if clamped > 0:
            self._last_nonzero_volume = clamped
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(clamped)
        self.volume_slider.blockSignals(False)
        self.volume_value_label.setText(f"{clamped}%")
        self._refresh_volume_icon()

    def retranslate_ui(self) -> None:
        self.cover_label.setToolTip(tr("player.open_now_playing"))
        self.shuffle_button.setAccessibleName(tr("player.shuffle"))
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.stop_button.setToolTip(tr("player.stop"))
        self.stop_button.setAccessibleName(tr("player.stop_acc"))
        self.repeat_button.setAccessibleName(tr("player.repeat_acc"))
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.mini_player_button.setToolTip(tr("mini.open_tip"))
        self.mini_player_button.setAccessibleName(tr("mini.open_tip"))
        if self._current_track is None:
            self.title_label.setText(tr("player.no_track"))
            self.title_label.setToolTip(tr("player.open_now_playing"))
            self.artist_label.setText(tr("player.empty_subtitle"))
        else:
            self.artist_label.setText(self._current_track.artist or tr("common.youtube"))
        self._refresh_play_icon()
        self._refresh_volume_icon()
        self._refresh_shuffle_ui()
        self._refresh_repeat_ui()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        self.prev_button.setIcon(get_icon("prev", fg, 17))
        self.next_button.setIcon(get_icon("next", fg, 17))
        self.stop_button.setIcon(get_icon("stop", fg, 16))
        self.mini_player_button.setIcon(get_icon("mini_player", fg, 17))
        self._refresh_play_icon()
        self._refresh_volume_icon()
        self._refresh_shuffle_ui()
        self._refresh_repeat_ui()

    def _set_active_prop(self, btn: QPushButton, active: bool) -> None:
        btn.setProperty("active", "true" if active else "false")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _accent_color(self) -> str:
        return "#60a5fa" if self._theme == "dark" else "#2563eb"

    def _refresh_shuffle_ui(self) -> None:
        color = self._accent_color() if self._shuffle_enabled else theme_icon_color(self._theme)
        self.shuffle_button.setIcon(get_icon("shuffle", color, 16))
        self._set_active_prop(self.shuffle_button, self._shuffle_enabled)
        self.shuffle_button.setToolTip(
            tr("player.shuffle_on") if self._shuffle_enabled else tr("player.shuffle_off")
        )

    def _refresh_repeat_ui(self) -> None:
        active = self._repeat_mode != "off"
        color = self._accent_color() if active else theme_icon_color(self._theme)
        icon_name = "repeat_one" if self._repeat_mode == "one" else "repeat"
        labels = {
            "off": tr("player.repeat_off_tip"),
            "all": tr("player.repeat_all_tip"),
            "one": tr("player.repeat_one_tip"),
        }
        self.repeat_button.setIcon(get_icon(icon_name, color, 16))
        self._set_active_prop(self.repeat_button, active)
        self.repeat_button.setToolTip(labels[self._repeat_mode])

    def _on_shuffle_clicked(self) -> None:
        self._shuffle_enabled = not self._shuffle_enabled
        self._refresh_shuffle_ui()
        self.shuffle_toggled.emit(self._shuffle_enabled)

    def _on_repeat_clicked(self) -> None:
        order = VALID_REPEAT_MODES
        idx = order.index(self._repeat_mode) if self._repeat_mode in order else 0
        self._repeat_mode = order[(idx + 1) % len(order)]
        self._refresh_repeat_ui()
        self.repeat_mode_changed.emit(self._repeat_mode)

    def toggle_mute(self) -> None:
        self._toggle_mute()

    def _refresh_play_icon(self) -> None:
        if self._is_playing:
            self.play_pause_button.setIcon(get_icon("pause", "#ffffff", 20))
            self.play_pause_button.setToolTip(tr("player.pause"))
            self.play_pause_button.setAccessibleName(tr("player.pause_acc"))
        else:
            self.play_pause_button.setIcon(get_icon("play", "#ffffff", 20))
            self.play_pause_button.setToolTip(tr("player.play"))
            self.play_pause_button.setAccessibleName(tr("player.play_acc"))

    def _refresh_volume_icon(self) -> None:
        fg = theme_icon_color(self._theme)
        if self.volume_slider.value() == 0:
            self.mute_button.setIcon(get_icon("mute", fg, 18))
            self.mute_button.setToolTip(tr("player.unmute_tip"))
        else:
            self.mute_button.setIcon(get_icon("volume", fg, 18))
            self.mute_button.setToolTip(tr("player.mute_tip"))

    def _get_cached_cover(self, mp3_path: Optional[Path]) -> QPixmap:
        if mp3_path is None:
            return self._default_cover
        key = str(mp3_path)
        cached = self._cover_cache.get(key)
        if cached is not None:
            return cached
        pixmap = _extract_cover_pixmap(mp3_path)
        if len(self._cover_cache) > 32:
            self._cover_cache.clear()
        self._cover_cache[key] = pixmap
        return pixmap

    def update_track(self, track: Optional[TrackInfo], mp3_path: Optional[Path] = None) -> None:
        self._current_track = track
        if track is None:
            self.title_label.setText(tr("player.no_track"))
            self.title_label.setToolTip(tr("player.open_now_playing"))
            self.artist_label.setText(tr("player.empty_subtitle"))
            self.cover_label.setPixmap(self._default_cover)
            return

        self.title_label.setText(track.title)
        self.title_label.setToolTip(track.title)
        self.artist_label.setText(track.artist or tr("common.youtube"))
        self.cover_label.setPixmap(self._get_cached_cover(mp3_path))

    def update_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self._is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._refresh_play_icon()

    def update_duration(self, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self.seek_slider.setRange(0, self._duration_ms)
        self.total_time_label.setText(format_duration_ms(self._duration_ms))

    def update_position(self, position_ms: int) -> None:
        if self._is_user_seeking:
            return
        clamped = max(0, min(position_ms, self._duration_ms)) if self._duration_ms > 0 else max(0, position_ms)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(clamped)
        self.seek_slider.blockSignals(False)
        self.current_time_label.setText(format_duration_ms(clamped))

    def _on_slider_pressed(self) -> None:
        self._is_user_seeking = True

    def _on_slider_moved(self, value: int) -> None:
        self.current_time_label.setText(format_duration_ms(value))

    def _on_slider_released(self) -> None:
        target_ms = self.seek_slider.value()
        self._is_user_seeking = False
        self.seek_requested.emit(target_ms)

    def _toggle_mute(self) -> None:
        if self.volume_slider.value() > 0:
            self._last_nonzero_volume = self.volume_slider.value()
            self.volume_slider.setValue(0)
        else:
            self.volume_slider.setValue(self._last_nonzero_volume or 80)

    def _on_cover_clicked(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.open_now_playing_requested.emit()

    def _on_volume_slider_changed(self, value: int) -> None:
        if value > 0:
            self._last_nonzero_volume = value
        self.volume_value_label.setText(f"{value}%")
        self._refresh_volume_icon()
        self.volume_changed.emit(value)
