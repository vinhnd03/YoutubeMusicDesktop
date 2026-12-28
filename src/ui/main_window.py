from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QAction, QCloseEvent, QColor, QKeySequence, QLinearGradient, QPainter, QPaintEvent, QPalette, QPen, QResizeEvent, QShortcut, QShowEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.cache_service import CacheService
from src.core.config_manager import ConfigManager
from src.core.downloader import MetadataWorker, detect_js_runtimes
from src.core.local_library import LocalMediaItem, LocalScanWorker, build_local_media_item
from src.core.models import (
    LOCAL_AUDIO_EXTENSIONS,
    VALID_REPEAT_MODES,
    AppConfig,
    DownloadStatus,
    PlaylistItemRecord,
    TrackInfo,
)
from src.core.player import AudioPlayer
from src.core.queue_manager import QueueManager
from src.core.shuffle import ShuffleCycle
from src.database.download_repo import DownloadRepository
from src.database.playlist_repo import PlaylistRepository
from src.i18n import set_language, tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.local_music_panel import LocalMusicPanel
from src.ui.widgets.media_preview_panel import MediaPreviewPanel
from src.ui.widgets.now_playing_panel import NowPlayingPanel
from src.ui.widgets.player_bar import PlayerBar
from src.ui.widgets.playlist_panel import PlaylistPanel
from src.ui.widgets.queue_panel import QueuePanel
from src.ui.widgets.settings_dialog import SettingsDialog
from src.ui.widgets.url_input_bar import UrlInputBar
from src.ui.widgets.welcome_overlay import WelcomeOverlay
from src.utils.file_ops import send_to_recycle_bin
from src.utils.paths import get_ffmpeg_path, get_resource_path, get_style_path

logger = logging.getLogger("yt_music.ui")

_LANDING_MAX_BAR_WIDTH = 740
_HERO_FULL_HEIGHT = 132
_NAV_ROW_FULL_HEIGHT = 50
_TRANSITION_MS = 380


