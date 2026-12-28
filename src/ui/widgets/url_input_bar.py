from __future__ import annotations

import re

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QResizeEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QPushButton

from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import NoWheelComboBox
from src.ui.widgets.loading import IndeterminateProgressBar, LoadingSpinner

_YOUTUBE_URL_RE = re.compile(
    r"^https?://(?:(?:www|m|music)\.)?(?:youtube\.com/(?:watch\?[^\s]*v=[\w-]+|playlist\?[^\s]*list=[\w-]+|shorts/[\w-]+|live/[\w-]+)|youtu\.be/[\w-]+)",
    re.IGNORECASE,
)


def is_youtube_url(text: str) -> bool:
    """Return True if text looks like a valid YouTube video or playlist URL."""
    return bool(_YOUTUBE_URL_RE.match((text or "").strip()))


def _spinner_color(theme: str) -> str:
    return "#60a5fa" if theme == "dark" else "#ffffff"


class UrlInputBar(QFrame):
    """Top/center bar for pasting a YouTube URL and selecting audio or video mode."""

    url_submitted = pyqtSignal(str)
    mode_changed = pyqtSignal(str)
    settings_clicked = pyqtSignal()
    home_clicked = pyqtSignal()

    def __init__(self, theme: str = "dark", mode: str = "audio", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("urlBar")
        self._theme = theme
        self._video_summary = "MP4 · 1080p"
        self._busy = False
        self._auto_submit_on_paste = False
        self._prev_text = ""
        self._last_auto_submitted = ""

        self._paste_timer = QTimer(self)
        self._paste_timer.setSingleShot(True)
        self._paste_timer.setInterval(400)
        self._paste_timer.timeout.connect(self._on_paste_debounce)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.home_button = QPushButton(self)
        self.home_button.setObjectName("iconButton")
        self.home_button.setFixedSize(36, 36)
        self.home_button.setIconSize(QSize(19, 19))
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.setToolTip(tr("url_bar.home_tooltip"))
        self.home_button.setAccessibleName(tr("url_bar.home_tooltip"))
        self.home_button.clicked.connect(self.home_clicked.emit)
        self.home_button.hide()

        self.url_input = QLineEdit(self)
        self.url_input.setPlaceholderText(tr("url_bar.placeholder"))
        self.url_input.setClearButtonEnabled(True)
        self.url_input.returnPressed.connect(self._emit_url)
        self.url_input.textChanged.connect(self._on_text_changed)

        self.mode_combo = NoWheelComboBox(self)
        self.mode_combo.setMinimumWidth(124)
        self.mode_combo.addItem(tr("url_bar.mode_audio"), "audio")
        self.mode_combo.addItem(tr("url_bar.mode_video"), "video")
        idx = self.mode_combo.findData(mode if mode in ("audio", "video") else "audio")
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        self.fetch_button = QPushButton(self)
        self.fetch_button.setObjectName("primaryIconButton")
        self.fetch_button.setFixedSize(40, 36)
        self.fetch_button.setIconSize(QSize(20, 20))
        self.fetch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fetch_button.setAccessibleName(tr("url_bar.fetch_acc"))
        self.fetch_button.clicked.connect(self._emit_url)

        self.settings_button = QPushButton(self)
        self.settings_button.setObjectName("iconButton")
        self.settings_button.setFixedSize(36, 36)
        self.settings_button.setIconSize(QSize(20, 20))
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.setToolTip(tr("url_bar.settings_tooltip"))
        self.settings_button.setAccessibleName(tr("url_bar.settings_acc"))
        self.settings_button.clicked.connect(self.settings_clicked.emit)

        layout.addWidget(self.home_button)
        layout.addWidget(self.url_input, stretch=1)
        layout.addWidget(self.mode_combo)
        layout.addWidget(self.fetch_button)
        layout.addWidget(self.settings_button)

        # Overlay spinner centered inside fetch_button and 3px bar pinned along bottom edge.
        self.spinner = LoadingSpinner(size=18, color=_spinner_color(theme), parent=self.fetch_button)
        self.loading_bar = IndeterminateProgressBar(theme=theme, height=3, parent=self)
        self._layout_loading_overlays()

        self.apply_icon_theme(theme)
        self._refresh_mode_tooltip()

    @property
    def is_busy(self) -> bool:
        return self._busy

    @property
    def current_mode(self) -> str:
        return str(self.mode_combo.currentData() or "audio")

    def set_auto_submit_on_paste(self, enabled: bool) -> None:
        self._auto_submit_on_paste = bool(enabled)

    def set_home_visible(self, visible: bool) -> None:
        self.home_button.setVisible(bool(visible))

    def set_landing_style(self, is_landing: bool) -> None:
        self.setProperty("landing", "true" if is_landing else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_video_summary(self, video_format: str, video_quality: str) -> None:
        q = "Best" if str(video_quality).lower() == "best" else f"{video_quality}p"
        self._video_summary = f"{video_format.upper()} · {q}"
        self._refresh_mode_tooltip()

    def set_mode(self, mode: str) -> None:
        idx = self.mode_combo.findData(mode)
        if idx >= 0 and idx != self.mode_combo.currentIndex():
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)
            self._refresh_mode_tooltip()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        self.home_button.setIcon(get_icon("home", fg, 19))
        self.mode_combo.setItemIcon(0, get_icon("music", fg, 16))
        self.mode_combo.setItemIcon(1, get_icon("video", fg, 16))
        if not self._busy:
            self.fetch_button.setIcon(get_icon("download", "#ffffff", 20))
        self.settings_button.setIcon(get_icon("settings", fg, 20))
        self.spinner.set_color(_spinner_color(theme))
        self.loading_bar.set_theme(theme)

    def retranslate_ui(self) -> None:
        self.home_button.setToolTip(tr("url_bar.home_tooltip"))
        self.home_button.setAccessibleName(tr("url_bar.home_tooltip"))
        self.url_input.setPlaceholderText(tr("url_bar.placeholder"))
        self.mode_combo.setItemText(0, tr("url_bar.mode_audio"))
        self.mode_combo.setItemText(1, tr("url_bar.mode_video"))
        self.settings_button.setToolTip(tr("url_bar.settings_tooltip"))
        self.settings_button.setAccessibleName(tr("url_bar.settings_acc"))
        if self._busy:
            self.fetch_button.setToolTip(tr("url_bar.fetch_busy_tooltip"))
            self.fetch_button.setAccessibleName(tr("url_bar.fetch_busy_acc"))
        else:
            self.fetch_button.setAccessibleName(tr("url_bar.fetch_acc"))
            self._refresh_mode_tooltip()

    def _on_mode_changed(self) -> None:
        self._refresh_mode_tooltip()
        self.mode_changed.emit(self.current_mode)

    def _refresh_mode_tooltip(self) -> None:
        if self.current_mode == "video":
            self.mode_combo.setToolTip(tr("url_bar.mode_video_tooltip", summary=self._video_summary))
            self.fetch_button.setToolTip(tr("url_bar.fetch_video_tooltip", summary=self._video_summary))
        else:
            self.mode_combo.setToolTip(tr("url_bar.mode_audio_tooltip"))
            self.fetch_button.setToolTip(tr("url_bar.fetch_audio_tooltip"))

    def _on_text_changed(self, text: str) -> None:
        prev = self._prev_text
        self._prev_text = text
        stripped = text.strip()
        if not stripped:
            self._paste_timer.stop()
            self._last_auto_submitted = ""
            return
        if not self._auto_submit_on_paste or self._busy:
            return
        # Trigger auto-fetch only when a full valid YouTube URL was pasted/inserted at once.
        delta = len(text) - len(prev)
        if delta >= 10 and is_youtube_url(stripped) and stripped != self._last_auto_submitted:
            self._paste_timer.start()

    def _on_paste_debounce(self) -> None:
        if self._busy:
            return
        url = self.url_input.text().strip()
        if url and is_youtube_url(url) and url != self._last_auto_submitted:
            self._last_auto_submitted = url
            self.url_submitted.emit(url)

    def _emit_url(self) -> None:
        self._paste_timer.stop()
        url = self.url_input.text().strip()
        if not url:
            return
        self._last_auto_submitted = url
        self.url_submitted.emit(url)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.fetch_button.setEnabled(not busy)
        self.url_input.setEnabled(not busy)
        self.mode_combo.setEnabled(not busy)
        if busy:
            self._paste_timer.stop()
            self.fetch_button.setIcon(QIcon())
            self.fetch_button.setToolTip(tr("url_bar.fetch_busy_tooltip"))
            self.fetch_button.setAccessibleName(tr("url_bar.fetch_busy_acc"))
            self._layout_loading_overlays()
            self.spinner.start()
            self.loading_bar.start()
        else:
            self.spinner.stop()
            self.loading_bar.stop()
            self.fetch_button.setIcon(get_icon("download", "#ffffff", 20))
            self.fetch_button.setAccessibleName(tr("url_bar.fetch_acc"))
            self._refresh_mode_tooltip()

    def _layout_loading_overlays(self) -> None:
        sx = (self.fetch_button.width() - self.spinner.width()) // 2
        sy = (self.fetch_button.height() - self.spinner.height()) // 2
        self.spinner.move(sx, sy)
        bar_h = self.loading_bar.height()
        self.loading_bar.setGeometry(0, max(0, self.height() - bar_h), self.width(), bar_h)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._layout_loading_overlays()

    def clear_input(self) -> None:
        self._paste_timer.stop()
        self._last_auto_submitted = ""
        self.url_input.clear()

    def focus_input(self) -> None:
        self.url_input.setFocus()
        self.url_input.selectAll()
