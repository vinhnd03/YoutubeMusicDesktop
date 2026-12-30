from __future__ import annotations

import logging
import urllib.request
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, QRectF, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from src.core.downloader import TrackDetailWorker, estimate_audio_size_bytes
from src.core.models import AppConfig, TrackInfo
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import ElidedLabel
from src.ui.widgets.loading import LoadingSpinner
from src.ui.widgets.player_bar import format_duration_ms
from src.utils.paths import get_resource_path

logger = logging.getLogger("yt_music.preview")

_THUMB_W = 320
_THUMB_H = 180
_MAX_CACHE_ITEMS = 24


def format_file_size(size_bytes: Optional[int]) -> str:
    if size_bytes is None or size_bytes <= 0:
        return tr("preview.calculating")
    kb = size_bytes / 1024.0
    if kb < 1024:
        return f"~{kb:.0f} KB"
    mb = kb / 1024.0
    if mb < 1024:
        return f"~{mb:.1f} MB"
    return f"~{mb / 1024.0:.2f} GB"


def format_view_count(view_count: Optional[int]) -> str:
    if view_count is None or view_count < 0:
        return ""
    if view_count >= 1_000_000_000:
        return tr("preview.views_b", val=view_count / 1_000_000_000)
    if view_count >= 1_000_000:
        return tr("preview.views_m", val=view_count / 1_000_000)
    if view_count >= 1_000:
        return tr("preview.views_k", val=view_count / 1_000)
    return tr("preview.views", val=view_count)


def format_upload_date(raw_date: str) -> str:
    s = (raw_date or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[6:8]}/{s[4:6]}/{s[0:4]}"
    return ""


def _rounded_cover_pixmap(source: QPixmap, width: int, height: int, radius: float = 10.0) -> QPixmap:
    if source.isNull():
        return QPixmap()
    scaled = source.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_off = max(0, (scaled.width() - width) // 2)
    y_off = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x_off, y_off, width, height)

    out = QPixmap(width, height)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    try:
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.0, 0.0, float(width), float(height)), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
    finally:
        painter.end()
    return out