class _BrandMark(QWidget):
    """Crisp circular equalizer emblem for the Google-style landing hero."""

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setFixedSize(56, 56)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            cx, cy = self.width() * 0.5, self.height() * 0.5
            r = 25.0
            bg = QColor("#171c26") if self._theme == "dark" else QColor("#ffffff")
            border = QColor("#3b82f6") if self._theme == "dark" else QColor("#2563eb")
            border.setAlpha(135)
            p.setBrush(bg)
            p.setPen(QPen(border, 1.5))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

            grad = QLinearGradient(0, cy - 14, 0, cy + 14)
            grad.setColorAt(0.0, QColor("#60a5fa") if self._theme == "dark" else QColor("#3b82f6"))
            grad.setColorAt(1.0, QColor("#2563eb") if self._theme == "dark" else QColor("#1d4ed8"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            heights = (12.0, 22.0, 28.0, 18.0, 10.0)
            bar_w = 3.8
            gap = 3.2
            start_x = cx - (len(heights) * bar_w + (len(heights) - 1) * gap) * 0.5
            for i, bh in enumerate(heights):
                x = start_x + i * (bar_w + gap)
                p.drawRoundedRect(QRectF(x, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
        finally:
            p.end()


def _build_theme_palette(theme: str) -> QPalette:
    """Explicit palette so Windows system accent colors never leak into controls or row selections."""
    pal = QPalette()
    if theme == "dark":
        pal.setColor(QPalette.ColorRole.Window, QColor("#111318"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#e6e9ef"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#14171d"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#181c24"))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1f2430"))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#f3f4f6"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#e6e9ef"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#232833"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e6e9ef"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#1e3a5f"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#f8fafc"))
        pal.setColor(QPalette.ColorRole.Link, QColor("#60a5fa"))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6b7280"))
        if hasattr(QPalette.ColorRole, "Accent"):
            pal.setColor(QPalette.ColorRole.Accent, QColor("#2563eb"))
    else:
        pal.setColor(QPalette.ColorRole.Window, QColor("#f6f7f9"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#1f2937"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#f9fafb"))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#f9fafb"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#1f2937"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#ffffff"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#1f2937"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#dbeafe"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#1e3a8a"))
        pal.setColor(QPalette.ColorRole.Link, QColor("#2563eb"))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#9ca3af"))
        if hasattr(QPalette.ColorRole, "Accent"):
            pal.setColor(QPalette.ColorRole.Accent, QColor("#2563eb"))
    return pal


def apply_theme(app: QApplication, theme: str) -> None:
    app.setPalette(_build_theme_palette(theme))
    qss_path = get_style_path(theme)
    if qss_path.is_file():
        qss = qss_path.read_text(encoding="utf-8")
        check_url = get_resource_path("ui_check_white.png").as_posix()
        chev_down = get_resource_path(f"ui_chevron_down_{theme}.png").as_posix()
        chev_up = get_resource_path(f"ui_chevron_up_{theme}.png").as_posix()
        qss = (
            qss.replace("{{CHECK_ICON}}", check_url)
            .replace("{{CHEVRON_DOWN}}", chev_down)
            .replace("{{CHEVRON_UP}}", chev_up)
        )
        app.setStyleSheet(qss)


class MainWindow(QMainWindow):
    """Thin Control Plane shell wiring UI widgets to Data Plane services."""

    def __init__(
        self,
        app_data_dir: Path,
        config_manager: ConfigManager,
        config: AppConfig,
        repo: DownloadRepository,
        show_welcome: bool = True,
        playlist_repo: Optional[PlaylistRepository] = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("YouTube Music Desktop")
        self.resize(1040, 680)
        self.setMinimumSize(820, 520)

        self._app_data_dir = app_data_dir
        self._config_manager = config_manager
        self._config = config
        set_language(config.language)
        self._repo = repo
        self._playlist_repo = playlist_repo or PlaylistRepository(repo.db_path)
        self._cache = CacheService(repo)
        self._metadata_worker: Optional[MetadataWorker] = None
        self._local_scan_worker: Optional[LocalScanWorker] = None
        self._playlist_scan_worker: Optional[LocalScanWorker] = None
        self._playlist_scan_target_id: Optional[int] = None
        self._active_playlist_id: Optional[int] = None
        self._playing_playlist_id: Optional[int] = None
        self._current_search = ""
        self._last_submitted_url = ""
        self._playback_context = "queue"  # "queue" | "history" | "local" | "playlist"
        self._playback_playlist: list[tuple[TrackInfo, str]] = []
        self._shuffle_cycle = ShuffleCycle()
        self._view_mode = "landing"  # "landing" | "results"
        self._transition_group: Optional[QParallelAnimationGroup] = None
        self._welcome_pending = bool(show_welcome)

        # Debounce config.json disk writes while dragging the volume slider.
        self._volume_save_timer = QTimer(self)
        self._volume_save_timer.setSingleShot(True)
        self._volume_save_timer.setInterval(300)
        self._volume_save_timer.timeout.connect(lambda: self._config_manager.save(self._config))

        self._player = AudioPlayer(
            initial_volume=config.volume,
            initial_output_device_id=config.audio_output_device_id,
            parent=self,
        )
        self._queue = QueueManager(
            cache=self._cache,
            repo=self._repo,
            config_provider=lambda: self._config,
            output_dir_provider=lambda: self._config.resolve_download_dir(self._app_data_dir),
            video_output_dir_provider=lambda: self._config.resolve_video_download_dir(self._app_data_dir),
            release_file_callback=self._player.release_if_active,
            parent=self,
        )

        self._build_ui()
        self._connect_signals()
        self._setup_shortcuts()
        self._refresh_history()
        self._refresh_playlists()
        self._autoload_local_folder()
        self._apply_landing_layout_instant()
        missing_tools: list[str] = []
        if get_ffmpeg_path(self._config.ffmpeg_custom_path) is None:
            missing_tools.append("FFmpeg (ffmpeg.exe)")
        if not detect_js_runtimes():
            missing_tools.append("JS runtime (deno/node)")
        if missing_tools:
            self._status_bar.showMessage(
                tr("status.missing_tools", tools=", ".join(missing_tools)),
                15000,
            )
        else:
            self._status_bar.showMessage(tr("status.ready"))

    @property
    def view_mode(self) -> str:
        return self._view_mode

    def _build_ui(self) -> None:
        central = QWidget(self)
        self._central = central
        self._root_layout = QVBoxLayout(central)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)

        # Dynamic top spacer that pushes hero + URL bar to optical center on landing page.
        self._top_spacer = QWidget(central)
        self._top_spacer.setFixedHeight(0)

        # Hero branding shown only on Landing Page.
        self._hero_header = QWidget(central)
        self._hero_header.setObjectName("landingHero")
        hero_layout = QVBoxLayout(self._hero_header)
        hero_layout.setContentsMargins(16, 0, 16, 18)
        hero_layout.setSpacing(8)
        hero_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._brand_mark = _BrandMark(theme=self._config.theme, parent=self._hero_header)
        self._hero_title = QLabel("YouTube Music Desktop", self._hero_header)
        self._hero_title.setObjectName("landingTitle")
        self._hero_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hero_subtitle = QLabel(
            tr("landing.subtitle"),
            self._hero_header,
        )
        self._hero_subtitle.setObjectName("landingSubtitle")
        self._hero_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        hero_layout.addWidget(self._brand_mark, 0, Qt.AlignmentFlag.AlignCenter)
        hero_layout.addWidget(self._hero_title)
        hero_layout.addWidget(self._hero_subtitle)

        # URL bar wrapper with animatable side margins (centered card on landing -> full-width top bar).
        self._url_bar_wrapper = QWidget(central)
        self._url_bar_layout = QHBoxLayout(self._url_bar_wrapper)
        self._url_bar_layout.setContentsMargins(0, 0, 0, 0)
        self._url_bar_layout.setSpacing(0)

        self._url_bar = UrlInputBar(
            theme=self._config.theme,
            mode=self._config.download_mode,
            parent=self._url_bar_wrapper,
        )
        self._url_bar.set_video_summary(self._config.video_format, self._config.video_quality)
        self._url_bar.set_auto_submit_on_paste(True)
        self._url_bar_layout.addWidget(self._url_bar)

        # Quick navigation chips below URL bar on Landing Page.
        self._landing_nav_row = QWidget(central)
        self._landing_nav_row.setObjectName("landingNavRow")
        nav_layout = QHBoxLayout(self._landing_nav_row)
        nav_layout.setContentsMargins(16, 14, 16, 0)
        nav_layout.setSpacing(10)
        nav_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._chip_queue = self._make_landing_chip(tr("tab.queue"), "queue")
        self._chip_history = self._make_landing_chip(tr("tab.history_plain"), "history")
        self._chip_local = self._make_landing_chip(tr("tab.local"), "folder")
        self._chip_playlist = self._make_landing_chip(tr("tab.playlist"), "playlist")
        nav_layout.addWidget(self._chip_queue)
        nav_layout.addWidget(self._chip_history)
        nav_layout.addWidget(self._chip_local)
        nav_layout.addWidget(self._chip_playlist)

        # Results workspace: preview + queue + history + local tabs.
        self._results_container = QWidget(central)
        tab_layout = QVBoxLayout(self._results_container)
        tab_layout.setContentsMargins(14, 10, 14, 10)
        tab_layout.setSpacing(0)

        self._tabs = QTabWidget(self._results_container)
        self._tabs.setDocumentMode(False)
        self._preview_panel = MediaPreviewPanel(
            theme=self._config.theme,
            mode=self._config.download_mode,
            parent=self._tabs,
        )
        self._preview_panel.set_config(self._config)
        self._now_playing_panel = NowPlayingPanel(
            theme=self._config.theme,
            initial_volume=self._config.volume,
            shuffle_enabled=self._config.shuffle_enabled,
            repeat_mode=self._config.repeat_mode,
            parent=self._tabs,
        )
        self._queue_panel = QueuePanel(theme=self._config.theme, parent=self._tabs)
        self._history_table = HistoryTable(theme=self._config.theme, parent=self._tabs)
        self._local_panel = LocalMusicPanel(theme=self._config.theme, parent=self._tabs)
        self._playlist_panel = PlaylistPanel(theme=self._config.theme, parent=self._tabs)

        self._tabs.addTab(self._preview_panel, tr("tab.preview"))
        self._tabs.addTab(self._now_playing_panel, tr("tab.now_playing"))
        self._tabs.addTab(self._queue_panel, tr("tab.queue"))
        self._tabs.addTab(self._history_table, tr("tab.history"))
        self._tabs.addTab(self._local_panel, tr("tab.local"))
        self._tabs.addTab(self._playlist_panel, tr("tab.playlist"))
        tab_layout.addWidget(self._tabs)

        self._bottom_spacer = QWidget(central)

        self._player_bar = PlayerBar(
            initial_volume=self._config.volume,
            theme=self._config.theme,
            shuffle_enabled=self._config.shuffle_enabled,
            repeat_mode=self._config.repeat_mode,
            parent=central,
        )
        # Keep PlayerBar hidden at Landing Page until a track actually starts playing.
        self._player_bar.hide()

        self._root_layout.addWidget(self._top_spacer)
        self._root_layout.addWidget(self._hero_header)
        self._root_layout.addWidget(self._url_bar_wrapper)
        self._root_layout.addWidget(self._landing_nav_row)
        self._root_layout.addWidget(self._results_container, stretch=1)
        self._root_layout.addWidget(self._bottom_spacer, stretch=1)
        self._root_layout.addWidget(self._player_bar)
        self.setCentralWidget(central)

        self._status_bar = QStatusBar(self)
        self.setStatusBar(self._status_bar)

        self._welcome_overlay = WelcomeOverlay(theme=self._config.theme, parent=self)
        self._welcome_overlay.finished.connect(self._on_welcome_finished)

    def _make_landing_chip(self, label: str, icon_name: str) -> QPushButton:
        btn = QPushButton(label, self._landing_nav_row)
        btn.setObjectName("landingChip")
        btn.setIconSize(QSize(15, 15))
        btn.setIcon(get_icon(icon_name, theme_icon_color(self._config.theme), 16))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _compute_landing_offsets(self) -> tuple[int, int]:
        """Compute optical top offset and horizontal side margin for centered landing state."""
        available_h = max(320, self.height() - self._status_bar.sizeHint().height())
        if self._player_bar.isVisible():
            available_h = max(240, available_h - self._player_bar.height())
        content_h = _HERO_FULL_HEIGHT + 64 + _NAV_ROW_FULL_HEIGHT
        top_offset = max(28, int((available_h - content_h) * 0.42))
        side_margin = max(24, (self.width() - _LANDING_MAX_BAR_WIDTH) // 2)
        return top_offset, side_margin

    def _sync_player_bar_visibility(self) -> None:
        has_track = self._player.current_track is not None
        on_now_playing_tab = (
            self._view_mode == "results"
            and self._tabs.currentWidget() is self._now_playing_panel
        )
        self._player_bar.setVisible(has_track and not on_now_playing_tab)

    def _apply_landing_layout_instant(self) -> None:
        self._view_mode = "landing"
        self._sync_player_bar_visibility()
        top_offset, side_margin = self._compute_landing_offsets()
        self._top_spacer.setFixedHeight(top_offset)
        self._url_bar_layout.setContentsMargins(side_margin, 0, side_margin, 0)
        self._hero_header.setMaximumHeight(_HERO_FULL_HEIGHT)
        self._hero_header.setGraphicsEffect(None)
        self._hero_header.show()
        self._landing_nav_row.setMaximumHeight(_NAV_ROW_FULL_HEIGHT)
        self._landing_nav_row.setGraphicsEffect(None)
        self._landing_nav_row.show()
        self._results_container.setGraphicsEffect(None)
        self._results_container.hide()
        self._bottom_spacer.show()
        self._url_bar.set_home_visible(False)
        self._url_bar.set_landing_style(True)

    def _transition_to_results(self, target_widget: Optional[QWidget] = None, animate: bool = True) -> None:
        if target_widget is not None:
            self._tabs.setCurrentWidget(target_widget)
        if self._view_mode == "results":
            self._sync_player_bar_visibility()
            return
        self._view_mode = "results"
        self._sync_player_bar_visibility()
        self._url_bar.set_home_visible(True)
        self._url_bar.set_landing_style(False)

        if self._transition_group is not None:
            self._transition_group.stop()
            self._transition_group = None

        if not animate:
            self._top_spacer.setFixedHeight(0)
            self._url_bar_layout.setContentsMargins(0, 0, 0, 0)
            self._hero_header.hide()
            self._landing_nav_row.hide()
            self._bottom_spacer.hide()
            self._results_container.setGraphicsEffect(None)
            self._results_container.show()
            return

        start_top = self._top_spacer.height()
        start_side = self._url_bar_layout.contentsMargins().left()
        start_hero_h = self._hero_header.height() or _HERO_FULL_HEIGHT
        start_nav_h = self._landing_nav_row.height() or _NAV_ROW_FULL_HEIGHT

        hero_fx = QGraphicsOpacityEffect(self._hero_header)
        hero_fx.setOpacity(1.0)
        self._hero_header.setGraphicsEffect(hero_fx)

        nav_fx = QGraphicsOpacityEffect(self._landing_nav_row)
        nav_fx.setOpacity(1.0)
        self._landing_nav_row.setGraphicsEffect(nav_fx)

        results_fx = QGraphicsOpacityEffect(self._results_container)
        results_fx.setOpacity(0.0)
        self._results_container.setGraphicsEffect(results_fx)
        self._results_container.show()
        self._bottom_spacer.hide()

        group = QParallelAnimationGroup(self)

        top_anim = QVariantAnimation(group)
        top_anim.setDuration(_TRANSITION_MS)
        top_anim.setStartValue(start_top)
        top_anim.setEndValue(0)
        top_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        top_anim.valueChanged.connect(lambda v: self._top_spacer.setFixedHeight(int(v)))

        side_anim = QVariantAnimation(group)
        side_anim.setDuration(_TRANSITION_MS)
        side_anim.setStartValue(start_side)
        side_anim.setEndValue(0)
        side_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        side_anim.valueChanged.connect(lambda v: self._url_bar_layout.setContentsMargins(int(v), 0, int(v), 0))

        hero_h_anim = QVariantAnimation(group)
        hero_h_anim.setDuration(int(_TRANSITION_MS * 0.72))
        hero_h_anim.setStartValue(start_hero_h)
        hero_h_anim.setEndValue(0)
        hero_h_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        hero_h_anim.valueChanged.connect(lambda v: self._hero_header.setMaximumHeight(max(0, int(v))))

        hero_op_anim = QPropertyAnimation(hero_fx, b"opacity", group)
        hero_op_anim.setDuration(int(_TRANSITION_MS * 0.55))
        hero_op_anim.setStartValue(1.0)
        hero_op_anim.setEndValue(0.0)
        hero_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        nav_h_anim = QVariantAnimation(group)
        nav_h_anim.setDuration(int(_TRANSITION_MS * 0.65))
        nav_h_anim.setStartValue(start_nav_h)
        nav_h_anim.setEndValue(0)
        nav_h_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        nav_h_anim.valueChanged.connect(lambda v: self._landing_nav_row.setMaximumHeight(max(0, int(v))))

        nav_op_anim = QPropertyAnimation(nav_fx, b"opacity", group)
        nav_op_anim.setDuration(int(_TRANSITION_MS * 0.48))
        nav_op_anim.setStartValue(1.0)
        nav_op_anim.setEndValue(0.0)
        nav_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        results_op_anim = QPropertyAnimation(results_fx, b"opacity", group)
        results_op_anim.setDuration(_TRANSITION_MS)
        results_op_anim.setStartValue(0.0)
        results_op_anim.setEndValue(1.0)
        results_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        for anim in (top_anim, side_anim, hero_h_anim, hero_op_anim, nav_h_anim, nav_op_anim, results_op_anim):
            group.addAnimation(anim)

        def _cleanup() -> None:
            self._hero_header.hide()
            self._hero_header.setGraphicsEffect(None)
            self._landing_nav_row.hide()
            self._landing_nav_row.setGraphicsEffect(None)
            self._results_container.setGraphicsEffect(None)
            self._top_spacer.setFixedHeight(0)
            self._url_bar_layout.setContentsMargins(0, 0, 0, 0)
            self._transition_group = None

        group.finished.connect(_cleanup)
        self._transition_group = group
        group.start()

    def _transition_to_landing(self, animate: bool = True) -> None:
        if self._view_mode == "landing":
            return
        self._view_mode = "landing"
        self._sync_player_bar_visibility()
        self._url_bar.set_home_visible(False)
        self._url_bar.set_landing_style(True)

        if self._transition_group is not None:
            self._transition_group.stop()
            self._transition_group = None

        if not animate:
            self._apply_landing_layout_instant()
            return

        target_top, target_side = self._compute_landing_offsets()

        self._hero_header.setMaximumHeight(0)
        self._hero_header.show()
        self._landing_nav_row.setMaximumHeight(0)
        self._landing_nav_row.show()

        hero_fx = QGraphicsOpacityEffect(self._hero_header)
        hero_fx.setOpacity(0.0)
        self._hero_header.setGraphicsEffect(hero_fx)

        nav_fx = QGraphicsOpacityEffect(self._landing_nav_row)
        nav_fx.setOpacity(0.0)
        self._landing_nav_row.setGraphicsEffect(nav_fx)

        results_fx = QGraphicsOpacityEffect(self._results_container)
        results_fx.setOpacity(1.0)
        self._results_container.setGraphicsEffect(results_fx)

        group = QParallelAnimationGroup(self)

        top_anim = QVariantAnimation(group)
        top_anim.setDuration(_TRANSITION_MS)
        top_anim.setStartValue(self._top_spacer.height())
        top_anim.setEndValue(target_top)
        top_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        top_anim.valueChanged.connect(lambda v: self._top_spacer.setFixedHeight(int(v)))

        side_anim = QVariantAnimation(group)
        side_anim.setDuration(_TRANSITION_MS)
        side_anim.setStartValue(self._url_bar_layout.contentsMargins().left())
        side_anim.setEndValue(target_side)
        side_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        side_anim.valueChanged.connect(lambda v: self._url_bar_layout.setContentsMargins(int(v), 0, int(v), 0))

        hero_h_anim = QVariantAnimation(group)
        hero_h_anim.setDuration(_TRANSITION_MS)
        hero_h_anim.setStartValue(0)
        hero_h_anim.setEndValue(_HERO_FULL_HEIGHT)
        hero_h_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        hero_h_anim.valueChanged.connect(lambda v: self._hero_header.setMaximumHeight(int(v)))

        hero_op_anim = QPropertyAnimation(hero_fx, b"opacity", group)
        hero_op_anim.setDuration(_TRANSITION_MS)
        hero_op_anim.setStartValue(0.0)
        hero_op_anim.setEndValue(1.0)
        hero_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        nav_h_anim = QVariantAnimation(group)
        nav_h_anim.setDuration(_TRANSITION_MS)
        nav_h_anim.setStartValue(0)
        nav_h_anim.setEndValue(_NAV_ROW_FULL_HEIGHT)
        nav_h_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        nav_h_anim.valueChanged.connect(lambda v: self._landing_nav_row.setMaximumHeight(int(v)))

        nav_op_anim = QPropertyAnimation(nav_fx, b"opacity", group)
        nav_op_anim.setDuration(_TRANSITION_MS)
        nav_op_anim.setStartValue(0.0)
        nav_op_anim.setEndValue(1.0)
        nav_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        results_op_anim = QPropertyAnimation(results_fx, b"opacity", group)
        results_op_anim.setDuration(int(_TRANSITION_MS * 0.55))
        results_op_anim.setStartValue(1.0)
        results_op_anim.setEndValue(0.0)
        results_op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        for anim in (top_anim, side_anim, hero_h_anim, hero_op_anim, nav_h_anim, nav_op_anim, results_op_anim):
            group.addAnimation(anim)

        def _cleanup() -> None:
            self._results_container.hide()
            self._results_container.setGraphicsEffect(None)
            self._hero_header.setGraphicsEffect(None)
            self._landing_nav_row.setGraphicsEffect(None)
            self._bottom_spacer.show()
            top_o, side_m = self._compute_landing_offsets()
            self._top_spacer.setFixedHeight(top_o)
            self._url_bar_layout.setContentsMargins(side_m, 0, side_m, 0)
            self._transition_group = None
            self._url_bar.focus_input()

        group.finished.connect(_cleanup)
        self._transition_group = group
        group.start()

    def _on_welcome_finished(self) -> None:
        if self._view_mode == "landing":
            self._url_bar.focus_input()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._view_mode == "landing" and self._transition_group is None:
            top_o, side_m = self._compute_landing_offsets()
            self._top_spacer.setFixedHeight(top_o)
            self._url_bar_layout.setContentsMargins(side_m, 0, side_m, 0)
        if self._welcome_pending:
            self._welcome_pending = False
            self._welcome_overlay.setGeometry(self.rect())
            self._welcome_overlay.start()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._welcome_overlay.is_active:
            self._welcome_overlay.setGeometry(self.rect())
        if self._view_mode == "landing" and self._transition_group is None:
            top_o, side_m = self._compute_landing_offsets()
            self._top_spacer.setFixedHeight(top_o)
            self._url_bar_layout.setContentsMargins(side_m, 0, side_m, 0)

    def _connect_signals(self) -> None:
        # URL bar
        self._url_bar.url_submitted.connect(self._on_url_submitted)
        self._url_bar.mode_changed.connect(self._on_download_mode_changed)
        self._url_bar.settings_clicked.connect(self._open_settings)
        self._url_bar.home_clicked.connect(lambda: self._transition_to_landing(animate=True))

        # Landing quick-navigation chips
        self._chip_queue.clicked.connect(lambda: self._transition_to_results(self._queue_panel))
        self._chip_history.clicked.connect(lambda: self._transition_to_results(self._history_table))
        self._chip_local.clicked.connect(lambda: self._transition_to_results(self._local_panel))
        self._chip_playlist.clicked.connect(lambda: self._transition_to_results(self._playlist_panel))

        # Media Preview Panel
        self._preview_panel.download_requested.connect(self._on_preview_download_requested)
        self._preview_panel.play_requested.connect(self._play_preview_downloaded_item)
        self._preview_panel.retry_requested.connect(self._on_url_submitted)
        self._preview_panel.back_to_home_requested.connect(lambda: self._transition_to_landing(animate=True))

        # Queue Manager -> UI
        self._queue.queue_changed.connect(self._on_queue_changed)
        self._queue.task_progress.connect(
            lambda vid, pct, speed, eta: self._queue_panel.update_progress(vid, pct, speed, eta)
        )
        self._queue.task_status_message.connect(self._on_task_status_message)
        self._queue.track_ready_to_play.connect(self._on_track_ready_to_play)
        self._queue.history_updated.connect(self._refresh_history)
        self._queue.error_occurred.connect(self._show_error_toast)

        # Queue Panel -> QueueManager / Player
        self._queue_panel.play_requested.connect(lambda vid: self._play_by_video_id(vid, source="queue"))
        self._queue_panel.open_folder_requested.connect(self._open_file_folder)
        self._queue_panel.promote_requested.connect(
            lambda vid: self._queue.promote_to_front(vid, auto_play=True)
        )
        self._queue_panel.cancel_requested.connect(self._queue.cancel)
        self._queue_panel.cancel_all_requested.connect(self._on_cancel_all_queue)
        self._queue_panel.retry_requested.connect(lambda vid: self._queue.retry(vid, auto_play=False))
        self._queue_panel.clear_finished_requested.connect(self._queue.clear_finished)
        self._queue_panel.bulk_promote_requested.connect(self._on_bulk_promote_queue)
        self._queue_panel.bulk_cancel_requested.connect(self._on_bulk_cancel_queue)
        self._queue_panel.bulk_retry_requested.connect(self._on_bulk_retry_queue)
        self._queue_panel.bulk_remove_requested.connect(self._on_bulk_remove_queue)

        # History Table -> Actions
        self._history_table.search_changed.connect(self._on_search_changed)
        self._history_table.play_requested.connect(lambda vid: self._play_by_video_id(vid, source="history"))
        self._history_table.redownload_requested.connect(self._redownload_by_video_id)
        self._history_table.open_folder_requested.connect(self._open_file_folder)
        self._history_table.delete_requested.connect(self._delete_by_video_id)
        self._history_table.bulk_redownload_requested.connect(self._redownload_many_by_video_ids)
        self._history_table.bulk_delete_requested.connect(self._delete_many_by_video_ids)
        self._history_table.add_to_playlist_requested.connect(self._on_add_history_videos_to_playlist)

        # Hide bottom PlayerBar while on the dedicated Now Playing tab to avoid duplicate controls.
        self._tabs.currentChanged.connect(lambda _idx: self._sync_player_bar_visibility())

        # Local Music Panel -> Actions
        self._local_panel.folder_select_requested.connect(self._choose_local_folder)
        self._local_panel.refresh_requested.connect(self._refresh_local_folder)
        self._local_panel.open_current_folder_requested.connect(self._open_local_current_folder)
        self._local_panel.play_requested.connect(self._play_local_file)
        self._local_panel.open_file_folder_requested.connect(self._open_file_folder)
        self._local_panel.delete_requested.connect(self._delete_local_file)
        self._local_panel.bulk_delete_requested.connect(self._delete_many_local_files)
        self._local_panel.add_to_playlist_requested.connect(self._on_add_local_paths_to_playlist)

        # Playlist Panel -> Actions
        self._playlist_panel.create_playlist_requested.connect(self._create_playlist_dialog)
        self._playlist_panel.rename_playlist_requested.connect(self._rename_playlist_dialog)
        self._playlist_panel.delete_playlist_requested.connect(self._delete_playlist_dialog)
        self._playlist_panel.playlist_selected.connect(self._on_playlist_selected)
        self._playlist_panel.add_files_requested.connect(self._add_files_to_playlist_dialog)
        self._playlist_panel.add_folder_requested.connect(self._add_folder_to_playlist_dialog)
        self._playlist_panel.play_all_requested.connect(self._play_playlist_all)
        self._playlist_panel.shuffle_play_requested.connect(self._play_playlist_shuffle)
        self._playlist_panel.play_item_requested.connect(self._play_playlist_item)
        self._playlist_panel.open_file_folder_requested.connect(self._open_file_folder)
        self._playlist_panel.remove_items_requested.connect(self._remove_playlist_items)
        self._playlist_panel.reorder_items_requested.connect(self._reorder_playlist_items)

        # Player <-> PlayerBar
        self._player_bar.play_pause_clicked.connect(self._player.toggle_play_pause)
        self._player_bar.stop_clicked.connect(self._player.stop)
        self._player_bar.prev_clicked.connect(lambda: self._play_relative_track(-1))
        self._player_bar.next_clicked.connect(lambda: self._play_relative_track(1))
        self._player_bar.shuffle_toggled.connect(self._on_shuffle_toggled)
        self._player_bar.repeat_mode_changed.connect(self._on_repeat_mode_changed)
        self._player_bar.seek_requested.connect(self._player.seek)
        self._player_bar.volume_changed.connect(self._on_volume_changed)
        self._player_bar.open_now_playing_requested.connect(
            lambda: self._transition_to_results(self._now_playing_panel, animate=True)
        )

        # Now Playing Panel <-> Player
        self._now_playing_panel.play_pause_clicked.connect(self._player.toggle_play_pause)
        self._now_playing_panel.stop_clicked.connect(self._player.stop)
        self._now_playing_panel.prev_clicked.connect(lambda: self._play_relative_track(-1))
        self._now_playing_panel.next_clicked.connect(lambda: self._play_relative_track(1))
        self._now_playing_panel.shuffle_toggled.connect(self._on_shuffle_toggled)
        self._now_playing_panel.repeat_mode_changed.connect(self._on_repeat_mode_changed)
        self._now_playing_panel.seek_requested.connect(self._player.seek)
        self._now_playing_panel.volume_changed.connect(self._on_volume_changed)
        self._now_playing_panel.playback_rate_changed.connect(self._player.set_playback_rate)
        self._now_playing_panel.open_folder_requested.connect(self._open_file_folder)
        self._now_playing_panel.playlist_track_selected.connect(self._on_now_playing_track_selected)

        self._player.position_changed.connect(self._player_bar.update_position)
        self._player.position_changed.connect(self._now_playing_panel.update_position)
        self._player.duration_changed.connect(self._player_bar.update_duration)
        self._player.duration_changed.connect(self._now_playing_panel.update_duration)
        self._player.playback_state_changed.connect(self._player_bar.update_playback_state)
        self._player.playback_state_changed.connect(self._now_playing_panel.update_playback_state)
        self._player.track_changed.connect(self._on_player_track_changed)
        self._player.track_ended.connect(self._on_track_ended)
        self._player.error_occurred.connect(self._show_error_toast)

    def _setup_shortcuts(self) -> None:
        focus_action = QAction(self)
        focus_action.setShortcut(QKeySequence("Ctrl+L"))
        focus_action.triggered.connect(self._url_bar.focus_input)
        self.addAction(focus_action)

        toggle_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        toggle_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        toggle_shortcut.activated.connect(self._shortcut_toggle_play)

        back_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        back_shortcut.activated.connect(lambda: self._shortcut_seek(-5000))

        fwd_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        fwd_shortcut.activated.connect(lambda: self._shortcut_seek(5000))

        prev_shortcut = QShortcut(QKeySequence("Ctrl+Left"), self)
        prev_shortcut.activated.connect(lambda: self._shortcut_relative_track(-1))

        next_shortcut = QShortcut(QKeySequence("Ctrl+Right"), self)
        next_shortcut.activated.connect(lambda: self._shortcut_relative_track(1))

        mute_shortcut = QShortcut(QKeySequence(Qt.Key.Key_M), self)
        mute_shortcut.activated.connect(self._shortcut_toggle_mute)

        for key, handler in (
            (Qt.Key.Key_MediaPlay, self._player.toggle_play_pause),
            (Qt.Key.Key_MediaTogglePlayPause, self._player.toggle_play_pause),
            (Qt.Key.Key_MediaStop, self._player.stop),
            (Qt.Key.Key_MediaPrevious, lambda: self._play_relative_track(-1)),
            (Qt.Key.Key_MediaNext, lambda: self._play_relative_track(1)),
        ):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(handler)

    def _is_text_input_focused(self) -> bool:
        focused = QApplication.focusWidget()
        return focused is not None and focused.inherits("QLineEdit")

    def _shortcut_toggle_play(self) -> None:
        if not self._is_text_input_focused():
            self._player.toggle_play_pause()

    def _shortcut_seek(self, delta_ms: int) -> None:
        if not self._is_text_input_focused():
            self._player.seek_relative(delta_ms)

    def _shortcut_relative_track(self, direction: int) -> None:
        if not self._is_text_input_focused():
            self._play_relative_track(direction)

    def _shortcut_toggle_mute(self) -> None:
        if not self._is_text_input_focused():
            self._player_bar.toggle_mute()

    def _on_queue_changed(self, tasks: list) -> None:
        self._queue_panel.set_tasks(tasks)
        if tasks:
            self._chip_queue.setText(tr("tab.queue_count", count=len(tasks)))
        else:
            self._chip_queue.setText(tr("tab.queue"))
        self._sync_preview_download_states()
        if self._playback_context == "queue":
            self._now_playing_panel.set_playlist(self._queue.get_ready_tracks(media_type="audio"))

    def _compute_preview_download_states(self, tracks: list[TrackInfo]) -> tuple[set[str], set[str], set[str]]:
        if not tracks:
            return set(), set(), set()
        hits = self._cache.lookup_many(tracks)
        downloaded = set(hits.keys())
        downloading = {
            t.track.video_id
            for t in self._queue.tasks
            if t.status == DownloadStatus.DOWNLOADING and t.track.media_type == self._url_bar.current_mode
        }
        pending = {
            t.track.video_id
            for t in self._queue.tasks
            if t.status == DownloadStatus.PENDING and t.track.media_type == self._url_bar.current_mode
        }
        return downloaded, downloading, pending

    def _sync_preview_download_states(self) -> None:
        tracks = self._preview_panel.current_tracks
        if not tracks:
            return
        downloaded, downloading, pending = self._compute_preview_download_states(tracks)
        self._preview_panel.set_download_states(downloaded, downloading, pending)

    def _play_preview_downloaded_item(self, video_id: str) -> None:
        self._play_by_video_id(video_id, source="history")

    def _on_now_playing_track_selected(self, video_id: str) -> None:
        if video_id.startswith("local:"):
            for track, path in self._get_active_audio_playlist():
                if track.video_id == video_id:
                    self._play_context_track(track, path)
                    return
            return
        self._play_by_video_id(video_id, source=self._playback_context)

    def _on_url_submitted(self, url: str) -> None:
        cleaned = url.strip()
        if not cleaned:
            return
        if self._metadata_worker is not None and self._metadata_worker.isRunning():
            return
        self._last_submitted_url = cleaned
        self._url_bar.set_busy(True)
        self._preview_panel.set_loading(cleaned)
        self._transition_to_results(self._preview_panel, animate=True)
        self._status_bar.showMessage(tr("status.fetching_metadata"))

        self._metadata_worker = MetadataWorker(cleaned, self._config, parent=self)
        self._metadata_worker.metadata_ready.connect(self._on_metadata_ready)
        self._metadata_worker.error_occurred.connect(self._on_metadata_error)
        self._metadata_worker.finished.connect(self._on_metadata_worker_done)
        self._metadata_worker.start()

    def _on_download_mode_changed(self, mode: str) -> None:
        self._config.download_mode = mode if mode in ("audio", "video") else "audio"
        self._config_manager.save(self._config)
        self._preview_panel.set_mode(self._config.download_mode)
        self._sync_preview_download_states()
        label = tr("common.video") if self._config.download_mode == "video" else tr("common.audio_mp3")
        self._status_bar.showMessage(tr("status.mode_switched", label=label))

    def _on_metadata_ready(self, tracks: list[TrackInfo]) -> None:
        mode = self._url_bar.current_mode
        for track in tracks:
            track.media_type = mode

        downloaded, downloading, pending = self._compute_preview_download_states(tracks)
        self._preview_panel.set_tracks(
            tracks,
            mode=mode,
            downloaded_ids=downloaded,
            downloading_ids=downloading,
            pending_ids=pending,
        )
        self._transition_to_results(self._preview_panel, animate=True)
        kind_label = tr("status.kind_video") if mode == "video" else tr("status.kind_audio")
        if len(tracks) == 1:
            self._status_bar.showMessage(tr("status.metadata_single", title=tracks[0].title))
        else:
            self._status_bar.showMessage(
                tr("status.metadata_playlist", count=len(tracks), kind=kind_label)
            )

    def _on_preview_download_requested(self, tracks: list[TrackInfo], mode: str, auto_play: bool) -> None:
        if not tracks:
            return
        normalized_mode = mode if mode in ("audio", "video") else "audio"
        for track in tracks:
            track.media_type = normalized_mode

        should_auto_play = bool(auto_play) and normalized_mode == "audio"
        self._transition_to_results(self._queue_panel, animate=True)
        kind_label = tr("status.kind_video") if normalized_mode == "video" else tr("status.kind_audio")
        if len(tracks) == 1:
            self._status_bar.showMessage(
                tr("status.queued_single", kind=kind_label, title=tracks[0].title)
            )
        elif normalized_mode == "video":
            self._status_bar.showMessage(
                tr("status.queued_playlist_video", count=len(tracks), kind=kind_label)
            )
        elif should_auto_play:
            self._status_bar.showMessage(
                tr("status.queued_playlist_audio_auto", count=len(tracks), kind=kind_label)
            )
        else:
            self._status_bar.showMessage(
                tr("status.queued_playlist_audio_queue", count=len(tracks), kind=kind_label)
            )
        self._queue.enqueue_tracks(tracks, play_first=should_auto_play)

    def _on_metadata_error(self, message: str) -> None:
        self._show_error_toast(message)
        self._preview_panel.set_error(message, self._last_submitted_url)
        self._transition_to_results(self._preview_panel, animate=True)

    def _on_metadata_worker_done(self) -> None:
        self._url_bar.set_busy(False)
        if self._metadata_worker is not None:
            self._metadata_worker.deleteLater()
            self._metadata_worker = None

    def _on_task_status_message(self, video_id: str, message: str) -> None:
        self._queue_panel.update_status_message(video_id, message)
        self._status_bar.showMessage(message)

    def _on_track_ready_to_play(self, track: TrackInfo, file_path: str) -> None:
        path = Path(file_path)
        if track.media_type in ("video", "image"):
            self._open_media_externally(path)
            return
        if self._playback_context == "queue" or not self._playback_playlist:
            self._set_playback_context("queue", self._queue.get_ready_tracks(media_type="audio"))
        if self._player.load_and_play(path, track):
            self._shuffle_cycle.mark_played(track.video_id)
            self._sync_player_bar_visibility()
            self._player_bar.update_track(track, path)
            self._now_playing_panel.update_track(track, path, source_context=self._playback_context)
            self._now_playing_panel.set_playlist(self._get_active_audio_playlist())
            self._status_bar.showMessage(tr("status.playing", title=track.title))

    def _on_player_track_changed(self, track: Optional[TrackInfo]) -> None:
        vid = track.video_id if track is not None else None
        self._queue_panel.mark_playing(vid)
        self._history_table.mark_playing(vid)
        self._local_panel.mark_playing(vid)
        self._playlist_panel.mark_playing(vid)
        if track is None:
            self._now_playing_panel.update_track(None)
        self._sync_player_bar_visibility()

    def _set_playback_context(self, source: str, playlist: list[tuple[TrackInfo, str]]) -> None:
        self._playback_context = source
        self._playback_playlist = list(playlist)
        self._shuffle_cycle.reset()
        self._now_playing_panel.set_playlist(self._playback_playlist)

    def _get_active_audio_playlist(self) -> list[tuple[TrackInfo, str]]:
        if self._playback_context == "queue":
            return self._queue.get_ready_tracks(media_type="audio")
        if self._playback_context == "local":
            return [
                (item.to_track_info(), item.path)
                for item in self._local_panel.visible_items
                if item.media_type == "audio"
            ]
        if self._playback_context == "playlist" and self._playing_playlist_id is not None:
            items = self._playlist_repo.list_items(self._playing_playlist_id)
            return [
                (item.to_track_info(), item.file_path)
                for item in items
                if Path(item.file_path).is_file()
            ]
        return list(self._playback_playlist)

    def _on_shuffle_toggled(self, enabled: bool) -> None:
        self._config.shuffle_enabled = bool(enabled)
        self._config_manager.save(self._config)
        self._shuffle_cycle.reset()
        if self._config.shuffle_enabled and self._player.current_track is not None:
            self._shuffle_cycle.mark_played(self._player.current_track.video_id)
        self._player_bar._shuffle_enabled = self._config.shuffle_enabled
        self._player_bar._refresh_shuffle_ui()
        self._now_playing_panel.set_shuffle_enabled(self._config.shuffle_enabled)
        self._status_bar.showMessage(tr("status.shuffle_on" if enabled else "status.shuffle_off"))

    def _on_repeat_mode_changed(self, mode: str) -> None:
        self._config.repeat_mode = mode if mode in VALID_REPEAT_MODES else "off"
        self._config_manager.save(self._config)
        self._player_bar._repeat_mode = self._config.repeat_mode
        self._player_bar._refresh_repeat_ui()
        self._now_playing_panel.set_repeat_mode(self._config.repeat_mode)
        labels = {
            "off": tr("status.repeat_off"),
            "all": tr("status.repeat_all"),
            "one": tr("status.repeat_one"),
        }
        self._status_bar.showMessage(tr("status.repeat_changed", label=labels[self._config.repeat_mode]))

    def _play_context_track(self, track: TrackInfo, file_path: str) -> None:
        if not track.video_id.startswith("local:"):
            self._repo.record_play(track.video_id)
            self._refresh_history()
        if self._player.load_and_play(Path(file_path), track):
            self._shuffle_cycle.mark_played(track.video_id)
            self._sync_player_bar_visibility()
            self._player_bar.update_track(track, Path(file_path))
            self._now_playing_panel.update_track(track, Path(file_path), source_context=self._playback_context)
            self._now_playing_panel.set_playlist(self._get_active_audio_playlist())
            self._status_bar.showMessage(tr("status.playing", title=track.title))

    def _play_relative_track(self, direction: int, from_track_ended: bool = False) -> None:
        playlist = self._get_active_audio_playlist()
        if not playlist:
            return
        current = self._player.current_track
        current_vid = current.video_id if current is not None else None

        if from_track_ended and self._config.repeat_mode == "one" and current_vid is not None:
            for track, path in playlist:
                if track.video_id == current_vid:
                    self._play_context_track(track, path)
                    return

        playlist_ids = [track.video_id for track, _p in playlist]
        idx_by_id = {track.video_id: i for i, (track, _p) in enumerate(playlist)}
        current_idx = idx_by_id.get(current_vid, -1) if current_vid is not None else -1

        if self._config.shuffle_enabled and len(playlist) > 1:
            if direction < 0:
                prev_vid = self._shuffle_cycle.pick_prev(playlist_ids)
                if prev_vid is not None and prev_vid in idx_by_id:
                    next_track, next_path = playlist[idx_by_id[prev_vid]]
                    self._play_context_track(next_track, next_path)
                    return
            restart = (not from_track_ended) or (self._config.repeat_mode == "all")
            next_vid = self._shuffle_cycle.pick_next(
                playlist_ids,
                current_vid,
                restart_if_exhausted=restart,
            )
            if next_vid is None:
                self._status_bar.showMessage(tr("status.shuffle_finished"))
                return
            next_track, next_path = playlist[idx_by_id[next_vid]]
            self._play_context_track(next_track, next_path)
            return

        if current_idx < 0:
            target_idx = 0 if direction >= 0 else len(playlist) - 1
        else:
            raw_idx = current_idx + (1 if direction >= 0 else -1)
            if 0 <= raw_idx < len(playlist):
                target_idx = raw_idx
            elif self._config.repeat_mode == "all":
                target_idx = 0 if direction >= 0 else len(playlist) - 1
            else:
                return

        next_track, next_path = playlist[target_idx]
        self._play_context_track(next_track, next_path)

    def _open_media_externally(self, path: Path) -> None:
        if not path.is_file():
            self._show_error_toast(f"Không tìm thấy file: {path.name}")
            return
        if os.name == "nt":
            os.startfile(str(path))
            self._status_bar.showMessage(tr("status.open_external", name=path.name))
        else:
            QMessageBox.information(self, tr("dialog.file_path_title"), str(path))

    def _on_track_ended(self) -> None:
        if self._config.repeat_mode == "one":
            self._play_relative_track(0, from_track_ended=True)
            return
        if not self._config.autoplay_next:
            return
        self._play_relative_track(1, from_track_ended=True)

    def _on_cancel_all_queue(self) -> None:
        stopped = self._queue.cancel_all()
        if stopped > 0:
            self._status_bar.showMessage(tr("status.cancel_all", count=stopped))
        else:
            self._status_bar.showMessage(tr("status.cancel_all_none"))

    def _on_bulk_promote_queue(self, video_ids: list[str]) -> None:
        count = self._queue.promote_many(video_ids)
        self._status_bar.showMessage(tr("status.bulk_promote", count=count))

    def _on_bulk_cancel_queue(self, video_ids: list[str]) -> None:
        count = self._queue.cancel_many(video_ids)
        self._status_bar.showMessage(tr("status.bulk_cancel", count=count))

    def _on_bulk_retry_queue(self, video_ids: list[str]) -> None:
        count = self._queue.retry_many(video_ids)
        self._status_bar.showMessage(tr("status.bulk_retry", count=count))

    def _on_bulk_remove_queue(self, video_ids: list[str]) -> None:
        count = self._queue.remove_many(video_ids)
        self._status_bar.showMessage(tr("status.bulk_remove", count=count))

    def _on_volume_changed(self, volume: int) -> None:
        clamped = max(0, min(100, int(volume)))
        self._player.set_volume(clamped)
        self._config.volume = clamped
        self._player_bar.set_volume(clamped)
        self._now_playing_panel.set_volume(clamped)
        self._volume_save_timer.start()

    def _on_search_changed(self, text: str) -> None:
        self._current_search = text
        self._refresh_history()

    def _refresh_history(self) -> None:
        records = self._repo.search(self._current_search)
        self._history_table.set_records(records)
        self._sync_preview_download_states()
        if self._playback_context == "history":
            self._playback_playlist = [
                (
                    TrackInfo(
                        video_id=rec.video_id,
                        source_url=rec.source_url,
                        title=rec.title,
                        artist=rec.artist,
                        duration_sec=rec.duration_sec,
                        thumbnail_url=rec.thumbnail_url,
                        media_type=rec.media_type,
                    ),
                    rec.file_path,
                )
                for rec in records
                if rec.media_type == "audio"
            ]
            self._now_playing_panel.set_playlist(self._playback_playlist)

    def _build_history_audio_playlist(self) -> list[tuple[TrackInfo, str]]:
        records = self._repo.search(self._current_search)
        playlist: list[tuple[TrackInfo, str]] = []
        for rec in records:
            if rec.media_type != "audio":
                continue
            track = TrackInfo(
                video_id=rec.video_id,
                source_url=rec.source_url,
                title=rec.title,
                artist=rec.artist,
                duration_sec=rec.duration_sec,
                thumbnail_url=rec.thumbnail_url,
                media_type=rec.media_type,
            )
            playlist.append((track, rec.file_path))
        return playlist

    def _play_by_video_id(self, video_id: str, source: str = "queue") -> None:
        hit = self._cache.lookup(video_id)
        if hit is not None:
            track = TrackInfo(
                video_id=hit.record.video_id,
                source_url=hit.record.source_url,
                title=hit.record.title,
                artist=hit.record.artist,
                duration_sec=hit.record.duration_sec,
                thumbnail_url=hit.record.thumbnail_url,
                media_type=hit.record.media_type,
            )
            if track.media_type == "audio":
                if source == "history":
                    self._set_playback_context("history", self._build_history_audio_playlist())
                else:
                    self._set_playback_context("queue", self._queue.get_ready_tracks(media_type="audio"))
            self._repo.record_play(video_id)
            self._refresh_history()
            self._on_track_ready_to_play(track, str(hit.path))
            return

        rec = self._repo.get_by_video_id(video_id)
        if rec is None:
            return
        answer = QMessageBox.question(
            self,
            tr("dialog.missing_audio_title"),
            tr("dialog.missing_audio_msg", title=rec.title),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._redownload_by_video_id(video_id)

    def _redownload_by_video_id(self, video_id: str) -> None:
        rec = self._repo.get_by_video_id(video_id)
        if rec is None:
            return
        track = TrackInfo(
            video_id=rec.video_id,
            source_url=rec.source_url,
            title=rec.title,
            artist=rec.artist,
            duration_sec=rec.duration_sec,
            thumbnail_url=rec.thumbnail_url,
            playlist_id=rec.playlist_id,
            playlist_index=rec.playlist_index,
            media_type=rec.media_type,
        )
        self._tabs.setCurrentWidget(self._queue_panel)
        self._queue.enqueue_tracks([track], play_first=False, force_redownload=True)
        self._status_bar.showMessage(tr("status.redownload", title=track.title))

    def _delete_by_video_id(self, video_id: str) -> None:
        rec = self._repo.get_by_video_id(video_id)
        if rec is None:
            return

        msg = QMessageBox(self)
        msg.setWindowTitle(tr("dialog.delete_track_title"))
        msg.setText(tr("dialog.delete_track_msg", title=rec.title))
        delete_both_btn = msg.addButton(tr("dialog.delete_both_btn"), QMessageBox.ButtonRole.DestructiveRole)
        delete_db_btn = msg.addButton(tr("dialog.delete_db_only_btn"), QMessageBox.ButtonRole.ActionRole)
        cancel_btn = msg.addButton(tr("common.cancel"), QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(cancel_btn)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked == cancel_btn:
            return

        if clicked == delete_both_btn:
            file_path = Path(rec.file_path)
            if self._player.release_if_active(file_path):
                self._player_bar.update_track(None)
            if file_path.exists():
                try:
                    send_to_recycle_bin(file_path)
                except OSError as exc:
                    QMessageBox.critical(
                        self,
                        tr("dialog.trash_error_title"),
                        tr("dialog.trash_error_msg", path=file_path, error=exc),
                    )
                    return

        self._repo.delete_by_video_id(video_id)
        self._refresh_history()
        self._status_bar.showMessage(tr("status.deleted_one", title=rec.title))

    def _redownload_many_by_video_ids(self, video_ids: list[str]) -> None:
        records = self._repo.get_by_video_ids(video_ids)
        if not records:
            return
        tracks = [
            TrackInfo(
                video_id=rec.video_id,
                source_url=rec.source_url,
                title=rec.title,
                artist=rec.artist,
                duration_sec=rec.duration_sec,
                thumbnail_url=rec.thumbnail_url,
                playlist_id=rec.playlist_id,
                playlist_index=rec.playlist_index,
                media_type=rec.media_type,
            )
            for rec in records
        ]
        self._tabs.setCurrentWidget(self._queue_panel)
        self._queue.enqueue_tracks(tracks, play_first=False, force_redownload=True)
        self._status_bar.showMessage(tr("status.redownload_many", count=len(tracks)))

    def _delete_many_by_video_ids(self, video_ids: list[str]) -> None:
        records = self._repo.get_by_video_ids(video_ids)
        if not records:
            return

        msg = QMessageBox(self)
        msg.setWindowTitle(tr("dialog.delete_tracks_title"))
        msg.setText(tr("dialog.delete_tracks_msg", count=len(records)))
        delete_both_btn = msg.addButton(tr("dialog.delete_both_btn"), QMessageBox.ButtonRole.DestructiveRole)
        delete_db_btn = msg.addButton(tr("dialog.delete_db_only_btn"), QMessageBox.ButtonRole.ActionRole)
        cancel_btn = msg.addButton(tr("common.cancel"), QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(cancel_btn)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked == cancel_btn:
            return

        failed_files: list[str] = []
        deletable_ids: list[str] = []
        if clicked == delete_both_btn:
            for rec in records:
                file_path = Path(rec.file_path)
                if self._player.release_if_active(file_path):
                    self._player_bar.update_track(None)
                if file_path.exists():
                    try:
                        send_to_recycle_bin(file_path)
                    except OSError as exc:
                        failed_files.append(f"{rec.title}: {exc}")
                        continue
                deletable_ids.append(rec.video_id)
        else:
            deletable_ids = [rec.video_id for rec in records]

        deleted_count = self._repo.delete_many(deletable_ids) if deletable_ids else 0
        self._refresh_history()

        if failed_files:
            QMessageBox.warning(
                self,
                tr("dialog.trash_partial_title"),
                tr("dialog.trash_partial_msg", details="\n".join(failed_files[:8])),
            )
        self._status_bar.showMessage(tr("status.deleted_many", count=deleted_count))

    # --- Local Music Folder ---

    def _autoload_local_folder(self) -> None:
        folder = self._config.local_music_dir.strip()
        if folder and Path(folder).is_dir():
            self._scan_local_folder(folder, persist=False)

    def _choose_local_folder(self) -> None:
        start_dir = self._config.local_music_dir or str(self._config.resolve_download_dir(self._app_data_dir))
        selected = QFileDialog.getExistingDirectory(self, tr("dialog.choose_local_folder"), start_dir)
        if not selected:
            return
        self._scan_local_folder(selected, persist=True)

    def _refresh_local_folder(self) -> None:
        folder = self._local_panel.current_folder or self._config.local_music_dir
        if not folder:
            self._choose_local_folder()
            return
        if not Path(folder).is_dir():
            QMessageBox.warning(
                self, tr("dialog.folder_missing_title"), tr("dialog.folder_missing_msg", folder=folder)
            )
            return
        self._scan_local_folder(folder, persist=False)

    def _scan_local_folder(self, folder_path: str, persist: bool) -> None:
        if self._local_scan_worker is not None and self._local_scan_worker.isRunning():
            return
        if persist:
            self._config.local_music_dir = folder_path
            self._config_manager.save(self._config)
        self._local_panel.set_scanning(True)
        self._status_bar.showMessage(tr("status.local_scanning", folder=folder_path))

        self._local_scan_worker = LocalScanWorker(folder_path, parent=self)
        self._local_scan_worker.scan_completed.connect(self._on_local_scan_completed)
        self._local_scan_worker.scan_failed.connect(self._on_local_scan_failed)
        self._local_scan_worker.finished.connect(self._on_local_scan_done)
        self._local_scan_worker.start()

    def _on_local_scan_completed(self, folder_path: str, items: list[LocalMediaItem]) -> None:
        self._local_panel.set_folder(folder_path, items)
        current_track = self._player.current_track
        self._local_panel.mark_playing(current_track.video_id if current_track else None)
        self._status_bar.showMessage(tr("status.local_loaded", count=len(items), folder=folder_path))

    def _on_local_scan_failed(self, message: str) -> None:
        self._show_error_toast(message)
        QMessageBox.warning(self, tr("dialog.folder_read_error_title"), message)

    def _on_local_scan_done(self) -> None:
        self._local_panel.set_scanning(False)
        if self._local_scan_worker is not None:
            self._local_scan_worker.deleteLater()
            self._local_scan_worker = None

    def _open_local_current_folder(self) -> None:
        folder = self._local_panel.current_folder
        if not folder:
            return
        path = Path(folder)
        if os.name == "nt" and path.is_dir():
            subprocess.Popen(["explorer", str(path)])
        else:
            QMessageBox.information(self, tr("dialog.folder_path_title"), str(path))

    def _play_local_file(self, file_path: str) -> None:
        item = self._local_panel.find_item_by_path(file_path)
        target = Path(file_path)
        if not target.is_file():
            QMessageBox.warning(
                self,
                tr("dialog.file_missing_title"),
                tr("dialog.file_missing_local_msg", path=target),
            )
            return

        if item is not None and item.media_type in ("video", "image"):
            self._open_media_externally(target)
            return
        if target.suffix.lower() in (".mp4", ".webp"):
            self._open_media_externally(target)
            return

        track = item.to_track_info() if item is not None else TrackInfo(
            video_id=f"local:{os.path.normcase(str(target.resolve()))}",
            source_url=target.resolve().as_uri(),
            title=target.stem,
            media_type="audio",
        )
        local_audio = [
            (entry.to_track_info(), entry.path)
            for entry in self._local_panel.visible_items
            if entry.media_type == "audio"
        ]
        self._set_playback_context("local", local_audio)
        self._on_track_ready_to_play(track, str(target.resolve()))

    def _delete_local_file(self, file_path: str) -> None:
        target = Path(file_path)
        reply = QMessageBox.question(
            self,
            tr("dialog.trash_local_one_title"),
            tr("dialog.trash_local_one_msg", name=target.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        if self._player.release_if_active(target):
            self._player_bar.update_track(None)
        if target.exists():
            try:
                send_to_recycle_bin(target)
            except OSError as exc:
                QMessageBox.critical(
                    self,
                    tr("dialog.trash_error_title"),
                    tr("dialog.trash_error_msg", path=target, error=exc),
                )
                return

        self._refresh_local_folder()
        self._render_active_playlist()
        self._status_bar.showMessage(tr("status.local_trashed_one", name=target.name))

    def _delete_many_local_files(self, file_paths: list[str]) -> None:
        if not file_paths:
            return
        reply = QMessageBox.question(
            self,
            tr("dialog.trash_local_many_title"),
            tr("dialog.trash_local_many_msg", count=len(file_paths)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted_count = 0
        failed_files: list[str] = []
        for raw_path in file_paths:
            target = Path(raw_path)
            if self._player.release_if_active(target):
                self._player_bar.update_track(None)
            if not target.exists():
                continue
            try:
                send_to_recycle_bin(target)
                deleted_count += 1
            except OSError as exc:
                failed_files.append(f"{target.name}: {exc}")

        self._refresh_local_folder()
        self._render_active_playlist()
        if failed_files:
            QMessageBox.warning(
                self,
                tr("dialog.trash_partial_title"),
                "\n".join(failed_files[:8]),
            )
        self._status_bar.showMessage(tr("status.local_trashed_many", count=deleted_count))

    # --- Local Playlists ---

    def _build_playlist_audio_tracks(
        self,
        items: list[PlaylistItemRecord],
    ) -> list[tuple[TrackInfo, str]]:
        return [
            (item.to_track_info(), item.file_path)
            for item in items
            if Path(item.file_path).is_file()
        ]

    def _refresh_playlists(self, select_id: Optional[int] = None) -> None:
        playlists = self._playlist_repo.list_playlists()
        target_id = select_id if select_id is not None else self._active_playlist_id
        valid_ids = {pl.id for pl in playlists}
        if target_id not in valid_ids:
            target_id = playlists[0].id if playlists else None
        self._active_playlist_id = target_id
        self._playlist_panel.set_playlists(playlists, selected_id=target_id)
        self._chip_playlist.setText(
            tr("tab.playlist_count", count=len(playlists)) if playlists else tr("tab.playlist")
        )
        self._render_active_playlist()

    def _render_active_playlist(self) -> None:
        if self._active_playlist_id is None:
            self._playlist_panel.set_items(None, [], set())
            return
        pl = self._playlist_repo.get_playlist(self._active_playlist_id)
        if pl is None:
            self._active_playlist_id = None
            self._playlist_panel.set_items(None, [], set())
            return
        items = self._playlist_repo.list_items(pl.id)
        missing_ids = {item.id for item in items if not Path(item.file_path).is_file()}
        self._playlist_panel.set_items(pl, items, missing_ids=missing_ids)
        current_track = self._player.current_track
        self._playlist_panel.mark_playing(current_track.video_id if current_track else None)
        if self._playback_context == "playlist" and self._playing_playlist_id == pl.id:
            self._playback_playlist = self._build_playlist_audio_tracks(items)
            self._now_playing_panel.set_playlist(self._playback_playlist)

    def _on_playlist_selected(self, playlist_id: int) -> None:
        self._active_playlist_id = int(playlist_id)
        self._render_active_playlist()

    def _create_playlist_dialog(self) -> Optional[int]:
        name, ok = QInputDialog.getText(
            self, tr("dialog.create_playlist_title"), tr("dialog.create_playlist_label")
        )
        if not ok:
            return None
        try:
            created = self._playlist_repo.create_playlist(name)
        except ValueError as exc:
            QMessageBox.warning(self, tr("dialog.create_playlist_error_title"), str(exc))
            return None
        self._refresh_playlists(select_id=created.id)
        self._status_bar.showMessage(tr("status.playlist_created", name=created.name))
        return created.id

    def _rename_playlist_dialog(self, playlist_id: int) -> None:
        pl = self._playlist_repo.get_playlist(playlist_id)
        if pl is None:
            return
        new_name, ok = QInputDialog.getText(
            self, tr("dialog.rename_playlist_title"), tr("dialog.rename_playlist_label"), text=pl.name
        )
        if not ok or new_name.strip() == pl.name:
            return
        try:
            updated = self._playlist_repo.rename_playlist(playlist_id, new_name)
        except ValueError as exc:
            QMessageBox.warning(self, tr("dialog.rename_playlist_error_title"), str(exc))
            return
        self._refresh_playlists(select_id=updated.id)
        self._status_bar.showMessage(tr("status.playlist_renamed", name=updated.name))

    def _delete_playlist_dialog(self, playlist_id: int) -> None:
        pl = self._playlist_repo.get_playlist(playlist_id)
        if pl is None:
            return
        reply = QMessageBox.question(
            self,
            tr("dialog.delete_playlist_title"),
            tr("dialog.delete_playlist_msg", name=pl.name, count=pl.item_count),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._playlist_repo.delete_playlist(playlist_id)
        if self._playing_playlist_id == playlist_id:
            self._playing_playlist_id = None
            self._playback_playlist = []
        if self._active_playlist_id == playlist_id:
            self._active_playlist_id = None
        self._refresh_playlists()
        self._status_bar.showMessage(tr("status.playlist_deleted", name=pl.name))

    def _add_local_items_to_playlist(
        self,
        playlist_id: int,
        items: list[LocalMediaItem],
        skipped_missing: int = 0,
    ) -> None:
        audio_items = [item for item in items if item.media_type == "audio"]
        if not audio_items:
            self._status_bar.showMessage(tr("status.playlist_no_valid_audio"))
            return
        try:
            added, skipped = self._playlist_repo.add_items(playlist_id, audio_items)
        except ValueError as exc:
            QMessageBox.warning(self, tr("dialog.add_to_playlist_error_title"), str(exc))
            return
        self._refresh_playlists(select_id=playlist_id)
        notes: list[str] = []
        if skipped > 0:
            notes.append(tr("status.playlist_skip_dup", count=skipped))
        if skipped_missing > 0:
            notes.append(tr("status.playlist_skip_missing", count=skipped_missing))
        if notes:
            self._status_bar.showMessage(
                tr("status.playlist_added_notes", added=added, notes=", ".join(notes))
            )
        else:
            self._status_bar.showMessage(tr("status.playlist_added", added=added))

    def _add_files_to_playlist_dialog(self, playlist_id: int) -> None:
        exts = " ".join(f"*{ext}" for ext in LOCAL_AUDIO_EXTENSIONS)
        start_dir = self._config.local_music_dir or str(self._config.resolve_download_dir(self._app_data_dir))
        paths, _filter = QFileDialog.getOpenFileNames(
            self,
            tr("dialog.add_files_title"),
            start_dir,
            tr("dialog.add_files_filter", exts=exts),
        )
        if not paths:
            return
        allowed = set(LOCAL_AUDIO_EXTENSIONS)
        items: list[LocalMediaItem] = []
        for raw_path in paths:
            if Path(raw_path).suffix.lower() not in allowed:
                continue
            item = build_local_media_item(raw_path)
            if item is not None:
                items.append(item)
        self._add_local_items_to_playlist(playlist_id, items)

    def _add_folder_to_playlist_dialog(self, playlist_id: int) -> None:
        if self._playlist_scan_worker is not None and self._playlist_scan_worker.isRunning():
            return
        start_dir = self._config.local_music_dir or str(self._config.resolve_download_dir(self._app_data_dir))
        folder = QFileDialog.getExistingDirectory(self, tr("dialog.add_folder_title"), start_dir)
        if not folder:
            return
        self._playlist_scan_target_id = playlist_id
        self._status_bar.showMessage(tr("status.playlist_scanning", folder=folder))
        self._playlist_scan_worker = LocalScanWorker(
            folder,
            extensions=LOCAL_AUDIO_EXTENSIONS,
            parent=self,
        )
        self._playlist_scan_worker.scan_completed.connect(self._on_playlist_folder_scan_completed)
        self._playlist_scan_worker.scan_failed.connect(self._on_local_scan_failed)
        self._playlist_scan_worker.finished.connect(self._on_playlist_scan_done)
        self._playlist_scan_worker.start()

    def _on_playlist_folder_scan_completed(self, folder_path: str, items: list[LocalMediaItem]) -> None:
        target_id = self._playlist_scan_target_id
        self._playlist_scan_target_id = None
        if target_id is None:
            return
        if not items:
            self._status_bar.showMessage(tr("status.playlist_folder_empty", folder=folder_path))
            return
        self._add_local_items_to_playlist(target_id, items)

    def _on_playlist_scan_done(self) -> None:
        if self._playlist_scan_worker is not None:
            self._playlist_scan_worker.deleteLater()
            self._playlist_scan_worker = None

    def _prompt_and_add_to_playlist(
        self,
        audio_items: list[LocalMediaItem],
        skipped_missing: int = 0,
    ) -> None:
        playlists = self._playlist_repo.list_playlists()
        target_id: Optional[int] = None
        if not playlists:
            target_id = self._create_playlist_dialog()
        else:
            new_option = tr("dialog.pick_playlist_new")
            labels = [f"{pl.name} ({pl.item_count})" for pl in playlists] + [new_option]
            choice, ok = QInputDialog.getItem(
                self,
                tr("dialog.pick_playlist_title"),
                tr("dialog.pick_playlist_label", count=len(audio_items)),
                labels,
                0,
                False,
            )
            if not ok:
                return
            if choice == new_option:
                target_id = self._create_playlist_dialog()
            else:
                target_id = playlists[labels.index(choice)].id

        if target_id is not None:
            self._add_local_items_to_playlist(target_id, audio_items, skipped_missing=skipped_missing)

    def _on_add_local_paths_to_playlist(self, file_paths: list[str]) -> None:
        allowed = set(LOCAL_AUDIO_EXTENSIONS)
        audio_items: list[LocalMediaItem] = []
        for raw_path in file_paths:
            if Path(raw_path).suffix.lower() not in allowed:
                continue
            item = build_local_media_item(raw_path)
            if item is not None:
                audio_items.append(item)
        if not audio_items:
            self._status_bar.showMessage(tr("status.playlist_audio_only"))
            return
        self._prompt_and_add_to_playlist(audio_items)

    def _on_add_history_videos_to_playlist(self, video_ids: list[str]) -> None:
        records = self._repo.get_by_video_ids(video_ids)
        audio_items: list[LocalMediaItem] = []
        skipped_missing = 0
        for rec in records:
            if rec.media_type != "audio":
                continue
            file_path = Path(rec.file_path)
            if not file_path.is_file():
                skipped_missing += 1
                continue
            item = build_local_media_item(file_path)
            if item is None:
                skipped_missing += 1
                continue
            fallback_title = rec.title.strip()
            if fallback_title and (not item.title or item.title == file_path.stem):
                item.title = fallback_title
            if rec.artist.strip() and not item.artist:
                item.artist = rec.artist.strip()
            if rec.duration_sec > 0 and item.duration_sec <= 0:
                item.duration_sec = rec.duration_sec
            audio_items.append(item)

        if not audio_items:
            if skipped_missing > 0:
                self._status_bar.showMessage(tr("status.playlist_no_files_found"))
            else:
                self._status_bar.showMessage(tr("status.playlist_audio_only"))
            return
        self._prompt_and_add_to_playlist(audio_items, skipped_missing=skipped_missing)

    def _remove_playlist_items(self, playlist_id: int, item_ids: list[int]) -> None:
        removed = self._playlist_repo.remove_items(playlist_id, item_ids)
        if removed > 0:
            self._refresh_playlists(select_id=playlist_id)
            self._status_bar.showMessage(tr("status.playlist_removed", count=removed))

    def _reorder_playlist_items(self, playlist_id: int, ordered_item_ids: list[int]) -> None:
        self._playlist_repo.reorder_items(playlist_id, ordered_item_ids)
        self._render_active_playlist()

    def _play_playlist_all(self, playlist_id: int) -> None:
        items = self._playlist_repo.list_items(playlist_id)
        playable = self._build_playlist_audio_tracks(items)
        if not playable:
            QMessageBox.warning(
                self,
                tr("dialog.playlist_no_playable_title"),
                tr("dialog.playlist_no_playable_msg"),
            )
            return
        self._playing_playlist_id = playlist_id
        self._set_playback_context("playlist", playable)
        first_track, first_path = playable[0]
        self._on_track_ready_to_play(first_track, first_path)

    def _play_playlist_shuffle(self, playlist_id: int) -> None:
        items = self._playlist_repo.list_items(playlist_id)
        playable = self._build_playlist_audio_tracks(items)
        if not playable:
            QMessageBox.warning(
                self,
                tr("dialog.playlist_no_playable_title"),
                tr("dialog.playlist_no_playable_msg"),
            )
            return
        self._on_shuffle_toggled(True)
        self._playing_playlist_id = playlist_id
        self._set_playback_context("playlist", playable)
        playlist_ids = [t.video_id for t, _p in playable]
        first_vid = self._shuffle_cycle.pick_next(playlist_ids, None, restart_if_exhausted=True)
        if first_vid is None:
            return
        first_track, first_path = next((pair for pair in playable if pair[0].video_id == first_vid), playable[0])
        self._on_track_ready_to_play(first_track, first_path)

    def _play_playlist_item(self, playlist_id: int, item_id: int) -> None:
        items = self._playlist_repo.list_items(playlist_id)
        target = next((item for item in items if item.id == item_id), None)
        if target is None:
            return
        path = Path(target.file_path)
        if not path.is_file():
            reply = QMessageBox.question(
                self,
                tr("dialog.file_missing_title"),
                tr("dialog.playlist_item_missing_msg", path=path),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._remove_playlist_items(playlist_id, [item_id])
            return
        playable = self._build_playlist_audio_tracks(items)
        self._playing_playlist_id = playlist_id
        self._set_playback_context("playlist", playable)
        self._on_track_ready_to_play(target.to_track_info(), str(path.resolve()))

    def _open_file_folder(self, file_path: str) -> None:
        path = Path(file_path)
        if os.name == "nt":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif path.parent.is_dir():
                subprocess.Popen(["explorer", str(path.parent)])
        else:
            QMessageBox.information(self, tr("dialog.file_path_title"), str(path))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("app.title"))
        self._hero_subtitle.setText(tr("landing.subtitle"))
        q_count = len(self._queue.tasks)
        self._chip_queue.setText(tr("tab.queue_count", count=q_count) if q_count else tr("tab.queue"))
        self._chip_history.setText(tr("tab.history_plain"))
        self._chip_local.setText(tr("tab.local"))
        pl_count = len(self._playlist_repo.list_playlists())
        self._chip_playlist.setText(tr("tab.playlist_count", count=pl_count) if pl_count else tr("tab.playlist"))

        self._tabs.setTabText(self._tabs.indexOf(self._preview_panel), tr("tab.preview"))
        self._tabs.setTabText(self._tabs.indexOf(self._now_playing_panel), tr("tab.now_playing"))
        self._tabs.setTabText(self._tabs.indexOf(self._queue_panel), tr("tab.queue"))
        self._tabs.setTabText(self._tabs.indexOf(self._history_table), tr("tab.history"))
        self._tabs.setTabText(self._tabs.indexOf(self._local_panel), tr("tab.local"))
        self._tabs.setTabText(self._tabs.indexOf(self._playlist_panel), tr("tab.playlist"))

        self._url_bar.retranslate_ui()
        self._preview_panel.retranslate_ui()
        self._now_playing_panel.retranslate_ui()
        self._queue_panel.retranslate_ui()
        self._history_table.retranslate_ui()
        self._local_panel.retranslate_ui()
        self._playlist_panel.retranslate_ui()
        self._player_bar.retranslate_ui()
        self._welcome_overlay.update()

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._config, parent=self)
        if dialog.exec():
            new_config = dialog.to_config()
            theme_changed = new_config.theme != self._config.theme
            language_changed = new_config.language != self._config.language
            output_changed = new_config.audio_output_device_id != self._config.audio_output_device_id
            self._config = new_config
            self._config_manager.save(new_config)
            output_matched = True
            if output_changed:
                output_matched = self._player.set_output_device(new_config.audio_output_device_id)
            if language_changed:
                set_language(new_config.language)
            self._preview_panel.set_config(new_config)
            self._url_bar.set_video_summary(new_config.video_format, new_config.video_quality)
            self._url_bar.set_mode(new_config.download_mode)
            if theme_changed:
                app = QApplication.instance()
                if isinstance(app, QApplication):
                    apply_theme(app, new_config.theme)
                self._brand_mark.set_theme(new_config.theme)
                self._welcome_overlay.set_theme(new_config.theme)
                fg = theme_icon_color(new_config.theme)
                self._chip_queue.setIcon(get_icon("queue", fg, 16))
                self._chip_history.setIcon(get_icon("history", fg, 16))
                self._chip_local.setIcon(get_icon("folder", fg, 16))
                self._chip_playlist.setIcon(get_icon("playlist", fg, 16))
                self._preview_panel.apply_icon_theme(new_config.theme)
                self._now_playing_panel.apply_icon_theme(new_config.theme)
                self._url_bar.apply_icon_theme(new_config.theme)
                self._queue_panel.apply_icon_theme(new_config.theme)
                self._history_table.apply_icon_theme(new_config.theme)
                self._local_panel.apply_icon_theme(new_config.theme)
                self._playlist_panel.apply_icon_theme(new_config.theme)
                self._player_bar.apply_icon_theme(new_config.theme)
            if language_changed:
                self.retranslate_ui()
            if not output_matched:
                self._status_bar.showMessage(tr("status.audio_output_fallback"), 8000)
            else:
                self._status_bar.showMessage(tr("status.settings_saved"))

    def _show_error_toast(self, message: str) -> None:
        logger.error("UI error: %s", message)
        self._status_bar.showMessage(tr("status.error_prefix", message=message), 10000)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._welcome_overlay.stop_immediately()
        if self._transition_group is not None:
            self._transition_group.stop()
            self._transition_group = None
        self._preview_panel.cleanup()
        self._now_playing_panel.cleanup()
        if self._volume_save_timer.isActive():
            self._volume_save_timer.stop()
            self._config_manager.save(self._config)
        self._player.stop_and_unload()
        if self._metadata_worker is not None and self._metadata_worker.isRunning():
            self._metadata_worker.wait(2000)
        if self._local_scan_worker is not None and self._local_scan_worker.isRunning():
            self._local_scan_worker.wait(2000)
        if self._playlist_scan_worker is not None and self._playlist_scan_worker.isRunning():
            self._playlist_scan_worker.wait(2000)
        self._queue.shutdown(timeout_ms=3000)
        self._playlist_repo.close()
        self._repo.close()
        super().closeEvent(event)
