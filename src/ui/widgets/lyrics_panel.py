from __future__ import annotations

import time
from typing import Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QCursor
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.lyrics_service import LyricsDocument, active_lyric_index, parse_lyrics_file
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color

_SOURCE_KEY = {
    "local": "lyrics.source_local",
    "cache": "lyrics.source_cache",
    "youtube": "lyrics.source_youtube",
    "lrclib": "lyrics.source_lrclib",
    "manual": "lyrics.source_manual",
}


class LyricsPanel(QWidget):
    """Synchronized lyrics view with auto-scroll, click-to-seek, timing offset, and import."""

    seek_requested = pyqtSignal(int)
    refresh_requested = pyqtSignal()
    manual_lyrics_loaded = pyqtSignal(object)  # LyricsDocument

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._doc: Optional[LyricsDocument] = None
        self._active_idx = -1
        self._offset_ms = 0
        self._last_user_scroll = 0.0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.source_label = QLabel("", self)
        self.source_label.setObjectName("mutedLabel")

        self.offset_minus_btn = QPushButton("-0.5s", self)
        self.offset_minus_btn.setObjectName("queueToolbarBtn")
        self.offset_minus_btn.setToolTip(tr("lyrics.offset_minus_tip"))
        self.offset_minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.offset_minus_btn.clicked.connect(lambda: self._adjust_offset(-500))

        self.offset_label = QLabel(tr("lyrics.offset_label", sec=0.0), self)
        self.offset_label.setObjectName("mutedLabel")

        self.offset_plus_btn = QPushButton("+0.5s", self)
        self.offset_plus_btn.setObjectName("queueToolbarBtn")
        self.offset_plus_btn.setToolTip(tr("lyrics.offset_plus_tip"))
        self.offset_plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.offset_plus_btn.clicked.connect(lambda: self._adjust_offset(500))

        self.import_button = QPushButton(tr("lyrics.import_btn"), self)
        self.import_button.setObjectName("queueToolbarBtn")
        self.import_button.setToolTip(tr("lyrics.import_tip"))
        self.import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_button.clicked.connect(self._import_file)

        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("iconButton")
        self.refresh_button.setFixedSize(30, 30)
        self.refresh_button.setIconSize(QSize(15, 15))
        self.refresh_button.setToolTip(tr("lyrics.refresh_tip"))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(self.refresh_requested.emit)

        toolbar.addWidget(self.source_label)
        toolbar.addStretch()
        toolbar.addWidget(self.offset_minus_btn)
        toolbar.addWidget(self.offset_label)
        toolbar.addWidget(self.offset_plus_btn)
        toolbar.addWidget(self.import_button)
        toolbar.addWidget(self.refresh_button)

        self.status_label = QLabel(tr("lyrics.empty"), self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)

        self.lines_list = QListWidget(self)
        self.lines_list.setObjectName("npUpNextList")
        self.lines_list.setWordWrap(True)
        self.lines_list.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.lines_list.itemClicked.connect(self._on_line_clicked)
        self.lines_list.verticalScrollBar().sliderMoved.connect(self._mark_user_scroll)
        self.lines_list.hide()

        root.addLayout(toolbar)
        root.addWidget(self.status_label, stretch=1)
        root.addWidget(self.lines_list, stretch=1)
        self.apply_icon_theme(theme)

    @property
    def offset_ms(self) -> int:
        return self._offset_ms

    def set_loading(self) -> None:
        self._doc = None
        self._active_idx = -1
        self.source_label.setText("")
        self.lines_list.hide()
        self.status_label.setText(tr("lyrics.loading"))
        self.status_label.show()

    def set_empty(self, not_found: bool = False) -> None:
        self._doc = None
        self._active_idx = -1
        self.source_label.setText("")
        self.lines_list.clear()
        self.lines_list.hide()
        self.status_label.setText(tr("lyrics.not_found" if not_found else "lyrics.empty"))
        self.status_label.show()

    def set_lyrics(self, doc: Optional[LyricsDocument]) -> None:
        if doc is None or not doc.lines:
            self.set_empty(not_found=True)
            return
        self._doc = doc
        self._active_idx = -1
        self.source_label.setText(tr(_SOURCE_KEY.get(doc.source, "lyrics.source_cache")))
        self.lines_list.clear()
        for line in doc.lines:
            item = QListWidgetItem(line.text)
            item.setData(Qt.ItemDataRole.UserRole, line.timestamp_ms if doc.synced else -1)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lines_list.addItem(item)
        self.status_label.hide()
        self.lines_list.show()
        self._refresh_line_styles()

    def update_position(self, position_ms: int) -> None:
        if self._doc is None or not self._doc.synced:
            return
        idx = active_lyric_index(self._doc, position_ms, offset_ms=self._offset_ms)
        if idx == self._active_idx:
            return
        self._active_idx = idx
        self._refresh_line_styles()
        if idx >= 0 and (time.monotonic() - self._last_user_scroll > 3.0):
            item = self.lines_list.item(idx)
            if item is not None:
                self.lines_list.scrollToItem(item, QListWidget.ScrollHint.PositionAtCenter)

    def _refresh_line_styles(self) -> None:
        accent = QColor("#60a5fa" if self._theme == "dark" else "#1d4ed8")
        normal = QColor("#94a3b8" if self._theme == "dark" else "#475569")
        for i in range(self.lines_list.count()):
            item = self.lines_list.item(i)
            if item is None:
                continue
            is_curr = i == self._active_idx
            font = item.font()
            font.setBold(is_curr)
            font.setPointSize(11 if is_curr else 10)
            item.setFont(font)
            item.setForeground(accent if is_curr else normal)

    def _adjust_offset(self, delta_ms: int) -> None:
        self._offset_ms = max(-15000, min(15000, self._offset_ms + delta_ms))
        self.offset_label.setText(tr("lyrics.offset_label", sec=self._offset_ms / 1000.0))

    def _mark_user_scroll(self) -> None:
        self._last_user_scroll = time.monotonic()

    def _on_line_clicked(self, item: QListWidgetItem) -> None:
        ts = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ts, int) and ts >= 0:
            self.seek_requested.emit(max(0, ts - self._offset_ms))

    def _import_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("lyrics.import_title"),
            "",
            tr("lyrics.import_filter"),
        )
        if not selected:
            return
        doc = parse_lyrics_file(selected, source="manual")
        if doc is not None:
            self.set_lyrics(doc)
            self.manual_lyrics_loaded.emit(doc)

    def retranslate_ui(self) -> None:
        self.offset_minus_btn.setToolTip(tr("lyrics.offset_minus_tip"))
        self.offset_plus_btn.setToolTip(tr("lyrics.offset_plus_tip"))
        self.offset_label.setText(tr("lyrics.offset_label", sec=self._offset_ms / 1000.0))
        self.import_button.setText(tr("lyrics.import_btn"))
        self.import_button.setToolTip(tr("lyrics.import_tip"))
        self.refresh_button.setToolTip(tr("lyrics.refresh_tip"))
        if self._doc is None:
            self.status_label.setText(tr("lyrics.empty"))
        else:
            self.source_label.setText(tr(_SOURCE_KEY.get(self._doc.source, "lyrics.source_cache")))

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        self.refresh_button.setIcon(get_icon("refresh", fg, 15))
        self._refresh_line_styles()
