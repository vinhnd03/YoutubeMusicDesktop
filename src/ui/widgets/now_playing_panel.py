from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QConicalGradient,
    QCursor,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
    QShowEvent,
)
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.models import VALID_REPEAT_MODES, TrackInfo
from src.core.sleep_timer import format_sleep_remaining
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import ElidedLabel, NoWheelComboBox
from src.ui.widgets.lyrics_panel import LyricsPanel
from src.ui.widgets.player_bar import _ClickableSeekSlider, _extract_cover_pixmap, format_duration_ms
from src.ui.widgets.video_stage import VideoStage

_PLAYBACK_RATES = (0.75, 1.0, 1.25, 1.5, 2.0)
_SLEEP_OPTIONS = (
    ("np.sleep_off", 0),
    ("np.sleep_15", 15),
    ("np.sleep_30", 30),
    ("np.sleep_60", 60),
    ("np.sleep_custom", -1),
)
_SOURCE_LABEL_KEYS = {
    "queue": "np.source_queue",
    "history": "np.source_history",
    "local": "np.source_local",
    "playlist": "np.source_playlist",
}
_DISC_COVER_SIZE = 512


def _center_crop_square_pixmap(pixmap: QPixmap, size: int) -> QPixmap:
    if pixmap.isNull():
        return pixmap
    scaled = pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_off = max(0, (scaled.width() - size) // 2)
    y_off = max(0, (scaled.height() - size) // 2)
    return scaled.copy(x_off, y_off, size, size)


def _average_color(pixmap: QPixmap) -> QColor:
    if pixmap.isNull():
        return QColor("#3b82f6")
    tiny = pixmap.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    img = tiny.toImage()
    c = img.pixelColor(0, 0)
    h, s, v, _ = c.getHsv()
    if h < 0:
        return QColor("#3b82f6")
    return QColor.fromHsv(h, min(200, max(90, s)), min(240, max(150, v)))


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class _VinylDiscWidget(QWidget):
    """Smooth 60 FPS spinning picture disc with full-bleed circular album art and tonearm."""

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._angle_deg = 0.0
        self._arm_angle_deg = -18.0  # resting off-disc
        self._is_playing = False
        self._has_track = False
        self._cover_pixmap = _center_crop_square_pixmap(
            _extract_cover_pixmap(None, size=_DISC_COVER_SIZE), _DISC_COVER_SIZE
        )
        self._glow_color = QColor("#3b82f6")
        self.setMinimumSize(280, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

    @property
    def angle_deg(self) -> float:
        return self._angle_deg

    @property
    def is_animating(self) -> bool:
        return self._timer.isActive()

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def set_cover(self, pixmap: QPixmap, has_track: bool = True) -> None:
        self._has_track = has_track
        if not pixmap.isNull():
            self._cover_pixmap = _center_crop_square_pixmap(pixmap, _DISC_COVER_SIZE)
            self._glow_color = _average_color(self._cover_pixmap)
        else:
            self._cover_pixmap = _center_crop_square_pixmap(
                _extract_cover_pixmap(None, size=_DISC_COVER_SIZE), _DISC_COVER_SIZE
            )
            self._glow_color = QColor("#3b82f6")
        self.update()

    def set_playing(self, playing: bool) -> None:
        self._is_playing = bool(playing) and self._has_track
        if self.isVisible():
            self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        target_arm = 7.0 if self._is_playing else -18.0
        needs_tick = self._is_playing or abs(self._arm_angle_deg - target_arm) > 0.25
        if needs_tick and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        if self._is_playing:
            self._angle_deg = (self._angle_deg + 0.48) % 360.0
        target_arm = 7.0 if self._is_playing else -18.0
        diff = target_arm - self._arm_angle_deg
        if abs(diff) <= 0.25:
            self._arm_angle_deg = target_arm
        else:
            self._arm_angle_deg += diff * 0.14
        self.update()
        if not self._is_playing and abs(target_arm - self._arm_angle_deg) <= 0.25:
            self._timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if self._timer.isActive():
            self._timer.stop()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        try:
            w, h = float(self.width()), float(self.height())
            side = max(180.0, min(w - 28.0, h - 20.0))
            radius = side * 0.45
            cx = w * 0.47
            cy = h * 0.52

            # 1) Ambient cover-tinted glow behind the disc
            glow = QRadialGradient(QPointF(cx, cy), radius * 1.32)
            g_col = QColor(self._glow_color)
            g_col.setAlpha(72 if self._is_playing else (38 if self._theme == "dark" else 28))
            glow.setColorAt(0.0, g_col)
            glow.setColorAt(0.55, QColor(g_col.red(), g_col.green(), g_col.blue(), 18))
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, cy), radius * 1.32, radius * 1.32)

            # 2) Subtle drop shadow for physical depth
            shadow_grad = QRadialGradient(QPointF(cx, cy + radius * 0.05), radius * 1.08)
            shadow_grad.setColorAt(0.82, QColor(0, 0, 0, 120 if self._theme == "dark" else 55))
            shadow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(shadow_grad)
            p.drawEllipse(QPointF(cx, cy + radius * 0.05), radius * 1.08, radius * 1.08)

            # 3) Rotating full-bleed picture disc
            p.save()
            p.translate(cx, cy)
            p.rotate(self._angle_deg)

            art_radius = radius * 0.985
            art_rect = QRectF(-art_radius, -art_radius, art_radius * 2.0, art_radius * 2.0)

            # Base backing under clipped art
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#11151d"))
            p.drawEllipse(QPointF(0, 0), radius, radius)

            # Full-disc album artwork
            clip = QPainterPath()
            clip.addEllipse(art_rect)
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(art_rect.toRect(), self._cover_pixmap)

            # Subtle concentric vinyl micro-grooves over the artwork
            groove_start = radius * 0.28
            groove_end = radius * 0.96
            step = max(4.5, (groove_end - groove_start) / 14.0)
            r = groove_start
            groove_idx = 0
            p.setBrush(Qt.BrushStyle.NoBrush)
            while r < groove_end:
                alpha = 20 if groove_idx % 2 == 0 else 10
                p.setPen(QPen(QColor(255, 255, 255, alpha), 0.7))
                p.drawEllipse(QPointF(0, 0), r, r)
                r += step
                groove_idx += 1

            # Subtle dark vignette at outer edge for crisp rim contrast
            vignette = QRadialGradient(QPointF(0, 0), radius)
            vignette.setColorAt(0.75, QColor(0, 0, 0, 0))
            vignette.setColorAt(1.0, QColor(0, 0, 0, 82))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(vignette)
            p.drawEllipse(art_rect)

            # Rotating diagonal light sheen across the disc surface
            sheen = QConicalGradient(QPointF(0, 0), 35.0)
            sheen.setColorAt(0.00, QColor(255, 255, 255, 0))
            sheen.setColorAt(0.08, QColor(255, 255, 255, 34))
            sheen.setColorAt(0.16, QColor(255, 255, 255, 0))
            sheen.setColorAt(0.50, QColor(255, 255, 255, 0))
            sheen.setColorAt(0.58, QColor(255, 255, 255, 26))
            sheen.setColorAt(0.66, QColor(255, 255, 255, 0))
            sheen.setColorAt(1.00, QColor(255, 255, 255, 0))
            p.setBrush(sheen)
            p.drawEllipse(art_rect)
            p.restore()

            # Crisp thin metallic outer border
            rim_color = QColor("#e2e8f0" if self._theme == "dark" else "#94a3b8")
            rim_color.setAlpha(155)
            p.setPen(QPen(rim_color, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(0, 0), radius, radius)

            # Translucent inner collar + spindle hole
            collar_r = max(12.0, radius * 0.11)
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.2))
            p.setBrush(QColor(15, 23, 42, 70))
            p.drawEllipse(QPointF(0, 0), collar_r, collar_r)

            spindle_r = max(6.0, radius * 0.055)
            p.setPen(QPen(QColor(255, 255, 255, 140), 1.4))
            p.setBrush(QColor("#111318" if self._theme == "dark" else "#f6f7f9"))
            p.drawEllipse(QPointF(0, 0), spindle_r, spindle_r)
            p.restore()

            # 4) Pivoting tonearm
            pivot_x = cx + radius * 0.95
            pivot_y = cy - radius * 0.72
            arm_len = radius * 1.15
            p.save()
            p.translate(pivot_x, pivot_y)
            p.rotate(self._arm_angle_deg)

            arm_grad = QLinearGradient(-3, 0, 3, 0)
            if self._theme == "dark":
                arm_grad.setColorAt(0.0, QColor("#64748b"))
                arm_grad.setColorAt(0.5, QColor("#e2e8f0"))
                arm_grad.setColorAt(1.0, QColor("#475569"))
            else:
                arm_grad.setColorAt(0.0, QColor("#64748b"))
                arm_grad.setColorAt(0.5, QColor("#cbd5e1"))
                arm_grad.setColorAt(1.0, QColor("#334155"))

            # Arm shadow
            p.setPen(QPen(QColor(0, 0, 0, 55), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(2, 4), QPointF(-arm_len * 0.08 + 2, arm_len * 0.76 + 4))

            # Arm shaft
            p.setPen(QPen(arm_grad, 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(0, 0), QPointF(0, arm_len * 0.70))
            p.drawLine(QPointF(0, arm_len * 0.70), QPointF(-arm_len * 0.14, arm_len * 0.85))

            # Cartridge headshell
            p.save()
            p.translate(-arm_len * 0.14, arm_len * 0.85)
            p.rotate(math.degrees(math.atan2(0.14, 0.15)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1e293b" if self._theme == "dark" else "#334155"))
            p.drawRoundedRect(QRectF(-5.5, -2.0, 11.0, 19.0), 2.5, 2.5)
            p.setBrush(QColor("#3b82f6"))
            p.drawRect(QRectF(-3.0, 11.0, 6.0, 2.4))
            p.restore()

            # Pivot base
            p.setPen(QPen(QColor("#475569"), 1.6))
            p.setBrush(QColor("#1e2430" if self._theme == "dark" else "#e2e8f0"))
            p.drawEllipse(QPointF(0, 0), 15.0, 15.0)
            p.setBrush(QColor("#94a3b8"))
            p.drawEllipse(QPointF(0, 0), 6.0, 6.0)
            p.restore()
        finally:
            p.end()


class NowPlayingPanel(QWidget):
    """Dedicated Now Playing tab featuring a full-bleed spinning picture disc, volume, and Up Next list."""

    play_pause_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()
    prev_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    shuffle_toggled = pyqtSignal(bool)
    repeat_mode_changed = pyqtSignal(str)
    seek_requested = pyqtSignal(int)
    volume_changed = pyqtSignal(int)
    playback_rate_changed = pyqtSignal(float)
    open_folder_requested = pyqtSignal(str)  # file_path
    playlist_track_selected = pyqtSignal(str)  # video_id
    mini_player_requested = pyqtSignal()
    eq_requested = pyqtSignal()
    edit_metadata_requested = pyqtSignal(str)  # file_path
    open_video_external_requested = pyqtSignal(str)  # file_path
    sleep_minutes_requested = pyqtSignal(int)  # 0 = off, >0 = minutes
    sleep_custom_requested = pyqtSignal()
    lyrics_refresh_requested = pyqtSignal()
    lyrics_manual_loaded = pyqtSignal(object)

    def __init__(
        self,
        theme: str = "dark",
        initial_volume: int = 80,
        shuffle_enabled: bool = False,
        repeat_mode: str = "off",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("nowPlayingPanel")
        self._theme = theme
        self._is_playing = False
        self._is_user_seeking = False
        self._duration_ms = 0
        self._shuffle_enabled = bool(shuffle_enabled)
        self._repeat_mode = repeat_mode if repeat_mode in VALID_REPEAT_MODES else "off"
        self._last_nonzero_volume = max(10, int(initial_volume))
        self._current_track: Optional[TrackInfo] = None
        self._current_path: Optional[Path] = None
        self._current_source_context = "queue"
        self._playlist_entries: list[tuple[TrackInfo, str]] = []
        self._sleep_remaining_sec = 0

        self._sleep_timer = QTimer(self)
        self._sleep_timer.setInterval(1000)
        self._sleep_timer.timeout.connect(self._on_sleep_tick)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(18)
        self._root_layout = root

        # Left column: Spinning Picture Disc / Embedded Video Stage
        stage_card = QFrame(self)
        stage_card.setObjectName("nowPlayingStageCard")
        stage_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._stage_card = stage_card
        stage_layout = QVBoxLayout(stage_card)
        stage_layout.setContentsMargins(14, 14, 14, 14)
        stage_layout.setSpacing(10)

        self.stage_stack = QStackedWidget(stage_card)
        self.vinyl_disc = _VinylDiscWidget(theme=theme, parent=self.stage_stack)
        self.video_stage = VideoStage(theme=theme, parent=self.stage_stack)
        self.video_stage.open_external_requested.connect(self.open_video_external_requested.emit)
        self.stage_stack.addWidget(self.vinyl_disc)
        self.stage_stack.addWidget(self.video_stage)
        stage_layout.addWidget(self.stage_stack, stretch=1)

        self._stage_hint_label = QLabel(tr("np.stage_idle"), stage_card)
        self._stage_hint_label.setObjectName("mutedLabel")
        self._stage_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        stage_layout.addWidget(self._stage_hint_label)

        # Right column: Track Info + Controls + Up Next queue
        right_col = QVBoxLayout()
        right_col.setSpacing(12)
        self._right_col = right_col
        self._is_video_mode = False

        # Track Info Card
        info_card = QFrame(self)
        info_card.setObjectName("nowPlayingInfoCard")
        info_card.setMinimumWidth(404)
        info_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(18, 12, 18, 12)
        info_layout.setSpacing(6)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self.source_badge = QLabel(tr("np.source_idle"), info_card)
        self.source_badge.setObjectName("previewModeBadge")
        self.format_badge = QLabel("MP3", info_card)
        self.format_badge.setObjectName("queueTypeBadge")
        self.format_badge.setProperty("media", "audio")
        self.format_badge.hide()
        badge_row.addWidget(self.source_badge)
        badge_row.addWidget(self.format_badge)
        badge_row.addStretch()

        self.sleep_status_badge = QLabel("", info_card)
        self.sleep_status_badge.setObjectName("npSleepBadge")
        self.sleep_status_badge.hide()
        badge_row.addWidget(self.sleep_status_badge)

        self.edit_meta_button = QPushButton(info_card)
        self.edit_meta_button.setObjectName("iconButton")
        self.edit_meta_button.setFixedSize(30, 30)
        self.edit_meta_button.setIconSize(QSize(15, 15))
        self.edit_meta_button.setToolTip(tr("meta.action_edit"))
        self.edit_meta_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_meta_button.setEnabled(False)
        self.edit_meta_button.clicked.connect(self._emit_edit_metadata)
        badge_row.addWidget(self.edit_meta_button)

        self.title_label = ElidedLabel(tr("np.no_track_title"), info_card)
        self.title_label.setObjectName("npTrackTitle")
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.artist_label = ElidedLabel(tr("np.no_track_artist"), info_card)
        self.artist_label.setObjectName("npTrackArtist")

        # Seek slider + times
        seek_layout = QVBoxLayout()
        seek_layout.setSpacing(4)
        self.seek_slider = _ClickableSeekSlider(Qt.Orientation.Horizontal, info_card)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)

        time_row = QHBoxLayout()
        self.current_time_label = QLabel("00:00", info_card)
        self.current_time_label.setObjectName("mutedLabel")
        self.current_time_label.setMinimumSize(44, 18)
        self.total_time_label = QLabel("00:00", info_card)
        self.total_time_label.setObjectName("mutedLabel")
        self.total_time_label.setMinimumSize(44, 18)
        self.total_time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        time_row.addWidget(self.current_time_label)
        time_row.addStretch()
        time_row.addWidget(self.total_time_label)

        seek_layout.addWidget(self.seek_slider)
        seek_layout.addLayout(time_row)

        # Primary transport controls
        transport_row = QHBoxLayout()
        transport_row.setSpacing(10)
        transport_row.addStretch()

        self.shuffle_button = QPushButton(info_card)
        self.shuffle_button.setObjectName("iconButton")
        self.shuffle_button.setFixedSize(36, 36)
        self.shuffle_button.setIconSize(QSize(17, 17))
        self.shuffle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shuffle_button.setAccessibleName(tr("player.shuffle"))
        self.shuffle_button.clicked.connect(lambda: self.shuffle_toggled.emit(not self._shuffle_enabled))

        self.prev_button = QPushButton(info_card)
        self.prev_button.setObjectName("iconButton")
        self.prev_button.setFixedSize(40, 40)
        self.prev_button.setIconSize(QSize(19, 19))
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.prev_button.clicked.connect(self.prev_clicked.emit)

        self.play_pause_button = QPushButton(info_card)
        self.play_pause_button.setObjectName("npPlayButton")
        self.play_pause_button.setFixedSize(54, 54)
        self.play_pause_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.play_pause_button.setIconSize(QSize(24, 24))
        self.play_pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_pause_button.setToolTip(tr("player.play"))
        self.play_pause_button.setAccessibleName(tr("player.play_acc"))
        self.play_pause_button.clicked.connect(self.play_pause_clicked.emit)

        self.next_button = QPushButton(info_card)
        self.next_button.setObjectName("iconButton")
        self.next_button.setFixedSize(40, 40)
        self.next_button.setIconSize(QSize(19, 19))
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.next_button.clicked.connect(self.next_clicked.emit)

        self.repeat_button = QPushButton(info_card)
        self.repeat_button.setObjectName("iconButton")
        self.repeat_button.setFixedSize(36, 36)
        self.repeat_button.setIconSize(QSize(17, 17))
        self.repeat_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.repeat_button.setAccessibleName(tr("player.repeat_acc"))
        self.repeat_button.clicked.connect(self._on_repeat_clicked)

        transport_row.addWidget(self.shuffle_button)
        transport_row.addWidget(self.prev_button)
        transport_row.addWidget(self.play_pause_button)
        transport_row.addWidget(self.next_button)
        transport_row.addWidget(self.repeat_button)
        transport_row.addStretch()

        # Utility rows (split cleanly across 2 rows so nothing clips at minimum window width)
        tools_row_1 = QHBoxLayout()
        tools_row_1.setSpacing(6)

        self._speed_label = QLabel(tr("np.speed_label"), info_card)
        self._speed_label.setObjectName("mutedLabel")
        self.speed_combo = NoWheelComboBox(info_card)
        self.speed_combo.setMinimumWidth(78)
        for rate in _PLAYBACK_RATES:
            label = "1.0x" if rate == 1.0 else f"{rate:g}x"
            self.speed_combo.addItem(label, rate)
        self.speed_combo.setCurrentIndex(_PLAYBACK_RATES.index(1.0))
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)

        self.sleep_combo = NoWheelComboBox(info_card)
        self.sleep_combo.setMinimumWidth(148)
        for key, mins in _SLEEP_OPTIONS:
            self.sleep_combo.addItem(tr(key), mins)
        self.sleep_combo.setToolTip(tr("np.sleep_tip"))
        self.sleep_combo.currentIndexChanged.connect(self._on_sleep_option_changed)

        self.eq_button = QPushButton(tr("eq.button"), info_card)
        self.eq_button.setObjectName("queueToolbarBtn")
        self.eq_button.setIconSize(QSize(14, 14))
        self.eq_button.setToolTip(tr("eq.button_tip"))
        self.eq_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eq_button.clicked.connect(self.eq_requested.emit)

        tools_row_1.addWidget(self._speed_label)
        tools_row_1.addWidget(self.speed_combo)
        tools_row_1.addWidget(self.sleep_combo)
        tools_row_1.addStretch()
        tools_row_1.addWidget(self.eq_button)

        tools_row_2 = QHBoxLayout()
        tools_row_2.setSpacing(6)

        self.mute_button = QPushButton(info_card)
        self.mute_button.setObjectName("iconButton")
        self.mute_button.setFixedSize(32, 32)
        self.mute_button.setIconSize(QSize(18, 18))
        self.mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.mute_button.clicked.connect(self.toggle_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, info_card)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(92)
        self.volume_slider.setValue(max(0, min(100, int(initial_volume))))
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)

        self.volume_value_label = QLabel(f"{self.volume_slider.value()}%", info_card)
        self.volume_value_label.setObjectName("mutedLabel")
        self.volume_value_label.setMinimumWidth(38)

        self.mini_player_button = QPushButton(info_card)
        self.mini_player_button.setObjectName("iconButton")
        self.mini_player_button.setFixedSize(32, 32)
        self.mini_player_button.setIconSize(QSize(16, 16))
        self.mini_player_button.setToolTip(tr("mini.open_tip"))
        self.mini_player_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mini_player_button.clicked.connect(self.mini_player_requested.emit)

        self.open_folder_button = QPushButton(tr("common.open_folder"), info_card)
        self.open_folder_button.setObjectName("queueToolbarBtn")
        self.open_folder_button.setIconSize(QSize(14, 14))
        self.open_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self._emit_open_folder)

        tools_row_2.addWidget(self.mute_button)
        tools_row_2.addWidget(self.volume_slider)
        tools_row_2.addWidget(self.volume_value_label)
        tools_row_2.addStretch()
        tools_row_2.addWidget(self.mini_player_button)
        tools_row_2.addWidget(self.open_folder_button)

        info_layout.addLayout(badge_row)
        info_layout.addWidget(self.title_label)
        info_layout.addWidget(self.artist_label)
        info_layout.addSpacing(4)
        info_layout.addLayout(seek_layout)
        info_layout.addLayout(transport_row)
        info_layout.addLayout(tools_row_1)
        info_layout.addLayout(tools_row_2)

        # Up Next / Lyrics Switchable Card
        queue_card = QFrame(self)
        queue_card.setObjectName("nowPlayingInfoCard")
        queue_layout = QVBoxLayout(queue_card)
        queue_layout.setContentsMargins(14, 12, 14, 12)
        queue_layout.setSpacing(8)

        q_header = QHBoxLayout()
        q_header.setSpacing(6)
        self.pane_up_next_btn = QPushButton(tr("np.pane_up_next"), queue_card)
        self.pane_up_next_btn.setObjectName("queueFilterChip")
        self.pane_up_next_btn.setCheckable(True)
        self.pane_up_next_btn.setChecked(True)
        self.pane_up_next_btn.setProperty("active", "true")
        self.pane_up_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pane_up_next_btn.clicked.connect(lambda: self._switch_right_pane(0))

        self.pane_lyrics_btn = QPushButton(tr("np.pane_lyrics"), queue_card)
        self.pane_lyrics_btn.setObjectName("queueFilterChip")
        self.pane_lyrics_btn.setCheckable(True)
        self.pane_lyrics_btn.setChecked(False)
        self.pane_lyrics_btn.setProperty("active", "false")
        self.pane_lyrics_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pane_lyrics_btn.clicked.connect(lambda: self._switch_right_pane(1))

        self._queue_count_label = QLabel(tr("np.up_next_count", count=0), queue_card)
        self._queue_count_label.setObjectName("mutedLabel")
        q_header.addWidget(self.pane_up_next_btn)
        q_header.addWidget(self.pane_lyrics_btn)
        q_header.addStretch()
        q_header.addWidget(self._queue_count_label)

        self._right_pane_stack = QStackedWidget(queue_card)
        self.up_next_list = QListWidget(self._right_pane_stack)
        self.up_next_list.setObjectName("npUpNextList")
        self.up_next_list.setMinimumHeight(72)
        self.up_next_list.setAlternatingRowColors(True)
        self.up_next_list.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.up_next_list.itemClicked.connect(self._on_up_next_clicked)

        self.lyrics_panel = LyricsPanel(theme=theme, parent=self._right_pane_stack)
        self.lyrics_panel.setMinimumHeight(72)
        self.lyrics_panel.seek_requested.connect(self.seek_requested.emit)
        self.lyrics_panel.refresh_requested.connect(self.lyrics_refresh_requested.emit)
        self.lyrics_panel.manual_lyrics_loaded.connect(self.lyrics_manual_loaded.emit)

        self._right_pane_stack.addWidget(self.up_next_list)
        self._right_pane_stack.addWidget(self.lyrics_panel)

        queue_layout.addLayout(q_header)
        queue_layout.addWidget(self._right_pane_stack, stretch=1)

        right_col.addWidget(info_card, 0)
        right_col.addWidget(queue_card, stretch=1)

        root.addWidget(stage_card, stretch=4)
        root.addLayout(right_col, stretch=6)
        self._apply_stage_balance(is_video=False)

        self.apply_icon_theme(theme)

    def _apply_stage_balance(self, is_video: bool) -> None:
        self._is_video_mode = bool(is_video)
        if self._is_video_mode:
            # Give 16:9 video widescreen priority (~65/35) while keeping controls comfortably wide.
            self._root_layout.setStretchFactor(self._stage_card, 13)
            self._root_layout.setStretchFactor(self._right_col, 7)
            self._stage_hint_label.hide()
            self._stage_card.layout().setContentsMargins(10, 10, 10, 10)  # type: ignore[union-attr]
        else:
            # Square vinyl disc looks balanced at 40/60.
            self._root_layout.setStretchFactor(self._stage_card, 4)
            self._root_layout.setStretchFactor(self._right_col, 6)
            self._stage_hint_label.show()
            self._stage_card.layout().setContentsMargins(14, 14, 14, 14)  # type: ignore[union-attr]

    def _sync_stage_status_text(self) -> None:
        if self._current_track is None:
            text = tr("np.stage_idle")
        else:
            text = tr("np.stage_playing") if self._is_playing else tr("np.stage_paused")
        self._stage_hint_label.setText(text)
        self.video_stage.set_status_text(text)

    @property
    def sleep_remaining_sec(self) -> int:
        return self._sleep_remaining_sec

    def set_volume(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        if clamped > 0:
            self._last_nonzero_volume = clamped
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(clamped)
        self.volume_slider.blockSignals(False)
        self.volume_value_label.setText(f"{clamped}%")
        self._refresh_volume_icon()

    def toggle_mute(self) -> None:
        if self.volume_slider.value() > 0:
            self._last_nonzero_volume = self.volume_slider.value()
            self.volume_slider.setValue(0)
        else:
            self.volume_slider.setValue(self._last_nonzero_volume or 80)

    def _on_volume_slider_changed(self, value: int) -> None:
        if value > 0:
            self._last_nonzero_volume = value
        self.volume_value_label.setText(f"{value}%")
        self._refresh_volume_icon()
        self.volume_changed.emit(value)

    def _refresh_volume_icon(self) -> None:
        fg = theme_icon_color(self._theme)
        if self.volume_slider.value() == 0:
            self.mute_button.setIcon(get_icon("mute", fg, 18))
            self.mute_button.setToolTip(tr("player.unmute_tip"))
        else:
            self.mute_button.setIcon(get_icon("volume", fg, 18))
            self.mute_button.setToolTip(tr("player.mute_tip"))

    def retranslate_ui(self) -> None:
        self._speed_label.setText(tr("np.speed_label"))
        self.seek_slider.setToolTip(tr("player.seek_tip"))
        self.shuffle_button.setAccessibleName(tr("player.shuffle"))
        self.prev_button.setToolTip(tr("player.prev"))
        self.prev_button.setAccessibleName(tr("player.prev_acc"))
        self.next_button.setToolTip(tr("player.next"))
        self.next_button.setAccessibleName(tr("player.next_acc"))
        self.repeat_button.setAccessibleName(tr("player.repeat_acc"))
        self.mute_button.setAccessibleName(tr("player.volume_acc"))
        self.volume_slider.setToolTip(tr("player.volume_tip"))
        self.open_folder_button.setText(tr("common.open_folder"))
        self.edit_meta_button.setToolTip(tr("meta.action_edit"))
        self.eq_button.setText(tr("eq.button"))
        self.eq_button.setToolTip(tr("eq.button_tip"))
        self.mini_player_button.setToolTip(tr("mini.open_tip"))
        self.sleep_combo.setToolTip(tr("np.sleep_tip"))
        for idx, (key, _mins) in enumerate(_SLEEP_OPTIONS):
            self.sleep_combo.setItemText(idx, tr(key))
        self.pane_up_next_btn.setText(tr("np.pane_up_next"))
        self.pane_lyrics_btn.setText(tr("np.pane_lyrics"))
        self._queue_count_label.setText(tr("np.up_next_count", count=len(self._playlist_entries)))
        self.lyrics_panel.retranslate_ui()
        self.video_stage.retranslate_ui()
        if self._sleep_remaining_sec > 0:
            self._update_sleep_badge()

        if self._current_track is None:
            self.source_badge.setText(tr("np.source_idle"))
            self.title_label.setText(tr("np.no_track_title"))
            self.artist_label.setText(tr("np.no_track_artist"))
        else:
            src_key = _SOURCE_LABEL_KEYS.get(self._current_source_context, "np.source_queue")
            self.source_badge.setText(tr(src_key).upper())
            self.artist_label.setText(self._current_track.artist or tr("common.youtube"))
        self._sync_stage_status_text()

        self._refresh_play_icon()
        self._refresh_volume_icon()
        self.set_shuffle_enabled(self._shuffle_enabled)
        self.set_repeat_mode(self._repeat_mode)

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        self.vinyl_disc.set_theme(theme)
        self.lyrics_panel.apply_icon_theme(theme)
        self.video_stage.apply_icon_theme(theme)
        fg = theme_icon_color(theme)
        self.prev_button.setIcon(get_icon("prev", fg, 19))
        self.next_button.setIcon(get_icon("next", fg, 19))
        self.open_folder_button.setIcon(get_icon("folder", fg, 14))
        self.edit_meta_button.setIcon(get_icon("edit", fg, 15))
        self.eq_button.setIcon(get_icon("eq", fg, 14))
        self.mini_player_button.setIcon(get_icon("mini_player", fg, 16))
        self._refresh_play_icon()
        self._refresh_volume_icon()
        self.set_shuffle_enabled(self._shuffle_enabled)
        self.set_repeat_mode(self._repeat_mode)
        self._refresh_up_next_highlight()

    def update_track(
        self,
        track: Optional[TrackInfo],
        file_path: Optional[Path] = None,
        source_context: str = "queue",
    ) -> None:
        self._current_track = track
        self._current_path = file_path
        self._current_source_context = source_context

        if track is None:
            self.source_badge.setText(tr("np.source_idle"))
            self.format_badge.hide()
            self.title_label.setText(tr("np.no_track_title"))
            self.artist_label.setText(tr("np.no_track_artist"))
            self._stage_hint_label.setText(tr("np.stage_idle"))
            self.open_folder_button.setEnabled(False)
            self.edit_meta_button.setEnabled(False)
            self.stage_stack.setCurrentIndex(0)
            self._apply_stage_balance(is_video=False)
            self.video_stage.set_current_file(None)
            self.vinyl_disc.set_cover(_extract_cover_pixmap(None, size=_DISC_COVER_SIZE), has_track=False)
            self.vinyl_disc.set_playing(False)
            self._sync_stage_status_text()
            self.lyrics_panel.set_empty(not_found=False)
            self.update_duration(0)
            self.update_position(0)
            self._refresh_up_next_highlight()
            return

        src_key = _SOURCE_LABEL_KEYS.get(source_context, "np.source_queue")
        self.source_badge.setText(tr(src_key).upper())
        ext = file_path.suffix.lstrip(".").upper() if file_path is not None else "MP3"
        self.format_badge.setText(ext or "MP3")
        is_video = track.media_type == "video" or ext in ("MP4", "MKV", "WEBM")
        self.format_badge.setProperty("media", "video" if is_video else "audio")
        _repolish(self.format_badge)
        self.format_badge.show()

        self.title_label.setText(track.title)
        self.artist_label.setText(track.artist or tr("common.youtube"))
        has_file = file_path is not None and file_path.exists()
        self.open_folder_button.setEnabled(has_file)
        self.edit_meta_button.setEnabled(has_file)

        if is_video:
            self.stage_stack.setCurrentIndex(1)
            self._apply_stage_balance(is_video=True)
            self.video_stage.set_current_file(file_path)
            self.vinyl_disc.set_playing(False)
        else:
            self.stage_stack.setCurrentIndex(0)
            self._apply_stage_balance(is_video=False)
            self.video_stage.exit_fullscreen()
            self.video_stage.set_current_file(None)
            cover = _extract_cover_pixmap(file_path, size=_DISC_COVER_SIZE)
            self.vinyl_disc.set_cover(cover, has_track=True)
            self.vinyl_disc.set_playing(self._is_playing)
        self._sync_stage_status_text()
        self._refresh_up_next_highlight()

    def update_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self._is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._refresh_play_icon()
        self.vinyl_disc.set_playing(self._is_playing)
        self._sync_stage_status_text()

    def update_duration(self, duration_ms: int) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self.seek_slider.setRange(0, self._duration_ms)
        self.total_time_label.setText(format_duration_ms(self._duration_ms))

    def update_position(self, position_ms: int) -> None:
        self.lyrics_panel.update_position(position_ms)
        if self._is_user_seeking:
            return
        clamped = max(0, min(position_ms, self._duration_ms)) if self._duration_ms > 0 else max(0, position_ms)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(clamped)
        self.seek_slider.blockSignals(False)
        self.current_time_label.setText(format_duration_ms(clamped))

    def set_shuffle_enabled(self, enabled: bool) -> None:
        self._shuffle_enabled = bool(enabled)
        accent = "#60a5fa" if self._theme == "dark" else "#2563eb"
        color = accent if self._shuffle_enabled else theme_icon_color(self._theme)
        self.shuffle_button.setIcon(get_icon("shuffle", color, 17))
        self.shuffle_button.setProperty("active", "true" if self._shuffle_enabled else "false")
        _repolish(self.shuffle_button)
        self.shuffle_button.setToolTip(
            tr("player.shuffle_on") if self._shuffle_enabled else tr("player.shuffle_off")
        )

    def set_repeat_mode(self, mode: str) -> None:
        self._repeat_mode = mode if mode in VALID_REPEAT_MODES else "off"
        active = self._repeat_mode != "off"
        accent = "#60a5fa" if self._theme == "dark" else "#2563eb"
        color = accent if active else theme_icon_color(self._theme)
        icon_name = "repeat_one" if self._repeat_mode == "one" else "repeat"
        labels = {
            "off": tr("np.repeat_off"),
            "all": tr("np.repeat_all"),
            "one": tr("np.repeat_one"),
        }
        self.repeat_button.setIcon(get_icon(icon_name, color, 17))
        self.repeat_button.setProperty("active", "true" if active else "false")
        _repolish(self.repeat_button)
        self.repeat_button.setToolTip(labels[self._repeat_mode])

    def set_playlist(self, entries: list[tuple[TrackInfo, str]]) -> None:
        self._playlist_entries = list(entries)
        self._queue_count_label.setText(tr("np.up_next_count", count=len(self._playlist_entries)))
        self.up_next_list.clear()
        for idx, (track, _path) in enumerate(self._playlist_entries, start=1):
            dur = format_duration_ms(track.duration_sec * 1000) if track.duration_sec > 0 else "—"
            artist = track.artist or tr("common.youtube")
            text = f"{idx:02d}.  {track.title}  —  {artist}  ({dur})"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, track.video_id)
            item.setToolTip(f"{track.title}\n{artist}")
            self.up_next_list.addItem(item)
        self._refresh_up_next_highlight()

    def _refresh_up_next_highlight(self) -> None:
        current_vid = self._current_track.video_id if self._current_track is not None else None
        accent = QColor("#60a5fa" if self._theme == "dark" else "#1d4ed8")
        normal = QColor("#e6e9ef" if self._theme == "dark" else "#1f2937")
        for i in range(self.up_next_list.count()):
            item = self.up_next_list.item(i)
            is_curr = current_vid is not None and item.data(Qt.ItemDataRole.UserRole) == current_vid
            font = item.font()
            font.setBold(is_curr)
            item.setFont(font)
            item.setForeground(accent if is_curr else normal)
            if is_curr:
                self.up_next_list.setCurrentRow(i)

    def _refresh_play_icon(self) -> None:
        if self._is_playing:
            self.play_pause_button.setIcon(get_icon("pause", "#ffffff", 24))
            self.play_pause_button.setToolTip(tr("player.pause"))
            self.play_pause_button.setAccessibleName(tr("player.pause_acc"))
        else:
            self.play_pause_button.setIcon(get_icon("play", "#ffffff", 24))
            self.play_pause_button.setToolTip(tr("player.play"))
            self.play_pause_button.setAccessibleName(tr("player.play_acc"))

    def _on_repeat_clicked(self) -> None:
        order = VALID_REPEAT_MODES
        idx = order.index(self._repeat_mode) if self._repeat_mode in order else 0
        next_mode = order[(idx + 1) % len(order)]
        self.repeat_mode_changed.emit(next_mode)

    def _on_speed_changed(self, _index: int) -> None:
        rate = float(self.speed_combo.currentData() or 1.0)
        self.playback_rate_changed.emit(rate)

    def update_sleep_remaining(self, seconds: int) -> None:
        self._sleep_remaining_sec = max(0, int(seconds))
        if self._sleep_remaining_sec <= 0:
            self.sleep_status_badge.hide()
            self.sleep_combo.blockSignals(True)
            self.sleep_combo.setCurrentIndex(0)
            self.sleep_combo.blockSignals(False)
            return
        self._update_sleep_badge()

    def _on_sleep_option_changed(self, _index: int) -> None:
        mins = int(self.sleep_combo.currentData() or 0)
        if mins == -1:
            self.sleep_custom_requested.emit()
            return
        self._sleep_remaining_sec = mins * 60
        if mins <= 0:
            self._sleep_timer.stop()
            self.sleep_status_badge.hide()
        else:
            self._update_sleep_badge()
            self._sleep_timer.start()
        self.sleep_minutes_requested.emit(mins)

    def _on_sleep_tick(self) -> None:
        if self._sleep_remaining_sec <= 1:
            self._sleep_timer.stop()
            self._sleep_remaining_sec = 0
            self.sleep_status_badge.hide()
            self.sleep_combo.blockSignals(True)
            self.sleep_combo.setCurrentIndex(0)
            self.sleep_combo.blockSignals(False)
            if self._is_playing:
                self.play_pause_clicked.emit()
            return
        self._sleep_remaining_sec -= 1
        self._update_sleep_badge()

    def _update_sleep_badge(self) -> None:
        if self._sleep_remaining_sec >= 3600:
            hours, rem = divmod(self._sleep_remaining_sec, 3600)
            mins, secs = divmod(rem, 60)
            self.sleep_status_badge.setText(tr("np.sleep_badge_hms", h=hours, m=mins, s=secs))
        else:
            mins, secs = divmod(max(0, self._sleep_remaining_sec), 60)
            self.sleep_status_badge.setText(tr("np.sleep_badge", mins=mins, secs=secs))
        self.sleep_status_badge.show()

    def _switch_right_pane(self, index: int) -> None:
        self._right_pane_stack.setCurrentIndex(index)
        up_active = index == 0
        self.pane_up_next_btn.setChecked(up_active)
        self.pane_up_next_btn.setProperty("active", "true" if up_active else "false")
        self.pane_lyrics_btn.setChecked(not up_active)
        self.pane_lyrics_btn.setProperty("active", "false" if up_active else "true")
        _repolish(self.pane_up_next_btn)
        _repolish(self.pane_lyrics_btn)
        self._queue_count_label.setVisible(up_active)

    def _emit_edit_metadata(self) -> None:
        if self._current_path is not None:
            self.edit_metadata_requested.emit(str(self._current_path))

    def set_custom_sleep_label(self, minutes: int) -> None:
        self.sleep_combo.blockSignals(True)
        try:
            custom_idx = self.sleep_combo.findData(-1)
            if custom_idx >= 0:
                self.sleep_combo.setItemText(custom_idx, tr("np.sleep_custom_item", mins=minutes))
                self.sleep_combo.setCurrentIndex(custom_idx)
        finally:
            self.sleep_combo.blockSignals(False)

    def stop_local_sleep_timer(self) -> None:
        """Stop panel-local fallback timer when MainWindow's shared controller manages it."""
        self._sleep_timer.stop()

    def _on_slider_pressed(self) -> None:
        self._is_user_seeking = True

    def _on_slider_moved(self, value: int) -> None:
        self.current_time_label.setText(format_duration_ms(value))

    def _on_slider_released(self) -> None:
        target_ms = self.seek_slider.value()
        self._is_user_seeking = False
        self.seek_requested.emit(target_ms)

    def _emit_open_folder(self) -> None:
        if self._current_path is not None:
            self.open_folder_requested.emit(str(self._current_path))

    def _on_up_next_clicked(self, item: QListWidgetItem) -> None:
        vid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(vid, str) and vid:
            self.playlist_track_selected.emit(vid)

    def cleanup(self) -> None:
        self._sleep_timer.stop()
        if self.vinyl_disc._timer.isActive():
            self.vinyl_disc._timer.stop()