class ThumbnailFetchWorker(QThread):
    """Fetch remote thumbnail image bytes off the UI thread."""

    loaded = pyqtSignal(str, bytes)  # url, raw_bytes
    failed = pyqtSignal(str)  # url

    def __init__(self, url: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._url = url.strip()

    def run(self) -> None:
        if not self._url.startswith(("http://", "https://")):
            self.failed.emit(self._url)
            return
        try:
            req = urllib.request.Request(self._url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            if data:
                self.loaded.emit(self._url, data)
                return
        except OSError as exc:
            logger.debug("Preview thumbnail fetch failed for %s: %s", self._url, exc)
        self.failed.emit(self._url)


class _ShimmerPlaceholder(QWidget):
    """Subtle animated skeleton bar for the preview loading state."""

    def __init__(self, theme: str = "dark", height: int = 16, radius: float = 6.0, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._radius = radius
        self._phase = 0.0
        self.setFixedHeight(height)
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.045) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        import math

        base = QColor("#232833") if self._theme == "dark" else QColor("#e5e7eb")
        hi = QColor("#323a4a") if self._theme == "dark" else QColor("#f3f4f6")
        t = 0.5 + 0.5 * math.sin(self._phase * 2.0 * math.pi)
        color = QColor(
            int(base.red() + (hi.red() - base.red()) * t),
            int(base.green() + (hi.green() - base.green()) * t),
            int(base.blue() + (hi.blue() - base.blue()) * t),
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), self._radius, self._radius)
        finally:
            painter.end()


class _MetaChip(QFrame):
    """Compact pill badge showing an icon and label (size, duration, views, etc.)."""

    def __init__(self, icon_name: str, text: str, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("metaChip")
        self._icon_name = icon_name
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)

        self._icon_label = QLabel(self)
        self._icon_label.setFixedSize(14, 14)
        self._text_label = QLabel(text, self)
        self._text_label.setObjectName("metaChipText")

        layout.addWidget(self._icon_label)
        layout.addWidget(self._text_label)
        self.apply_theme(theme)

    def apply_theme(self, theme: str) -> None:
        fg = "#93c5fd" if theme == "dark" else "#2563eb"
        self._icon_label.setPixmap(get_icon(self._icon_name, fg, 14).pixmap(14, 14))


class MediaPreviewPanel(QWidget):
    """Scrollable preview panel for fetched video/audio/playlist metadata with loading & error states."""

    download_requested = pyqtSignal(list, str, bool)  # tracks, mode, auto_play
    play_requested = pyqtSignal(str)  # video_id (for already-downloaded items)
    stream_requested = pyqtSignal(object)  # TrackInfo (direct audio stream preview)
    retry_requested = pyqtSignal(str)  # last_url
    back_to_home_requested = pyqtSignal()
    cookie_guide_requested = pyqtSignal()
    open_cookie_settings_requested = pyqtSignal()
    url_copied = pyqtSignal(str)

    def __init__(self, theme: str = "dark", mode: str = "audio", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._mode = mode if mode in ("audio", "video") else "audio"
        self._config: Optional[AppConfig] = None
        self._tracks: list[TrackInfo] = []
        self._downloaded_ids: set[str] = set()
        self._downloading_ids: set[str] = set()
        self._pending_ids: set[str] = set()
        self._last_url = ""
        self._state = "empty"  # "empty" | "loading" | "error" | "single" | "playlist"
        self._error_message = ""
        self._error_needs_cookie_guide = False
        self._thumb_worker: Optional[ThumbnailFetchWorker] = None
        self._thumb_cache: dict[str, QPixmap] = {}
        self._active_thumb_url = ""
        self._active_thumb_label: Optional[QLabel] = None
        self._playlist_checks: list[tuple[TrackInfo, QCheckBox]] = []
        self._playlist_row_refs: dict[str, tuple[QFrame, QCheckBox, QLabel, QLabel, QPushButton]] = {}
        self._playlist_summary_chip: Optional[_MetaChip] = None
        self._playlist_dl_all_btn: Optional[QPushButton] = None
        self._playlist_dl_sel_btn: Optional[QPushButton] = None
        self._single_status_badge: Optional[QLabel] = None
        self._shimmers: list[_ShimmerPlaceholder] = []
        self._spinner: Optional[LoadingSpinner] = None
        self._detail_cache: dict[str, TrackInfo] = {}
        self._selected_detail_id: str = ""
        self._active_detail_id: str = ""
        self._detail_worker: Optional[TrackDetailWorker] = None
        self._detail_debounce_timer = QTimer(self)
        self._detail_debounce_timer.setSingleShot(True)
        self._detail_debounce_timer.setInterval(250)
        self._detail_debounce_timer.timeout.connect(self._fetch_selected_track_detail)
        self._pending_detail_track: Optional[TrackInfo] = None
        self._app_data_dir: Optional[Path] = None
        self._detail_title_lbl: Optional[QLabel] = None
        self._detail_artist_lbl: Optional[QLabel] = None
        self._detail_meta_lbl: Optional[QLabel] = None
        self._detail_desc_lbl: Optional[QLabel] = None
        self._detail_status_lbl: Optional[QLabel] = None
        self._detail_stream_btn: Optional[QPushButton] = None
        self._detail_dl_btn: Optional[QPushButton] = None
        self._detail_open_btn: Optional[QPushButton] = None
        self._is_search_results: bool = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setObjectName("previewScroll")

        self._content_host = QWidget(self._scroll)
        self._content_host.setObjectName("previewContentHost")
        self._content_layout = QVBoxLayout(self._content_host)
        self._content_layout.setContentsMargins(16, 16, 16, 20)
        self._content_layout.setSpacing(14)

        self._scroll.setWidget(self._content_host)
        outer.addWidget(self._scroll)

        self._render_empty()

    @property
    def current_state(self) -> str:
        return self._state

    @property
    def current_tracks(self) -> list[TrackInfo]:
        return list(self._tracks)

    def set_config(self, config: AppConfig) -> None:
        self._config = config
        if self._state in ("single", "playlist") and self._tracks:
            self._rerender_current()

    def set_app_data_dir(self, app_data_dir: Optional[Path]) -> None:
        self._app_data_dir = Path(app_data_dir) if app_data_dir is not None else None

    def set_mode(self, mode: str) -> None:
        normalized = mode if mode in ("audio", "video") else "audio"
        if normalized == self._mode:
            return
        self._mode = normalized
        if self._state in ("single", "playlist") and self._tracks:
            self._rerender_current()

    def _auto_play_audio_after_download(self) -> bool:
        return self._mode == "audio" and bool(self._config.auto_play_after_download if self._config else False)

    def retranslate_ui(self) -> None:
        self.apply_icon_theme(self._theme)

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        if self._state == "loading":
            self.set_loading(self._last_url)
        elif self._state == "error":
            self.set_error(
                self._error_message,
                self._last_url,
                needs_cookie_guide=self._error_needs_cookie_guide,
            )
        elif self._state in ("single", "playlist"):
            self._rerender_current()
        else:
            self._render_empty()

    def set_loading(self, url: str) -> None:
        self._stop_animations()
        self._cancel_thumb_worker()
        self._last_url = url
        self._state = "loading"
        self._clear_content()

        card = QFrame(self._content_host)
        card.setObjectName("previewCard")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(22)

        thumb_skel = _ShimmerPlaceholder(theme=self._theme, height=_THUMB_H, radius=10.0, parent=card)
        thumb_skel.setFixedWidth(_THUMB_W)
        thumb_skel.start()
        self._shimmers.append(thumb_skel)

        right = QVBoxLayout()
        right.setSpacing(12)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        spinner_color = "#60a5fa" if self._theme == "dark" else "#2563eb"
        spinner = LoadingSpinner(size=18, color=spinner_color, parent=card)
        spinner.start()
        self._spinner = spinner
        status_label = QLabel(tr("preview.loading_status"), card)
        status_label.setObjectName("previewStatusLabel")
        status_row.addWidget(spinner)
        status_row.addWidget(status_label)
        status_row.addStretch()

        url_hint = QLabel(url, card)
        url_hint.setObjectName("mutedLabel")
        url_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        url_hint.setWordWrap(True)

        title_skel = _ShimmerPlaceholder(theme=self._theme, height=24, radius=6.0, parent=card)
        sub_skel = _ShimmerPlaceholder(theme=self._theme, height=16, radius=6.0, parent=card)
        sub_skel.setMaximumWidth(280)
        chips_skel = _ShimmerPlaceholder(theme=self._theme, height=30, radius=15.0, parent=card)
        chips_skel.setMaximumWidth(360)
        btn_skel = _ShimmerPlaceholder(theme=self._theme, height=38, radius=8.0, parent=card)
        btn_skel.setMaximumWidth(220)

        for sk in (title_skel, sub_skel, chips_skel, btn_skel):
            sk.start()
            self._shimmers.append(sk)

        right.addLayout(status_row)
        right.addWidget(title_skel)
        right.addWidget(sub_skel)
        right.addWidget(chips_skel)
        right.addWidget(url_hint)
        right.addStretch()
        right.addWidget(btn_skel)

        card_layout.addWidget(thumb_skel)
        card_layout.addLayout(right, stretch=1)

        self._content_layout.addWidget(card)
        self._content_layout.addStretch()
        self._scroll.verticalScrollBar().setValue(0)

    def set_error(self, message: str, url: str = "", needs_cookie_guide: bool = False) -> None:
        self._stop_animations()
        self._cancel_thumb_worker()
        self._error_message = message
        self._error_needs_cookie_guide = bool(needs_cookie_guide)
        if url:
            self._last_url = url
        self._state = "error"
        self._clear_content()

        card = QFrame(self._content_host)
        card.setObjectName("previewErrorCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        icon_lbl = QLabel(card)
        icon_color = "#f87171" if self._theme == "dark" else "#dc2626"
        icon_lbl.setPixmap(get_icon("warning", icon_color, 24).pixmap(24, 24))
        title_lbl = QLabel(tr("preview.error_title"), card)
        title_lbl.setObjectName("previewErrorTitle")
        header_row.addWidget(icon_lbl)
        header_row.addWidget(title_lbl)
        header_row.addStretch()

        msg_lbl = QLabel(message, card)
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        retry_btn = QPushButton(tr("common.retry"), card)
        retry_btn.setObjectName("primaryButton")
        retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        retry_btn.setIcon(get_icon("refresh", "#ffffff", 16))
        retry_btn.clicked.connect(lambda: self.retry_requested.emit(self._last_url))
        retry_btn.setEnabled(bool(self._last_url))
        btn_row.addWidget(retry_btn)

        if self._error_needs_cookie_guide:
            guide_btn = QPushButton(tr("preview.btn_cookie_guide"), card)
            guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            guide_btn.setIcon(get_icon("help", theme_icon_color(self._theme), 16))
            guide_btn.clicked.connect(self.cookie_guide_requested.emit)
            btn_row.addWidget(guide_btn)

            open_cookie_btn = QPushButton(tr("preview.btn_open_cookie_settings"), card)
            open_cookie_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_cookie_btn.setIcon(get_icon("settings", theme_icon_color(self._theme), 16))
            open_cookie_btn.clicked.connect(self.open_cookie_settings_requested.emit)
            btn_row.addWidget(open_cookie_btn)

        home_btn = QPushButton(tr("preview.back_home"), card)
        home_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        home_btn.setIcon(get_icon("home", theme_icon_color(self._theme), 16))
        home_btn.clicked.connect(self.back_to_home_requested.emit)

        btn_row.addWidget(home_btn)
        btn_row.addStretch()

        layout.addLayout(header_row)
        layout.addWidget(msg_lbl)
        layout.addLayout(btn_row)

        self._content_layout.addWidget(card)
        self._content_layout.addStretch()
        self._scroll.verticalScrollBar().setValue(0)

    def set_tracks(
        self,
        tracks: list[TrackInfo],
        mode: Optional[str] = None,
        downloaded_ids: Optional[set[str]] = None,
        downloading_ids: Optional[set[str]] = None,
        pending_ids: Optional[set[str]] = None,
    ) -> None:
        self._stop_animations()
        self._cancel_thumb_worker()
        if mode in ("audio", "video"):
            self._mode = mode
        if downloaded_ids is not None:
            self._downloaded_ids = set(downloaded_ids)
        if downloading_ids is not None:
            self._downloading_ids = set(downloading_ids)
        if pending_ids is not None:
            self._pending_ids = set(pending_ids)
        self._tracks = list(tracks)
        if not self._tracks:
            self._render_empty()
            return
        if self._last_url and all(t.video_id != self._selected_detail_id for t in self._tracks):
            self._selected_detail_id = ""
        self._last_url = self._tracks[0].source_url
        if len(self._tracks) == 1:
            self._state = "single"
            self._render_single(self._tracks[0])
        else:
            self._state = "playlist"
            self._render_playlist(self._tracks)
        self._scroll.verticalScrollBar().setValue(0)

    def set_download_states(
        self,
        downloaded_ids: set[str],
        downloading_ids: Optional[set[str]] = None,
        pending_ids: Optional[set[str]] = None,
    ) -> None:
        """Update downloaded / active / pending indicators in-place without losing scroll position."""
        new_done = set(downloaded_ids)
        new_dl = set(downloading_ids) if downloading_ids is not None else set()
        new_pending = set(pending_ids) if pending_ids is not None else set()
        if (
            new_done == self._downloaded_ids
            and new_dl == self._downloading_ids
            and new_pending == self._pending_ids
        ):
            return

        newly_done = new_done - self._downloaded_ids
        self._downloaded_ids = new_done
        self._downloading_ids = new_dl
        self._pending_ids = new_pending

        if self._state == "playlist" and self._playlist_row_refs:
            for track in self._tracks:
                vid = track.video_id
                if vid in self._playlist_row_refs:
                    self._apply_playlist_row_state(track, auto_uncheck=(vid in newly_done))
            self._refresh_playlist_hero_state()
        elif self._state == "single" and self._tracks:
            self._rerender_current()

    def _item_state(self, video_id: str) -> str:
        if video_id in self._downloaded_ids:
            return "done"
        if video_id in self._downloading_ids:
            return "downloading"
        if video_id in self._pending_ids:
            return "pending"
        return "none"

    def _rerender_current(self) -> None:
        if len(self._tracks) == 1:
            self._render_single(self._tracks[0])
        elif len(self._tracks) > 1:
            self._render_playlist(self._tracks)

    def _render_empty(self) -> None:
        self._stop_animations()
        self._state = "empty"
        self._tracks = []
        self._clear_content()

        lbl = QLabel(tr("preview.empty_hint"), self._content_host)
        lbl.setObjectName("mutedLabel")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setWordWrap(True)
        self._content_layout.addStretch()
        self._content_layout.addWidget(lbl)
        self._content_layout.addStretch()

    def _estimate_size_for_track(self, track: TrackInfo) -> Optional[int]:
        if self._mode == "video":
            return track.estimated_video_bytes
        if self._config is not None and track.duration_sec > 0:
            return estimate_audio_size_bytes(track.duration_sec, self._config.bitrate_kbps)
        return track.estimated_audio_bytes

    def _format_mode_badge(self, track: TrackInfo) -> str:
        if self._mode == "video":
            fmt = (self._config.video_format if self._config else "mp4").upper()
            q = self._config.video_quality if self._config else "1080"
            q_label = "Best" if str(q).lower() == "best" else f"{q}p"
            return tr("preview.badge_video", fmt=fmt, quality=q_label)
        bitrate = self._config.bitrate_kbps if self._config else 192
        return tr("preview.badge_audio", bitrate=bitrate)

    def _build_thumbnail_box(self, track: TrackInfo, parent: QWidget) -> QWidget:
        wrapper = QFrame(parent)
        wrapper.setObjectName("previewThumbFrame")
        wrapper.setFixedSize(_THUMB_W, _THUMB_H)

        thumb_label = QLabel(wrapper)
        thumb_label.setGeometry(0, 0, _THUMB_W, _THUMB_H)
        thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._active_thumb_label = thumb_label
        self._load_thumbnail(track.thumbnail_url or "")

        if track.duration_sec > 0:
            dur_lbl = QLabel(format_duration_ms(track.duration_sec * 1000), wrapper)
            dur_lbl.setObjectName("previewDurationBadge")
            dur_lbl.adjustSize()
            pad_x = 10
            dur_lbl.move(_THUMB_W - dur_lbl.width() - pad_x, _THUMB_H - dur_lbl.height() - 8)
            dur_lbl.raise_()

        return wrapper

    def _render_single(self, track: TrackInfo) -> None:
        self._clear_content()
        self._playlist_checks = []

        hero = QFrame(self._content_host)
        hero.setObjectName("previewCard")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(20, 20, 20, 20)
        hero_layout.setSpacing(22)
        hero_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        thumb_box = self._build_thumbnail_box(track, hero)
        hero_layout.addWidget(thumb_box, 0, Qt.AlignmentFlag.AlignTop)

        details = QVBoxLayout()
        details.setSpacing(10)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        badge = QLabel(self._format_mode_badge(track), hero)
        badge.setObjectName("previewModeBadge")
        badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        badge_row.addWidget(badge)

        item_state = self._item_state(track.video_id)
        if item_state != "none":
            state_badge = QLabel(hero)
            state_badge.setObjectName("previewItemBadge")
            state_badge.setProperty("state", item_state)
            state_badge.setText(
                tr("preview.state_done")
                if item_state == "done"
                else (tr("preview.state_downloading") if item_state == "downloading" else tr("preview.state_pending"))
            )
            state_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            badge_row.addWidget(state_badge)
            self._single_status_badge = state_badge
        else:
            self._single_status_badge = None
        badge_row.addStretch()

        title_lbl = QLabel(track.title, hero)
        title_lbl.setObjectName("previewTitle")
        title_lbl.setWordWrap(True)
        title_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        artist_text = track.artist or tr("preview.unknown_artist")
        artist_lbl = QLabel(artist_text, hero)
        artist_lbl.setObjectName("previewArtist")
        artist_lbl.setWordWrap(True)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        est_bytes = self._estimate_size_for_track(track)
        size_text = tr("preview.size_label", size=format_file_size(est_bytes)) if est_bytes else tr("preview.size_unknown")
        chips_row.addWidget(_MetaChip("database", size_text, self._theme, hero))

        if track.duration_sec > 0:
            chips_row.addWidget(
                _MetaChip("clock", format_duration_ms(track.duration_sec * 1000), self._theme, hero)
            )
        if self._mode == "video" and track.resolution_label:
            chips_row.addWidget(_MetaChip("video", track.resolution_label, self._theme, hero))
        views_text = format_view_count(track.view_count)
        if views_text:
            chips_row.addWidget(_MetaChip("eye", views_text, self._theme, hero))
        date_text = format_upload_date(track.upload_date)
        if date_text:
            chips_row.addWidget(_MetaChip("calendar", date_text, self._theme, hero))
        chips_row.addStretch()

        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        if self._mode == "video":
            primary_text = tr("preview.btn_download_video")
            primary_auto_play = False
        elif self._auto_play_audio_after_download():
            primary_text = tr("preview.btn_download_play")
            primary_auto_play = True
        else:
            primary_text = tr("preview.btn_download_audio")
            primary_auto_play = False

        if item_state == "done":
            play_btn = QPushButton(
                tr("preview.btn_play_now") if self._mode == "audio" else tr("preview.btn_open_video"), hero
            )
            play_btn.setObjectName("primaryButton")
            play_btn.setMinimumHeight(38)
            play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            play_btn.setIcon(get_icon("play" if self._mode == "audio" else "video", "#ffffff", 16))
            play_btn.clicked.connect(lambda: self.play_requested.emit(track.video_id))
            action_row.addWidget(play_btn)

            redl_btn = QPushButton(tr("preview.btn_redownload"), hero)
            redl_btn.setMinimumHeight(38)
            redl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            redl_btn.setIcon(get_icon("refresh", theme_icon_color(self._theme), 16))
            redl_btn.clicked.connect(lambda: self.download_requested.emit([track], self._mode, False))
            action_row.addWidget(redl_btn)
        else:
            primary_btn = QPushButton(primary_text, hero)
            primary_btn.setObjectName("primaryButton")
            primary_btn.setMinimumHeight(38)
            primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            primary_btn.setIcon(get_icon("download", "#ffffff", 18))
            primary_btn.clicked.connect(lambda: self.download_requested.emit([track], self._mode, primary_auto_play))
            action_row.addWidget(primary_btn)

            if self._mode == "audio" and primary_auto_play:
                queue_btn = QPushButton(tr("preview.btn_add_queue"), hero)
                queue_btn.setMinimumHeight(38)
                queue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                queue_btn.setIcon(get_icon("queue", theme_icon_color(self._theme), 16))
                queue_btn.clicked.connect(lambda: self.download_requested.emit([track], self._mode, False))
                action_row.addWidget(queue_btn)

        open_btn = QPushButton(tr("preview.btn_open_youtube"), hero)
        open_btn.setMinimumHeight(38)
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.setIcon(get_icon("external_link", theme_icon_color(self._theme), 16))
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(track.source_url)))
        stream_btn = QPushButton(tr("preview.btn_stream"), hero)
        stream_btn.setMinimumHeight(38)
        stream_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stream_btn.setIcon(get_icon("play", theme_icon_color(self._theme), 16))
        stream_btn.clicked.connect(lambda _c=False, t=track: self.stream_requested.emit(t))
        action_row.addWidget(stream_btn)
        action_row.addWidget(open_btn)
        action_row.addStretch()

        details.addLayout(badge_row)
        details.addWidget(title_lbl)
        details.addWidget(artist_lbl)
        details.addLayout(chips_row)
        details.addSpacing(4)
        details.addLayout(action_row)
        details.addStretch()

        hero_layout.addLayout(details, stretch=1)
        self._content_layout.addWidget(hero)

        # General Info / Description section below (scrollable inside QScrollArea)
        info_card = QFrame(self._content_host)
        info_card.setObjectName("previewInfoCard")
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(20, 16, 20, 18)
        info_layout.setSpacing(10)

        info_header = QHBoxLayout()
        info_title = QLabel(tr("preview.info_title"), info_card)
        info_title.setObjectName("previewSectionTitle")
        copy_url_btn = QPushButton(tr("preview.copy_url"), info_card)
        copy_url_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_url_btn.clicked.connect(lambda _c=False, u=track.source_url: self._copy_source_url(u))
        info_header.addWidget(info_title)
        info_header.addStretch()
        info_header.addWidget(copy_url_btn)
        info_layout.addLayout(info_header)

        meta_lines = [f"<b>{tr('preview.meta_video_id')}</b> {track.video_id}"]
        meta_lines.append(f"<b>{tr('preview.meta_artist')}</b> {artist_text}")
        if track.duration_sec > 0:
            meta_lines.append(f"<b>{tr('preview.meta_duration')}</b> {format_duration_ms(track.duration_sec * 1000)}")
        if est_bytes:
            kind = "MP3" if self._mode == "audio" else (self._config.video_format.upper() if self._config else "MP4")
            meta_lines.append(f"<b>{tr('preview.meta_est_size', kind=kind)}</b> {format_file_size(est_bytes)}")
        if date_text:
            meta_lines.append(f"<b>{tr('preview.meta_date')}</b> {date_text}")
        if views_text:
            meta_lines.append(f"<b>{tr('preview.meta_views')}</b> {views_text}")

        meta_summary = QLabel("  ·  ".join(meta_lines), info_card)
        meta_summary.setWordWrap(True)
        meta_summary.setObjectName("previewMetaSummary")
        meta_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(meta_summary)

        if track.description:
            desc_lbl = QLabel(track.description, info_card)
            desc_lbl.setWordWrap(True)
            desc_lbl.setObjectName("previewDescription")
            desc_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            desc_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info_layout.addSpacing(4)
            info_layout.addWidget(desc_lbl)
        else:
            no_desc = QLabel(tr("preview.no_description"), info_card)
            no_desc.setObjectName("mutedLabel")
            info_layout.addWidget(no_desc)

        self._content_layout.addWidget(info_card)
        self._content_layout.addStretch()

    def _render_playlist(self, tracks: list[TrackInfo]) -> None:
        self._clear_content()
        self._playlist_checks = []
        self._playlist_row_refs = {}
        first = tracks[0]

        hero = QFrame(self._content_host)
        hero.setObjectName("previewCard")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(20, 20, 20, 20)
        hero_layout.setSpacing(22)

        thumb_box = self._build_thumbnail_box(first, hero)
        hero_layout.addWidget(thumb_box, 0, Qt.AlignmentFlag.AlignTop)

        details = QVBoxLayout()
        details.setSpacing(10)

        badge = QLabel(tr("preview.playlist_badge", count=len(tracks)), hero)
        badge.setObjectName("previewModeBadge")
        badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        pl_title = first.playlist_title or tr("preview.playlist_title_fallback", count=len(tracks))
        title_lbl = QLabel(pl_title, hero)
        title_lbl.setObjectName("previewTitle")
        title_lbl.setWordWrap(True)

        total_dur = sum(t.duration_sec for t in tracks)
        est_sizes = [self._estimate_size_for_track(t) for t in tracks]
        known_sizes = [s for s in est_sizes if s is not None and s > 0]
        total_size = sum(known_sizes) if known_sizes else None

        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        size_label = (
            tr("preview.total_size", size=format_file_size(total_size))
            if total_size
            else tr("preview.size_later")
        )
        chips_row.addWidget(_MetaChip("database", size_label, self._theme, hero))
        if total_dur > 0:
            chips_row.addWidget(_MetaChip("clock", format_duration_ms(total_dur * 1000), self._theme, hero))
        chips_row.addWidget(_MetaChip("info", self._format_mode_badge(first), self._theme, hero))

        done_chip = _MetaChip("info", tr("preview.done_count", done=0, total=0), self._theme, hero)
        done_chip.setObjectName("previewDoneChip")
        self._playlist_summary_chip = done_chip
        chips_row.addWidget(done_chip)
        chips_row.addStretch()

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        dl_all_btn = QPushButton(tr("preview.btn_dl_all", count=len(tracks)), hero)
        dl_all_btn.setObjectName("primaryButton")
        dl_all_btn.setMinimumHeight(38)
        dl_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dl_all_btn.setIcon(get_icon("download", "#ffffff", 18))
        dl_all_btn.clicked.connect(self._emit_missing_or_all_playlist_tracks)
        self._playlist_dl_all_btn = dl_all_btn

        dl_sel_btn = QPushButton(tr("preview.btn_dl_selected"), hero)
        dl_sel_btn.setMinimumHeight(38)
        dl_sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dl_sel_btn.setIcon(get_icon("queue", theme_icon_color(self._theme), 16))
        dl_sel_btn.clicked.connect(self._emit_selected_playlist_tracks)
        self._playlist_dl_sel_btn = dl_sel_btn

        action_row.addWidget(dl_all_btn)
        action_row.addWidget(dl_sel_btn)
        action_row.addStretch()

        details.addWidget(badge)
        details.addWidget(title_lbl)
        details.addLayout(chips_row)
        details.addSpacing(4)
        details.addLayout(action_row)
        details.addStretch()

        hero_layout.addLayout(details, stretch=1)
        self._content_layout.addWidget(hero)

        # Master-Detail split below summary hero
        splitter = QSplitter(Qt.Orientation.Horizontal, self._content_host)
        splitter.setChildrenCollapsible(False)

        list_card = QFrame(splitter)
        list_card.setObjectName("previewInfoCard")
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(14, 12, 14, 12)
        list_layout.setSpacing(6)

        header_row = QHBoxLayout()
        header_lbl = QLabel(tr("preview.playlist_list_header", count=len(tracks)), list_card)
        header_lbl.setObjectName("previewSectionTitle")
        select_all = QCheckBox(tr("preview.select_undownloaded"), list_card)
        has_undownloaded = any(t.video_id not in self._downloaded_ids for t in tracks)
        select_all.setChecked(has_undownloaded)
        select_all.stateChanged.connect(self._on_playlist_select_all)
        header_row.addWidget(header_lbl)
        header_row.addStretch()
        header_row.addWidget(select_all)
        list_layout.addLayout(header_row)

        for idx, track in enumerate(tracks, start=1):
            row = QFrame(list_card)
            row.setObjectName("previewPlaylistRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(8, 6, 8, 6)
            row_layout.setSpacing(8)

            cb = QCheckBox(row)
            is_downloaded = track.video_id in self._downloaded_ids
            cb.setChecked(not is_downloaded)
            cb.stateChanged.connect(lambda _s: self._refresh_playlist_hero_state())
            self._playlist_checks.append((track, cb))

            idx_lbl = QLabel(f"{idx:02d}", row)
            idx_lbl.setObjectName("mutedLabel")
            idx_lbl.setFixedWidth(24)

            info_col = QVBoxLayout()
            info_col.setSpacing(1)
            t_lbl = ElidedLabel(track.title, row)
            t_lbl.setObjectName("previewPlaylistTitle")
            t_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            t_lbl.setProperty("detailTrack", track)
            t_lbl.installEventFilter(self)
            sub_lbl = ElidedLabel(track.artist or "—", row)
            sub_lbl.setObjectName("mutedLabel")
            sub_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            sub_lbl.setProperty("detailTrack", track)
            sub_lbl.installEventFilter(self)
            info_col.addWidget(t_lbl)
            info_col.addWidget(sub_lbl)

            status_badge = QLabel(row)
            status_badge.setObjectName("previewItemBadge")
            status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            status_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            status_badge.hide()

            dur_lbl = QLabel(
                format_duration_ms(track.duration_sec * 1000) if track.duration_sec > 0 else "—",
                row,
            )
            dur_lbl.setObjectName("mutedLabel")
            dur_lbl.setMinimumWidth(52)
            dur_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            info_btn = QPushButton(row)
            info_btn.setObjectName("iconButton")
            info_btn.setFixedSize(28, 28)
            info_btn.setIcon(get_icon("info", theme_icon_color(self._theme), 15))
            info_btn.setToolTip(tr("preview.item_inspect_tip"))
            info_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            info_btn.clicked.connect(lambda _checked=False, tr=track: self._select_playlist_track(tr))

            one_btn = QPushButton(row)
            one_btn.setObjectName("iconButton")
            one_btn.setFixedSize(28, 28)
            one_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            one_btn.clicked.connect(lambda _checked=False, tr=track: self._on_playlist_item_action(tr))

            row_layout.addWidget(cb)
            row_layout.addWidget(idx_lbl)
            row_layout.addLayout(info_col, stretch=1)
            row_layout.addWidget(status_badge)
            row_layout.addWidget(dur_lbl)
            row_layout.addWidget(info_btn)
            row_layout.addWidget(one_btn)
            list_layout.addWidget(row)

            self._playlist_row_refs[track.video_id] = (row, cb, t_lbl, status_badge, one_btn)
            self._apply_playlist_row_state(track, auto_uncheck=False)

        # Right Detail Pane (instant flat display + lazy deep fetch)
        detail_card = QFrame(splitter)
        detail_card.setObjectName("previewInfoCard")
        detail_card.setMinimumWidth(260)
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(16, 14, 16, 14)
        detail_layout.setSpacing(8)

        detail_hdr = QLabel(tr("preview.detail_title"), detail_card)
        detail_hdr.setObjectName("previewSectionTitle")
        detail_layout.addWidget(detail_hdr)

        self._detail_title_lbl = QLabel("", detail_card)
        self._detail_title_lbl.setObjectName("previewSectionTitle")
        self._detail_title_lbl.setWordWrap(True)
        self._detail_artist_lbl = QLabel("", detail_card)
        self._detail_artist_lbl.setObjectName("mutedLabel")
        self._detail_artist_lbl.setWordWrap(True)
        self._detail_meta_lbl = QLabel("", detail_card)
        self._detail_meta_lbl.setObjectName("previewMetaSummary")
        self._detail_meta_lbl.setWordWrap(True)
        self._detail_status_lbl = QLabel("", detail_card)
        self._detail_status_lbl.setObjectName("mutedLabel")
        self._detail_desc_lbl = QLabel("", detail_card)
        self._detail_desc_lbl.setObjectName("previewDescription")
        self._detail_desc_lbl.setWordWrap(True)
        self._detail_desc_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        d_actions = QHBoxLayout()
        d_actions.setSpacing(8)
        self._detail_stream_btn = QPushButton(tr("preview.btn_stream"), detail_card)
        self._detail_stream_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._detail_stream_btn.setIcon(get_icon("play", theme_icon_color(self._theme), 14))
        self._detail_dl_btn = QPushButton(tr("preview.btn_dl_one"), detail_card)
        self._detail_dl_btn.setObjectName("primaryButton")
        self._detail_dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._detail_open_btn = QPushButton(tr("preview.btn_open_youtube"), detail_card)
        self._detail_open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        d_actions.addWidget(self._detail_stream_btn)
        d_actions.addWidget(self._detail_dl_btn)
        d_actions.addWidget(self._detail_open_btn)
        d_actions.addStretch()

        detail_layout.addWidget(self._detail_title_lbl)
        detail_layout.addWidget(self._detail_artist_lbl)
        detail_layout.addWidget(self._detail_meta_lbl)
        detail_layout.addLayout(d_actions)
        detail_layout.addWidget(self._detail_status_lbl)
        detail_layout.addWidget(self._detail_desc_lbl)
        detail_layout.addStretch()

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self._refresh_playlist_hero_state()
        self._content_layout.addWidget(splitter)
        self._content_layout.addStretch()

        if tracks:
            initial = next((t for t in tracks if t.video_id == self._selected_detail_id), tracks[0])
            resolved_initial = self._detail_cache.get(initial.video_id, initial)
            self._select_playlist_track(initial, trigger_fetch=not bool(resolved_initial.description))

    def _apply_playlist_row_state(self, track: TrackInfo, auto_uncheck: bool = False) -> None:
        refs = self._playlist_row_refs.get(track.video_id)
        if refs is None:
            return
        row, cb, title_lbl, status_badge, one_btn = refs
        state = self._item_state(track.video_id)

        row.setProperty("state", state)
        title_lbl.setProperty("state", state)
        row.style().unpolish(row)
        row.style().polish(row)
        title_lbl.style().unpolish(title_lbl)
        title_lbl.style().polish(title_lbl)

        if state == "done":
            status_badge.setText(tr("preview.state_done_short"))
            status_badge.setProperty("state", "done")
            status_badge.show()
            accent = "#34d399" if self._theme == "dark" else "#059669"
            play_icon = "play" if self._mode == "audio" else "video"
            one_btn.setIcon(get_icon(play_icon, accent, 16))
            one_btn.setToolTip(tr("preview.item_done_tip"))
            if auto_uncheck:
                cb.blockSignals(True)
                cb.setChecked(False)
                cb.blockSignals(False)
        elif state == "downloading":
            status_badge.setText(tr("preview.state_downloading"))
            status_badge.setProperty("state", "downloading")
            status_badge.show()
            fg = "#60a5fa" if self._theme == "dark" else "#2563eb"
            one_btn.setIcon(get_icon("download", fg, 16))
            one_btn.setToolTip(tr("preview.item_downloading_tip"))
        elif state == "pending":
            status_badge.setText(tr("preview.state_pending"))
            status_badge.setProperty("state", "pending")
            status_badge.show()
            fg = "#fbbf24" if self._theme == "dark" else "#d97706"
            one_btn.setIcon(get_icon("clock", fg, 15))
            one_btn.setToolTip(tr("preview.item_pending_tip"))
        else:
            status_badge.hide()
            status_badge.setProperty("state", "none")
            one_btn.setIcon(get_icon("download", theme_icon_color(self._theme), 16))
            one_btn.setToolTip(tr("preview.item_dl_tip"))

        status_badge.style().unpolish(status_badge)
        status_badge.style().polish(status_badge)

    def _refresh_playlist_hero_state(self) -> None:
        total = len(self._tracks)
        done_count = sum(1 for t in self._tracks if t.video_id in self._downloaded_ids)
        remaining = total - done_count
        selected_count = sum(1 for _t, cb in self._playlist_checks if cb.isChecked())

        if self._playlist_summary_chip is not None:
            if done_count > 0:
                self._playlist_summary_chip._text_label.setText(
                    tr("preview.done_count", done=done_count, total=total)
                )
                self._playlist_summary_chip.show()
            else:
                self._playlist_summary_chip.hide()

        if self._playlist_dl_all_btn is not None:
            if done_count > 0 and remaining > 0:
                self._playlist_dl_all_btn.setText(tr("preview.btn_dl_remaining", count=remaining))
                self._playlist_dl_all_btn.setToolTip(tr("preview.btn_dl_remaining_tip", done=done_count))
                self._playlist_dl_all_btn.setEnabled(True)
            elif total > 0 and remaining == 0:
                self._playlist_dl_all_btn.setText(tr("preview.btn_dl_done_all"))
                self._playlist_dl_all_btn.setToolTip(tr("preview.btn_dl_done_all_tip"))
                self._playlist_dl_all_btn.setEnabled(False)
            else:
                self._playlist_dl_all_btn.setText(tr("preview.btn_dl_all", count=total))
                self._playlist_dl_all_btn.setToolTip(tr("preview.btn_dl_all_tip"))
                self._playlist_dl_all_btn.setEnabled(total > 0)

        if self._playlist_dl_sel_btn is not None:
            self._playlist_dl_sel_btn.setText(
                tr("preview.btn_dl_selected_count", count=selected_count)
                if selected_count > 0
                else tr("preview.btn_dl_selected")
            )
            self._playlist_dl_sel_btn.setEnabled(selected_count > 0)

    def _copy_source_url(self, url: str) -> None:
        self.url_copied.emit(url)
        QApplication.clipboard().setText(url)

    def _on_playlist_item_action(self, track: TrackInfo) -> None:
        if track.video_id in self._downloaded_ids:
            self.play_requested.emit(track.video_id)
            return
        self.download_requested.emit([track], self._mode, self._auto_play_audio_after_download())

    def _emit_missing_or_all_playlist_tracks(self) -> None:
        missing = [t for t in self._tracks if t.video_id not in self._downloaded_ids]
        if not missing:
            return
        self.download_requested.emit(missing, self._mode, self._auto_play_audio_after_download())

    def _on_playlist_select_all(self, state: int) -> None:
        checked = state == Qt.CheckState.Checked.value
        for track, cb in self._playlist_checks:
            cb.blockSignals(True)
            cb.setChecked(checked and (track.video_id not in self._downloaded_ids))
            cb.blockSignals(False)
        self._refresh_playlist_hero_state()

    def _emit_selected_playlist_tracks(self) -> None:
        selected = [track for track, cb in self._playlist_checks if cb.isChecked()]
        if not selected:
            return
        self.download_requested.emit(selected, self._mode, self._auto_play_audio_after_download())

    def _load_thumbnail(self, url: str) -> None:
        self._active_thumb_url = url
        if url and url in self._thumb_cache:
            self._apply_thumb_pixmap(self._thumb_cache[url])
            return

        # Show fallback cover immediately while fetching remote image.
        fallback = get_resource_path("default_cover.png")
        if fallback.is_file():
            self._apply_thumb_pixmap(QPixmap(str(fallback)))

        if not url.startswith(("http://", "https://")):
            return

        self._cancel_thumb_worker()
        worker = ThumbnailFetchWorker(url, parent=self)
        worker.loaded.connect(self._on_thumb_loaded)
        worker.failed.connect(self._on_thumb_failed)
        worker.finished.connect(lambda: self._on_thumb_worker_done(worker))
        self._thumb_worker = worker
        worker.start()

    def _on_thumb_loaded(self, url: str, data: bytes) -> None:
        pix = QPixmap()
        if not pix.loadFromData(data):
            return
        rounded = _rounded_cover_pixmap(pix, _THUMB_W, _THUMB_H, radius=10.0)
        if len(self._thumb_cache) >= _MAX_CACHE_ITEMS:
            oldest = next(iter(self._thumb_cache))
            self._thumb_cache.pop(oldest, None)
        self._thumb_cache[url] = rounded
        if url == self._active_thumb_url:
            self._apply_thumb_pixmap(rounded)

    def _on_thumb_failed(self, _url: str) -> None:
        pass

    def _on_thumb_worker_done(self, worker: ThumbnailFetchWorker) -> None:
        if self._thumb_worker is worker:
            self._thumb_worker = None
        worker.deleteLater()

    def _apply_thumb_pixmap(self, pixmap: QPixmap) -> None:
        if self._active_thumb_label is None or pixmap.isNull():
            return
        rounded = _rounded_cover_pixmap(pixmap, _THUMB_W, _THUMB_H, radius=10.0)
        self._active_thumb_label.setPixmap(rounded)

    def _cancel_thumb_worker(self) -> None:
        if self._thumb_worker is not None and self._thumb_worker.isRunning():
            self._thumb_worker.wait(500)
        self._thumb_worker = None

    def _stop_animations(self) -> None:
        for sk in self._shimmers:
            sk.stop()
        self._shimmers.clear()
        if self._spinner is not None:
            self._spinner.stop()
            self._spinner = None

    def _select_playlist_track(self, track: TrackInfo, trigger_fetch: bool = True) -> None:
        self._selected_detail_id = track.video_id
        resolved = self._detail_cache.get(track.video_id, track)
        should_fetch = (
            trigger_fetch
            and not resolved.description
            and track.video_id not in self._detail_cache
            and self._config is not None
        )
        self._render_detail_pane(resolved, loading=should_fetch)
        if resolved.thumbnail_url:
            self._load_thumbnail(resolved.thumbnail_url)
        if should_fetch:
            self._pending_detail_track = track
            self._detail_debounce_timer.start()

    def _render_detail_pane(self, track: TrackInfo, loading: bool = False) -> None:
        if self._detail_title_lbl is None:
            return
        self._detail_title_lbl.setText(track.title)
        if self._detail_artist_lbl is not None:
            self._detail_artist_lbl.setText(track.artist or tr("preview.unknown_artist"))
        if self._detail_meta_lbl is not None:
            parts = [f"ID: {track.video_id}"]
            if track.duration_sec > 0:
                parts.append(format_duration_ms(track.duration_sec * 1000))
            est = self._estimate_size_for_track(track)
            if est:
                parts.append(format_file_size(est))
            if track.view_count is not None:
                parts.append(tr("preview.views", val=track.view_count))
            if track.upload_date and len(track.upload_date) == 8:
                d = track.upload_date
                parts.append(f"{d[0:4]}-{d[4:6]}-{d[6:8]}")
            self._detail_meta_lbl.setText("  ·  ".join(parts))
        if self._detail_status_lbl is not None:
            self._detail_status_lbl.setText(tr("preview.detail_loading") if loading else "")
            self._detail_status_lbl.setVisible(loading)
        if self._detail_desc_lbl is not None:
            if loading and not track.description:
                self._detail_desc_lbl.clear()
                self._detail_desc_lbl.hide()
            else:
                self._detail_desc_lbl.setText(track.description or tr("preview.no_description"))
                self._detail_desc_lbl.show()
        if self._detail_stream_btn is not None:
            try:
                self._detail_stream_btn.clicked.disconnect()
            except TypeError:
                pass
            self._detail_stream_btn.clicked.connect(lambda _c=False, t=track: self.stream_requested.emit(t))
        if self._detail_dl_btn is not None:
            try:
                self._detail_dl_btn.clicked.disconnect()
            except TypeError:
                pass
            self._detail_dl_btn.clicked.connect(lambda _c=False, t=track: self._on_playlist_item_action(t))
        if self._detail_open_btn is not None:
            try:
                self._detail_open_btn.clicked.disconnect()
            except TypeError:
                pass
            self._detail_open_btn.clicked.connect(lambda _c=False, u=track.source_url: QDesktopServices.openUrl(QUrl(u)))

    def _fetch_selected_track_detail(self) -> None:
        track = self._pending_detail_track
        if track is None or self._config is None:
            return
        if self._detail_worker is not None and self._detail_worker.isRunning():
            return
        self._active_detail_id = track.video_id
        self._detail_worker = TrackDetailWorker(
            track,
            self._config,
            app_data_dir=self._app_data_dir,
            parent=self,
        )
        self._detail_worker.detail_ready.connect(self._on_detail_ready)
        self._detail_worker.detail_failed.connect(self._on_detail_failed)
        self._detail_worker.finished.connect(self._cleanup_detail_worker)
        self._detail_worker.start()

    def _on_detail_ready(self, video_id: str, enriched: TrackInfo) -> None:
        self._detail_cache[video_id] = enriched
        for i, t in enumerate(self._tracks):
            if t.video_id == video_id:
                self._tracks[i] = enriched
                break
        if video_id == self._selected_detail_id:
            self._render_detail_pane(enriched, loading=False)

    def _on_detail_failed(self, video_id: str, message: str) -> None:
        if video_id == self._selected_detail_id:
            if self._detail_status_lbl is not None:
                self._detail_status_lbl.setText(message)
                self._detail_status_lbl.show()
            if self._detail_desc_lbl is not None and not self._detail_desc_lbl.text():
                self._detail_desc_lbl.setText(tr("preview.no_description"))
                self._detail_desc_lbl.show()

    def _cleanup_detail_worker(self) -> None:
        finished_id = self._active_detail_id
        self._active_detail_id = ""
        if self._detail_worker is not None:
            self._detail_worker.deleteLater()
            self._detail_worker = None
        pending = self._pending_detail_track
        if (
            pending is not None
            and pending.video_id != finished_id
            and pending.video_id == self._selected_detail_id
            and pending.video_id not in self._detail_cache
        ):
            self._detail_debounce_timer.start()

    def eventFilter(self, obj, event):  # type: ignore[override]
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            track = obj.property("detailTrack")
            if isinstance(track, TrackInfo):
                self._select_playlist_track(track)
                return True
        return super().eventFilter(obj, event)

    def _clear_content(self) -> None:
        self._active_thumb_label = None
        self._playlist_row_refs = {}
        self._playlist_summary_chip = None
        self._playlist_dl_all_btn = None
        self._playlist_dl_sel_btn = None
        self._single_status_badge = None
        self._detail_title_lbl = None
        self._detail_artist_lbl = None
        self._detail_meta_lbl = None
        self._detail_desc_lbl = None
        self._detail_status_lbl = None
        self._detail_stream_btn = None
        self._detail_dl_btn = None
        self._detail_open_btn = None
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def cleanup(self) -> None:
        self._detail_debounce_timer.stop()
        if self._detail_worker is not None and self._detail_worker.isRunning():
            self._detail_worker.wait(800)
        self._detail_worker = None
        self._stop_animations()
        self._cancel_thumb_worker()
