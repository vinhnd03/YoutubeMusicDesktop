from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtMultimedia import QMediaDevices
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src import APP_VERSION
from src.core.cookie_exporter import (
    CookieExportResult,
    CookieExportWorker,
    delete_auth_cookies,
    inspect_cookie_file,
)
from src.core.downloader import detect_js_runtimes
from src.core.maintenance import (
    AppReleaseCheckWorker,
    AppUpdateCheckResult,
    compute_storage_usage,
    export_backup_json,
    format_bytes,
    import_backup_json,
)
from src.core.models import VALID_AUDIO_FORMATS, VALID_BITRATES, AppConfig, TrackInfo
from src.core.player import list_audio_output_devices
from src.core.ytdlp_updater import YtdlpUpdateResult, YtdlpUpdateWorker, resolve_active_ytdlp_engine
from src.database.download_repo import DownloadRepository
from src.database.playlist_repo import PlaylistRepository
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import NoWheelComboBox
from src.ui.widgets.cookie_guide_dialog import CookieGuideDialog
from src.utils.paths import get_ffmpeg_path
from src.utils.sanitize import render_filename_stem

_VIDEO_QUALITY_ITEMS = (
    ("settings.vq_best", "best"),
    ("settings.vq_2160", "2160"),
    ("settings.vq_1440", "1440"),
    ("settings.vq_1080", "1080"),
    ("settings.vq_720", "720"),
    ("settings.vq_480", "480"),
    ("settings.vq_360", "360"),
)

_VIDEO_FORMAT_ITEMS = (
    ("settings.vf_mp4", "mp4"),
    ("settings.vf_mkv", "mkv"),
    ("settings.vf_webm", "webm"),
)

_AUDIO_FORMAT_ITEMS = (
    ("settings.af_mp3", "mp3"),
    ("settings.af_m4a", "m4a"),
    ("settings.af_opus", "opus"),
    ("settings.af_flac", "flac"),
)

_TEMPLATE_PRESETS = (
    ("settings.tpl_title_artist", "%(title)s - %(artist)s.%(ext)s"),
    ("settings.tpl_artist_title", "%(artist)s - %(title)s.%(ext)s"),
    ("settings.tpl_index_title", "%(playlist_index)02d - %(title)s.%(ext)s"),
    ("settings.tpl_title_only", "%(title)s.%(ext)s"),
)


class SettingsDialog(QDialog):
    """Modal dialog with General, Music & Video, Network & Account, and System & Maintenance tabs."""

    open_eq_requested = pyqtSignal()
    backup_restored = pyqtSignal(object)  # AppConfig or None
    reset_requested = pyqtSignal()
    history_cleaned = pyqtSignal(int)

    def __init__(
        self,
        config: AppConfig,
        parent=None,
        app_data_dir: Optional[Path] = None,
        hotkey_statuses: Optional[dict[str, bool]] = None,
        downloads_active: bool = False,
        download_repo: Optional[DownloadRepository] = None,
        playlist_repo: Optional[PlaylistRepository] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("settings.title"))
        self.setMinimumWidth(720)
        self.setMinimumHeight(540)
        self._base_config = config
        self._app_data_dir = Path(app_data_dir) if app_data_dir is not None else None
        self._hotkey_statuses = dict(hotkey_statuses or {})
        self._downloads_active = bool(downloads_active)
        self._download_repo = download_repo
        self._playlist_repo = playlist_repo
        self._ytdlp_worker: Optional[YtdlpUpdateWorker] = None
        self._cookie_worker: Optional[CookieExportWorker] = None
        self._release_worker: Optional[AppReleaseCheckWorker] = None
        self._media_devices = QMediaDevices(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_general_tab(config), tr("settings.tab_general"))
        self.tabs.addTab(self._build_media_tab(config), tr("settings.tab_media"))
        self.tabs.addTab(self._build_network_tab(config), tr("settings.tab_network"))
        self.tabs.addTab(self._build_system_tab(config), tr("settings.tab_system"))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if save_btn is not None:
            save_btn.setText(tr("settings.save"))
            save_btn.setObjectName("primaryButton")
            save_btn.setMinimumWidth(132)
            save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            save_btn.setDefault(True)
            save_btn.style().unpolish(save_btn)
            save_btn.style().polish(save_btn)
        if cancel_btn is not None:
            cancel_btn.setText(tr("common.cancel"))
            cancel_btn.setMinimumWidth(86)
            cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        root.addWidget(self.tabs)
        root.addWidget(buttons)
        self._refresh_ffmpeg_status()
        self._refresh_js_runtime_status()
        self._refresh_ytdlp_status()
        self._refresh_hotkey_status()
        self._refresh_cookie_status()
        self._refresh_storage_summary()
        self._sync_audio_format_constraints()
        self._sync_video_format_constraints()
        self._update_template_preview()
        self._media_devices.audioOutputsChanged.connect(lambda: self._refresh_audio_outputs())

    def _wrap_scroll(self, host: QWidget) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("previewScroll")
        host.setObjectName("previewContentHost")
        scroll.setWidget(host)
        return scroll

    def _make_browse_button(self, parent: QWidget, slot) -> QPushButton:
        btn = QPushButton(tr("common.browse"), parent)
        btn.setMinimumWidth(86)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(slot)
        return btn

    def _build_general_tab(self, config: AppConfig) -> QWidget:
        host = QWidget(self)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(14)

        form = QFormLayout()
        form.setVerticalSpacing(11)
        form.setHorizontalSpacing(16)

        self.language_combo = NoWheelComboBox(host)
        self.language_combo.addItem(tr("settings.lang_en"), "en")
        self.language_combo.addItem(tr("settings.lang_vi"), "vi")
        lang_idx = self.language_combo.findData(config.language)
        if lang_idx >= 0:
            self.language_combo.setCurrentIndex(lang_idx)
        form.addRow(tr("settings.language"), self.language_combo)

        self.theme_combo = NoWheelComboBox(host)
        self.theme_combo.addItem(tr("settings.theme_dark"), "dark")
        self.theme_combo.addItem(tr("settings.theme_light"), "light")
        theme_idx = self.theme_combo.findData(config.theme)
        if theme_idx >= 0:
            self.theme_combo.setCurrentIndex(theme_idx)
        form.addRow(tr("settings.theme"), self.theme_combo)

        self.default_mode_combo = NoWheelComboBox(host)
        self.default_mode_combo.addItem(tr("common.audio_mp3"), "audio")
        self.default_mode_combo.addItem(tr("common.video"), "video")
        m_idx = self.default_mode_combo.findData(config.download_mode)
        if m_idx >= 0:
            self.default_mode_combo.setCurrentIndex(m_idx)
        form.addRow(tr("settings.default_mode"), self.default_mode_combo)
        outer.addLayout(form)

        # Desktop & Automation Group
        desktop_group = QGroupBox(tr("settings.group_desktop"), host)
        desktop_layout = QVBoxLayout(desktop_group)
        desktop_layout.setContentsMargins(14, 14, 14, 14)
        desktop_layout.setSpacing(8)

        self.minimize_tray_cb = QCheckBox(tr("settings.minimize_to_tray"), desktop_group)
        self.minimize_tray_cb.setChecked(config.minimize_to_tray_on_close)
        desktop_layout.addWidget(self.minimize_tray_cb)

        self.tray_notifications_cb = QCheckBox(tr("settings.tray_notifications"), desktop_group)
        self.tray_notifications_cb.setChecked(config.tray_notifications_enabled)
        desktop_layout.addWidget(self.tray_notifications_cb)

        self.start_with_windows_cb = QCheckBox(tr("settings.start_with_windows"), desktop_group)
        self.start_with_windows_cb.setChecked(config.start_with_windows)
        self.start_with_windows_cb.setEnabled(os.name == "nt")
        desktop_layout.addWidget(self.start_with_windows_cb)

        self.global_hotkeys_cb = QCheckBox(tr("settings.global_hotkeys"), desktop_group)
        self.global_hotkeys_cb.setChecked(config.global_hotkeys_enabled)
        desktop_layout.addWidget(self.global_hotkeys_cb)

        self.hotkeys_status_label = QLabel("", desktop_group)
        self.hotkeys_status_label.setObjectName("mutedLabel")
        self.hotkeys_status_label.setWordWrap(True)
        desktop_layout.addWidget(self.hotkeys_status_label)

        self.clipboard_monitor_cb = QCheckBox(tr("settings.clipboard_monitor"), desktop_group)
        self.clipboard_monitor_cb.setChecked(config.clipboard_monitor_enabled)
        self.clipboard_monitor_cb.toggled.connect(lambda c: self.clipboard_auto_fetch_cb.setEnabled(c))
        desktop_layout.addWidget(self.clipboard_monitor_cb)

        self.clipboard_auto_fetch_cb = QCheckBox(tr("settings.clipboard_auto_fetch"), desktop_group)
        self.clipboard_auto_fetch_cb.setChecked(config.clipboard_auto_fetch)
        self.clipboard_auto_fetch_cb.setEnabled(config.clipboard_monitor_enabled)
        desktop_layout.addWidget(self.clipboard_auto_fetch_cb)
        outer.addWidget(desktop_group)

        # Playback & Audio Output Group
        playback_group = QGroupBox(tr("settings.tab_playback"), host)
        p_layout = QVBoxLayout(playback_group)
        p_layout.setContentsMargins(14, 14, 14, 14)
        p_layout.setSpacing(8)

        p_form = QFormLayout()
        p_form.setVerticalSpacing(10)
        p_form.setHorizontalSpacing(16)
        audio_output_row = QHBoxLayout()
        self.audio_output_combo = NoWheelComboBox(playback_group)
        self.audio_output_combo.setToolTip(tr("settings.audio_output_tip"))
        self.audio_output_refresh_btn = QPushButton(playback_group)
        self.audio_output_refresh_btn.setFixedWidth(36)
        self.audio_output_refresh_btn.setIcon(get_icon("refresh", theme_icon_color(config.theme), 16))
        self.audio_output_refresh_btn.setToolTip(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setAccessibleName(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_output_refresh_btn.clicked.connect(lambda: self._refresh_audio_outputs())
        audio_output_row.addWidget(self.audio_output_combo, stretch=1)
        audio_output_row.addWidget(self.audio_output_refresh_btn)
        p_form.addRow(tr("settings.audio_output"), audio_output_row)
        self._refresh_audio_outputs(preserve_device_id=config.audio_output_device_id)
        p_layout.addLayout(p_form)

        self.autoplay_cb = QCheckBox(tr("settings.autoplay_next"), playback_group)
        self.autoplay_cb.setChecked(config.autoplay_next)
        p_layout.addWidget(self.autoplay_cb)

        self.auto_play_after_download_cb = QCheckBox(tr("settings.auto_play_after_download"), playback_group)
        self.auto_play_after_download_cb.setChecked(config.auto_play_after_download)
        p_layout.addWidget(self.auto_play_after_download_cb)

        self.resume_last_track_cb = QCheckBox(tr("settings.resume_last_track"), playback_group)
        self.resume_last_track_cb.setChecked(config.resume_last_track)
        p_layout.addWidget(self.resume_last_track_cb)

        self.play_videos_in_app_cb = QCheckBox(tr("settings.play_videos_in_app"), playback_group)
        self.play_videos_in_app_cb.setChecked(config.play_videos_in_app)
        p_layout.addWidget(self.play_videos_in_app_cb)

        self.lyrics_auto_fetch_cb = QCheckBox(tr("settings.lyrics_auto_fetch"), playback_group)
        self.lyrics_auto_fetch_cb.setChecked(config.lyrics_auto_fetch)
        p_layout.addWidget(self.lyrics_auto_fetch_cb)

        dsp_row = QHBoxLayout()
        self.loudness_norm_cb = QCheckBox(tr("settings.loudness_norm"), playback_group)
        self.loudness_norm_cb.setChecked(config.loudness_norm_enabled)
        self.loudness_target_spin = QDoubleSpinBox(playback_group)
        self.loudness_target_spin.setRange(-24.0, -8.0)
        self.loudness_target_spin.setSingleStep(0.5)
        self.loudness_target_spin.setSuffix(" LUFS")
        self.loudness_target_spin.setMinimumWidth(116)
        self.loudness_target_spin.setValue(max(-24.0, min(-8.0, float(config.loudness_target_lufs))))
        open_eq_btn = QPushButton(tr("settings.open_eq_btn"), playback_group)
        open_eq_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_eq_btn.clicked.connect(self.open_eq_requested.emit)
        dsp_row.addWidget(self.loudness_norm_cb, stretch=1)
        dsp_row.addWidget(self.loudness_target_spin)
        dsp_row.addWidget(open_eq_btn)
        p_layout.addLayout(dsp_row)

        outer.addWidget(playback_group)
        outer.addStretch(1)
        return self._wrap_scroll(host)

    def _build_media_tab(self, config: AppConfig) -> QWidget:
        host = QWidget(self)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        audio_group = QGroupBox(tr("settings.group_audio"), host)
        audio_form = QFormLayout(audio_group)
        audio_form.setContentsMargins(14, 14, 14, 14)
        audio_form.setVerticalSpacing(10)
        audio_form.setHorizontalSpacing(16)

        dir_row = QHBoxLayout()
        self.download_dir_input = QLineEdit(config.download_dir, audio_group)
        browse_dir_btn = self._make_browse_button(audio_group, self._browse_download_dir)
        dir_row.addWidget(self.download_dir_input, stretch=1)
        dir_row.addWidget(browse_dir_btn)
        audio_form.addRow(tr("settings.download_dir"), dir_row)

        self.audio_format_combo = NoWheelComboBox(audio_group)
        for key, value in _AUDIO_FORMAT_ITEMS:
            self.audio_format_combo.addItem(tr(key), value)
        af_idx = self.audio_format_combo.findData(config.audio_format if config.audio_format in VALID_AUDIO_FORMATS else "mp3")
        if af_idx >= 0:
            self.audio_format_combo.setCurrentIndex(af_idx)
        self.audio_format_combo.currentIndexChanged.connect(self._sync_audio_format_constraints)
        audio_form.addRow(tr("settings.audio_format"), self.audio_format_combo)

        self.bitrate_combo = NoWheelComboBox(audio_group)
        for br in VALID_BITRATES:
            self.bitrate_combo.addItem(f"{br} kbps", br)
        idx = self.bitrate_combo.findData(config.bitrate_kbps)
        if idx >= 0:
            self.bitrate_combo.setCurrentIndex(idx)
        audio_form.addRow(tr("settings.bitrate"), self.bitrate_combo)

        self.embed_thumb_cb = QCheckBox(tr("settings.embed_thumb"), audio_group)
        self.embed_thumb_cb.setChecked(config.embed_thumbnail)
        audio_form.addRow("", self.embed_thumb_cb)

        self.crop_square_cb = QCheckBox(tr("settings.crop_square"), audio_group)
        self.crop_square_cb.setChecked(config.crop_thumbnail_square)
        audio_form.addRow("", self.crop_square_cb)

        self.write_metadata_cb = QCheckBox(tr("settings.write_metadata"), audio_group)
        self.write_metadata_cb.setChecked(config.write_metadata)
        audio_form.addRow("", self.write_metadata_cb)

        self.download_loudnorm_cb = QCheckBox(tr("settings.download_loudnorm"), audio_group)
        self.download_loudnorm_cb.setChecked(config.download_loudnorm_enabled)
        audio_form.addRow("", self.download_loudnorm_cb)

        # Naming & Playlist Organization
        naming_group = QGroupBox(tr("settings.group_naming"), host)
        naming_form = QFormLayout(naming_group)
        naming_form.setContentsMargins(14, 14, 14, 14)
        naming_form.setVerticalSpacing(10)
        naming_form.setHorizontalSpacing(16)

        self.filename_preset_combo = NoWheelComboBox(naming_group)
        for label_key, tpl in _TEMPLATE_PRESETS:
            self.filename_preset_combo.addItem(tr(label_key), tpl)
        self.filename_preset_combo.addItem(tr("settings.tpl_custom"), "__custom__")
        preset_idx = self.filename_preset_combo.findData(config.filename_template)
        self.filename_preset_combo.setCurrentIndex(preset_idx if preset_idx >= 0 else self.filename_preset_combo.count() - 1)
        self.filename_preset_combo.currentIndexChanged.connect(self._on_template_preset_changed)
        naming_form.addRow(tr("settings.filename_preset"), self.filename_preset_combo)

        self.filename_template_input = QLineEdit(config.filename_template, naming_group)
        self.filename_template_input.textChanged.connect(self._update_template_preview)
        naming_form.addRow(tr("settings.filename_template"), self.filename_template_input)

        self.filename_preview_label = QLabel("", naming_group)
        self.filename_preview_label.setObjectName("mutedLabel")
        self.filename_preview_label.setWordWrap(True)
        naming_form.addRow(tr("settings.filename_preview"), self.filename_preview_label)

        self.playlist_subfolder_cb = QCheckBox(tr("settings.playlist_subfolder"), naming_group)
        self.playlist_subfolder_cb.setChecked(config.playlist_create_subfolder)
        naming_form.addRow("", self.playlist_subfolder_cb)

        self.auto_create_playlist_cb = QCheckBox(tr("settings.auto_create_playlist"), naming_group)
        self.auto_create_playlist_cb.setChecked(config.auto_create_local_playlist)
        naming_form.addRow("", self.auto_create_playlist_cb)

        self.sponsorblock_cb = QCheckBox(tr("settings.sponsorblock_enabled"), naming_group)
        self.sponsorblock_cb.setChecked(config.sponsorblock_enabled)
        self.sponsorblock_cb.toggled.connect(lambda c: self.sponsorblock_cats_input.setEnabled(c))
        naming_form.addRow("", self.sponsorblock_cb)

        self.sponsorblock_cats_input = QLineEdit(config.sponsorblock_categories, naming_group)
        self.sponsorblock_cats_input.setEnabled(config.sponsorblock_enabled)
        naming_form.addRow(tr("settings.sponsorblock_categories"), self.sponsorblock_cats_input)

        video_group = QGroupBox(tr("settings.group_video"), host)
        video_form = QFormLayout(video_group)
        video_form.setContentsMargins(14, 14, 14, 14)
        video_form.setVerticalSpacing(10)
        video_form.setHorizontalSpacing(16)

        vdir_row = QHBoxLayout()
        self.video_dir_input = QLineEdit(config.video_download_dir, video_group)
        self.video_dir_input.setPlaceholderText(tr("settings.video_dir_placeholder"))
        browse_vdir_btn = self._make_browse_button(video_group, self._browse_video_dir)
        vdir_row.addWidget(self.video_dir_input, stretch=1)
        vdir_row.addWidget(browse_vdir_btn)
        video_form.addRow(tr("settings.video_dir"), vdir_row)

        self.video_format_combo = NoWheelComboBox(video_group)
        for key, value in _VIDEO_FORMAT_ITEMS:
            self.video_format_combo.addItem(tr(key), value)
        vf_idx = self.video_format_combo.findData(config.video_format)
        if vf_idx >= 0:
            self.video_format_combo.setCurrentIndex(vf_idx)
        self.video_format_combo.currentIndexChanged.connect(self._sync_video_format_constraints)
        video_form.addRow(tr("settings.video_format"), self.video_format_combo)

        self.video_quality_combo = NoWheelComboBox(video_group)
        for key, value in _VIDEO_QUALITY_ITEMS:
            self.video_quality_combo.addItem(tr(key), value)
        vq_idx = self.video_quality_combo.findData(str(config.video_quality))
        if vq_idx >= 0:
            self.video_quality_combo.setCurrentIndex(vq_idx)
        video_form.addRow(tr("settings.video_quality"), self.video_quality_combo)

        self.embed_video_thumb_cb = QCheckBox(tr("settings.embed_video_thumb"), video_group)
        self.embed_video_thumb_cb.setChecked(config.embed_video_thumbnail)
        video_form.addRow("", self.embed_video_thumb_cb)

        self.embed_video_meta_cb = QCheckBox(tr("settings.embed_video_meta"), video_group)
        self.embed_video_meta_cb.setChecked(config.embed_video_metadata)
        video_form.addRow("", self.embed_video_meta_cb)

        self.embed_subs_cb = QCheckBox(tr("settings.embed_subs"), video_group)
        self.embed_subs_cb.setChecked(config.embed_subtitles)
        self.embed_subs_cb.toggled.connect(self._sync_video_format_constraints)
        video_form.addRow("", self.embed_subs_cb)

        self.subtitle_langs_input = QLineEdit(config.subtitle_langs, video_group)
        self.subtitle_langs_input.setPlaceholderText(tr("settings.subtitle_langs_placeholder"))
        self.subtitle_langs_input.setToolTip(tr("settings.subtitle_langs_tip"))
        video_form.addRow(tr("settings.subtitle_langs"), self.subtitle_langs_input)

        self.webm_note_label = QLabel(tr("settings.webm_note"), video_group)
        self.webm_note_label.setObjectName("mutedLabel")
        self.webm_note_label.setWordWrap(True)
        video_form.addRow("", self.webm_note_label)

        layout.addWidget(audio_group)
        layout.addWidget(naming_group)
        layout.addWidget(video_group)
        layout.addStretch(1)
        return self._wrap_scroll(host)

    def _build_network_tab(self, config: AppConfig) -> QWidget:
        host = QWidget(self)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(14)

        net_group = QGroupBox(tr("settings.group_network"), host)
        net_form = QFormLayout(net_group)
        net_form.setContentsMargins(14, 14, 14, 14)
        net_form.setVerticalSpacing(10)
        net_form.setHorizontalSpacing(16)

        self.concurrency_spin = QSpinBox(net_group)
        self.concurrency_spin.setRange(1, 3)
        self.concurrency_spin.setValue(max(1, min(3, config.max_concurrent_downloads)))
        self.concurrency_spin.setToolTip(tr("settings.concurrency_tip"))
        net_form.addRow(tr("settings.concurrency"), self.concurrency_spin)

        self.rate_limit_spin = QSpinBox(net_group)
        self.rate_limit_spin.setRange(0, 100_000)
        self.rate_limit_spin.setSingleStep(512)
        self.rate_limit_spin.setSuffix(" KB/s")
        self.rate_limit_spin.setSpecialValueText(tr("settings.rate_limit_unlimited"))
        self.rate_limit_spin.setValue(max(0, int(config.download_rate_limit_kbps)))
        net_form.addRow(tr("settings.rate_limit"), self.rate_limit_spin)

        self.proxy_input = QLineEdit(config.proxy_url, net_group)
        self.proxy_input.setClearButtonEnabled(True)
        self.proxy_input.setPlaceholderText(tr("settings.proxy_placeholder"))
        net_form.addRow(tr("settings.proxy"), self.proxy_input)
        outer.addWidget(net_group)

        cookie_group = QGroupBox(tr("settings.group_cookies"), host)
        cookie_layout = QVBoxLayout(cookie_group)
        cookie_layout.setContentsMargins(14, 14, 14, 14)
        cookie_layout.setSpacing(10)

        c_form = QFormLayout()
        c_form.setVerticalSpacing(10)
        c_form.setHorizontalSpacing(16)

        self.cookies_combo = NoWheelComboBox(cookie_group)
        self.cookies_combo.addItem(tr("settings.cookies_none"), "")
        for browser in ("chrome", "edge", "firefox", "brave"):
            self.cookies_combo.addItem(browser.title(), browser)
        c_idx = self.cookies_combo.findData(config.cookies_from_browser or "")
        if c_idx >= 0:
            self.cookies_combo.setCurrentIndex(c_idx)
        c_form.addRow(tr("settings.cookies_browser"), self.cookies_combo)

        cookies_file_row = QHBoxLayout()
        self.cookies_file_input = QLineEdit(config.cookies_file, cookie_group)
        self.cookies_file_input.setClearButtonEnabled(True)
        self.cookies_file_input.setPlaceholderText(tr("settings.cookies_file_placeholder"))
        self.cookies_file_input.textChanged.connect(self._refresh_cookie_status)
        browse_cookies_btn = self._make_browse_button(cookie_group, self._browse_cookies_file)
        self.cookies_help_btn = QPushButton(cookie_group)
        self.cookies_help_btn.setObjectName("iconButton")
        self.cookies_help_btn.setFixedSize(34, 34)
        self.cookies_help_btn.setIcon(get_icon("help", theme_icon_color(config.theme), 17))
        self.cookies_help_btn.setToolTip(tr("settings.cookies_help_tip"))
        self.cookies_help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookies_help_btn.clicked.connect(self._open_cookie_guide)
        cookies_file_row.addWidget(self.cookies_file_input, stretch=1)
        cookies_file_row.addWidget(browse_cookies_btn)
        cookies_file_row.addWidget(self.cookies_help_btn)
        c_form.addRow(tr("settings.cookies_file"), cookies_file_row)
        cookie_layout.addLayout(c_form)

        # 1-Click CDP Cookie Export Controls (split across 2 rows so narrow/localized labels never clip)
        cdp_primary_row = QHBoxLayout()
        cdp_primary_row.setSpacing(8)
        cdp_secondary_row = QHBoxLayout()
        cdp_secondary_row.setSpacing(8)
        self.cookie_login_btn = QPushButton(tr("settings.cookie_login_btn"), cookie_group)
        self.cookie_login_btn.setObjectName("primaryButton")
        self.cookie_login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_login_btn.clicked.connect(lambda: self._start_cookie_export(refresh_mode=False))

        self.cookie_refresh_btn = QPushButton(tr("settings.cookie_refresh_btn"), cookie_group)
        self.cookie_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_refresh_btn.clicked.connect(lambda: self._start_cookie_export(refresh_mode=True))

        self.cookie_save_now_btn = QPushButton(tr("settings.cookie_save_now_btn"), cookie_group)
        self.cookie_save_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_save_now_btn.clicked.connect(self._capture_cookies_now)
        self.cookie_save_now_btn.hide()

        self.cookie_cancel_btn = QPushButton(tr("common.cancel"), cookie_group)
        self.cookie_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_cancel_btn.clicked.connect(self._cancel_cookie_export)
        self.cookie_cancel_btn.hide()

        self.cookie_logout_btn = QPushButton(tr("settings.cookie_logout_btn"), cookie_group)
        self.cookie_logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_logout_btn.clicked.connect(self._logout_and_delete_cookies)

        self.cookie_guide_btn = QPushButton(tr("settings.cookie_guide_btn"), cookie_group)
        self.cookie_guide_btn.setIcon(get_icon("help", theme_icon_color(config.theme), 15))
        self.cookie_guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookie_guide_btn.clicked.connect(self._open_cookie_guide)

        cdp_primary_row.addWidget(self.cookie_login_btn)
        cdp_primary_row.addWidget(self.cookie_refresh_btn)
        cdp_primary_row.addWidget(self.cookie_logout_btn)
        cdp_primary_row.addStretch()

        cdp_secondary_row.addWidget(self.cookie_save_now_btn)
        cdp_secondary_row.addWidget(self.cookie_cancel_btn)
        cdp_secondary_row.addStretch()
        cdp_secondary_row.addWidget(self.cookie_guide_btn)

        cookie_layout.addLayout(cdp_primary_row)
        cookie_layout.addLayout(cdp_secondary_row)

        self.cookie_beginner_hint = QLabel(tr("settings.cookie_beginner_hint"), cookie_group)
        self.cookie_beginner_hint.setObjectName("mutedLabel")
        self.cookie_beginner_hint.setWordWrap(True)
        cookie_layout.addWidget(self.cookie_beginner_hint)

        self.cookie_status_label = QLabel("", cookie_group)
        self.cookie_status_label.setObjectName("mutedLabel")
        self.cookie_status_label.setWordWrap(True)
        cookie_layout.addWidget(self.cookie_status_label)

        self.cookie_warning_label = QLabel(tr("settings.cookie_alt_account_note"), cookie_group)
        self.cookie_warning_label.setObjectName("mutedLabel")
        self.cookie_warning_label.setWordWrap(True)
        cookie_layout.addWidget(self.cookie_warning_label)

        outer.addWidget(cookie_group)
        outer.addStretch(1)
        return self._wrap_scroll(host)

    def _build_system_tab(self, config: AppConfig) -> QWidget:
        host = QWidget(self)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(14)

        tools_group = QGroupBox(tr("settings.group_tools"), host)
        tools_form = QFormLayout(tools_group)
        tools_form.setContentsMargins(14, 14, 14, 14)
        tools_form.setVerticalSpacing(10)
        tools_form.setHorizontalSpacing(16)

        ffmpeg_row = QHBoxLayout()
        self.ffmpeg_input = QLineEdit(config.ffmpeg_custom_path, tools_group)
        self.ffmpeg_input.setPlaceholderText(tr("settings.ffmpeg_placeholder"))
        self.ffmpeg_input.textChanged.connect(self._refresh_ffmpeg_status)
        browse_ff_btn = self._make_browse_button(tools_group, self._browse_ffmpeg)
        ffmpeg_row.addWidget(self.ffmpeg_input, stretch=1)
        ffmpeg_row.addWidget(browse_ff_btn)
        tools_form.addRow(tr("settings.ffmpeg_path"), ffmpeg_row)

        self.ffmpeg_status_label = QLabel(tools_group)
        self.ffmpeg_status_label.setWordWrap(True)
        tools_form.addRow(tr("settings.ffmpeg_status"), self.ffmpeg_status_label)

        self.js_runtime_status_label = QLabel(tools_group)
        self.js_runtime_status_label.setWordWrap(True)
        tools_form.addRow(tr("settings.js_runtime_status"), self.js_runtime_status_label)
        outer.addWidget(tools_group)

        # yt-dlp Engine Group
        ytdlp_group = QGroupBox(tr("settings.group_ytdlp"), host)
        ytdlp_layout = QVBoxLayout(ytdlp_group)
        ytdlp_layout.setContentsMargins(14, 14, 14, 14)
        ytdlp_layout.setSpacing(8)

        ver_row = QHBoxLayout()
        ver_row.addWidget(QLabel(tr("settings.ytdlp_version"), ytdlp_group))
        self.ytdlp_version_label = QLabel("", ytdlp_group)
        self.ytdlp_version_label.setObjectName("mutedLabel")
        ver_row.addWidget(self.ytdlp_version_label, stretch=1)
        self.ytdlp_update_btn = QPushButton(tr("settings.ytdlp_update_btn"), ytdlp_group)
        self.ytdlp_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ytdlp_update_btn.clicked.connect(self._on_update_ytdlp_clicked)
        ver_row.addWidget(self.ytdlp_update_btn)
        ytdlp_layout.addLayout(ver_row)

        self.ytdlp_prefer_ext_cb = QCheckBox(tr("settings.ytdlp_prefer_external"), ytdlp_group)
        self.ytdlp_prefer_ext_cb.setChecked(config.ytdlp_prefer_external_binary)
        ytdlp_layout.addWidget(self.ytdlp_prefer_ext_cb)

        self.ytdlp_status_label = QLabel("", ytdlp_group)
        self.ytdlp_status_label.setObjectName("mutedLabel")
        self.ytdlp_status_label.setWordWrap(True)
        ytdlp_layout.addWidget(self.ytdlp_status_label)

        app_ver_row = QHBoxLayout()
        app_ver_row.addWidget(QLabel(tr("settings.app_version"), ytdlp_group))
        self.app_version_label = QLabel(f"v{APP_VERSION}", ytdlp_group)
        self.app_version_label.setObjectName("mutedLabel")
        app_ver_row.addWidget(self.app_version_label, stretch=1)
        self.app_update_btn = QPushButton(tr("settings.app_check_update_btn"), ytdlp_group)
        self.app_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.app_update_btn.clicked.connect(self._on_check_app_update)
        app_ver_row.addWidget(self.app_update_btn)
        ytdlp_layout.addLayout(app_ver_row)

        self.app_update_status_label = QLabel("", ytdlp_group)
        self.app_update_status_label.setObjectName("mutedLabel")
        self.app_update_status_label.setWordWrap(True)
        self.app_update_status_label.setOpenExternalLinks(True)
        ytdlp_layout.addWidget(self.app_update_status_label)
        outer.addWidget(ytdlp_group)

        # Maintenance & Backup Group
        maint_group = QGroupBox(tr("settings.group_maintenance"), host)
        maint_layout = QVBoxLayout(maint_group)
        maint_layout.setContentsMargins(14, 14, 14, 14)
        maint_layout.setSpacing(10)

        self.storage_summary_label = QLabel("", maint_group)
        self.storage_summary_label.setObjectName("mutedLabel")
        self.storage_summary_label.setWordWrap(True)
        maint_layout.addWidget(self.storage_summary_label)

        row_open = QHBoxLayout()
        row_open.setSpacing(8)
        self.open_data_btn = QPushButton(tr("settings.open_data_dir"), maint_group)
        self.open_data_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_data_btn.clicked.connect(self._open_data_dir)
        self.open_log_btn = QPushButton(tr("settings.open_log_file"), maint_group)
        self.open_log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_log_btn.clicked.connect(self._open_log_file)
        self.clean_missing_btn = QPushButton(tr("settings.clean_missing_btn"), maint_group)
        self.clean_missing_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clean_missing_btn.clicked.connect(self._clean_missing_records)
        row_open.addWidget(self.open_data_btn)
        row_open.addWidget(self.open_log_btn)
        row_open.addWidget(self.clean_missing_btn)
        row_open.addStretch()
        maint_layout.addLayout(row_open)

        row_backup = QHBoxLayout()
        row_backup.setSpacing(8)
        self.export_backup_btn = QPushButton(tr("settings.export_backup_btn"), maint_group)
        self.export_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_backup_btn.clicked.connect(self._export_backup)
        self.import_backup_btn = QPushButton(tr("settings.import_backup_btn"), maint_group)
        self.import_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_backup_btn.clicked.connect(self._import_backup)
        self.reset_settings_btn = QPushButton(tr("settings.reset_defaults_btn"), maint_group)
        self.reset_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_settings_btn.clicked.connect(self._reset_defaults)
        row_backup.addWidget(self.export_backup_btn)
        row_backup.addWidget(self.import_backup_btn)
        row_backup.addWidget(self.reset_settings_btn)
        row_backup.addStretch()
        maint_layout.addLayout(row_backup)

        outer.addWidget(maint_group)
        outer.addStretch(1)
        return self._wrap_scroll(host)

    def focus_cookies_section(self) -> None:
        self.tabs.setCurrentIndex(2)
        self.cookies_file_input.setFocus()
        self.cookies_file_input.selectAll()

    def _open_cookie_guide(self) -> None:
        dlg = CookieGuideDialog(theme=self._base_config.theme, parent=self)
        if dlg.exec() and dlg.open_settings_requested:
            self.focus_cookies_section()

    def _sync_audio_format_constraints(self) -> None:
        fmt = str(self.audio_format_combo.currentData() or "mp3")
        self.bitrate_combo.setEnabled(fmt != "flac")

    def _sync_video_format_constraints(self) -> None:
        fmt = str(self.video_format_combo.currentData() or "mp4")
        supports_embed = fmt in ("mp4", "mkv")
        self.embed_video_thumb_cb.setEnabled(supports_embed)
        self.embed_subs_cb.setEnabled(supports_embed)
        self.subtitle_langs_input.setEnabled(supports_embed and self.embed_subs_cb.isChecked())
        self.webm_note_label.setVisible(not supports_embed)

    def _on_template_preset_changed(self) -> None:
        data = str(self.filename_preset_combo.currentData() or "")
        if data and data != "__custom__":
            self.filename_template_input.setText(data)

    def _update_template_preview(self) -> None:
        sample = TrackInfo(
            video_id="dQw4w9WgXcQ",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Never Gonna Give You Up",
            artist="Rick Astley",
            playlist_index=1,
        )
        fmt = str(self.audio_format_combo.currentData() or "mp3")
        stem = render_filename_stem(self.filename_template_input.text().strip(), sample)
        self.filename_preview_label.setText(f"{stem}.{fmt}")

    def _browse_download_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, tr("settings.browse_music_dir"), self.download_dir_input.text()
        )
        if selected:
            self.download_dir_input.setText(selected)

    def _browse_video_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            tr("settings.browse_video_dir"),
            self.video_dir_input.text() or self.download_dir_input.text(),
        )
        if selected:
            self.video_dir_input.setText(selected)

    def _browse_cookies_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("settings.browse_cookies"),
            self.cookies_file_input.text(),
            tr("settings.browse_cookies_filter"),
        )
        if selected:
            self.cookies_file_input.setText(selected)

    def _browse_ffmpeg(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("settings.browse_ffmpeg"),
            self.ffmpeg_input.text(),
            tr("settings.browse_ffmpeg_filter"),
        )
        if selected:
            self.ffmpeg_input.setText(selected)

    def _refresh_audio_outputs(self, preserve_device_id: Optional[str] = None) -> None:
        if preserve_device_id is not None:
            selected_id = str(preserve_device_id).strip()
        else:
            selected_id = str(self.audio_output_combo.currentData() or "").strip()

        devices = list_audio_output_devices()
        default_name = next((desc for _id, desc, is_def in devices if is_def), "")

        self.audio_output_combo.blockSignals(True)
        try:
            self.audio_output_combo.clear()
            default_label = (
                tr("settings.audio_output_default_named", name=default_name)
                if default_name
                else tr("settings.audio_output_default")
            )
            self.audio_output_combo.addItem(default_label, "")
            found_selected = selected_id == ""
            for dev_id, desc, _is_default in devices:
                self.audio_output_combo.addItem(desc, dev_id)
                if dev_id == selected_id:
                    found_selected = True
            if selected_id and not found_selected:
                self.audio_output_combo.addItem(tr("settings.audio_output_missing"), selected_id)
            target_idx = self.audio_output_combo.findData(selected_id)
            self.audio_output_combo.setCurrentIndex(target_idx if target_idx >= 0 else 0)
        finally:
            self.audio_output_combo.blockSignals(False)

    def _refresh_ffmpeg_status(self) -> None:
        found = get_ffmpeg_path(self.ffmpeg_input.text().strip())
        if found is not None:
            self.ffmpeg_status_label.setText(tr("settings.ffmpeg_found", path=found))
            self.ffmpeg_status_label.setStyleSheet("color: #16a34a;")
        else:
            self.ffmpeg_status_label.setText(tr("settings.ffmpeg_missing"))
            self.ffmpeg_status_label.setStyleSheet("color: #dc2626;")

    def _refresh_js_runtime_status(self) -> None:
        runtimes = detect_js_runtimes()
        if runtimes:
            desc = ", ".join(f"{name} ({meta.get('path', '')})" for name, meta in runtimes.items())
            self.js_runtime_status_label.setText(tr("settings.js_runtime_found", detail=desc))
            self.js_runtime_status_label.setStyleSheet("color: #16a34a;")
        else:
            self.js_runtime_status_label.setText(tr("settings.js_runtime_missing"))
            self.js_runtime_status_label.setStyleSheet("color: #dc2626;")

    def _refresh_hotkey_status(self) -> None:
        if not self._base_config.global_hotkeys_enabled:
            self.hotkeys_status_label.setText(tr("settings.hotkeys_status_off"))
            return
        if not self._hotkey_statuses:
            self.hotkeys_status_label.setText("")
            return
        conflicts = [label for label, ok in self._hotkey_statuses.items() if not ok]
        if conflicts:
            self.hotkeys_status_label.setText(
                tr("settings.hotkeys_status_conflict", labels=", ".join(conflicts))
            )
        else:
            self.hotkeys_status_label.setText(
                tr("settings.hotkeys_status_ok", count=len(self._hotkey_statuses))
            )

    def _refresh_cookie_status(self) -> None:
        raw = self.cookies_file_input.text().strip()
        if not raw:
            self.cookie_status_label.setText(tr("settings.cookie_status_none"))
            self.cookie_status_label.setStyleSheet("")
            return
        path = Path(raw).expanduser()
        if path.is_file():
            try:
                ts = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                ts = "?"
            audit = inspect_cookie_file(path)
            status = tr("settings.cookie_status_ready", path=path.name, updated=ts)
            if audit.extra_count > 0:
                status = f"{status} — " + tr(
                    "settings.cookie_audit_extra",
                    essential=audit.essential_count,
                    extra=audit.extra_count,
                )
                self.cookie_status_label.setStyleSheet("color: #d97706;")
            elif audit.essential_count > 0:
                status = f"{status} — " + tr(
                    "settings.cookie_audit_clean",
                    essential=audit.essential_count,
                )
                self.cookie_status_label.setStyleSheet("")
            else:
                self.cookie_status_label.setStyleSheet("")
            self.cookie_status_label.setText(status)
        else:
            self.cookie_status_label.setText(tr("settings.cookie_status_missing", path=raw))
            self.cookie_status_label.setStyleSheet("color: #dc2626;")

    def _start_cookie_export(self, refresh_mode: bool) -> None:
        if self._cookie_worker is not None and self._cookie_worker.isRunning():
            return
        target_dir = self._app_data_dir or Path.cwd()
        self.cookie_login_btn.setEnabled(False)
        self.cookie_refresh_btn.setEnabled(False)
        self.cookie_logout_btn.setEnabled(False)
        self.cookie_save_now_btn.show()
        self.cookie_cancel_btn.show()
        self.cookie_status_label.setText(tr("settings.cookie_exporting"))
        self.cookie_status_label.setStyleSheet("")

        preferred_browser = str(self.cookies_combo.currentData() or "").strip() or None
        self._cookie_worker = CookieExportWorker(
            target_dir,
            refresh_mode=refresh_mode,
            preferred_browser=preferred_browser,
            parent=self,
        )
        self._cookie_worker.status_changed.connect(self.cookie_status_label.setText)
        self._cookie_worker.completed.connect(self._on_cookie_export_done)
        self._cookie_worker.finished.connect(self._cleanup_cookie_worker)
        self._cookie_worker.start()

    def _capture_cookies_now(self) -> None:
        if self._cookie_worker is not None:
            self._cookie_worker.request_capture_now()

    def _cancel_cookie_export(self) -> None:
        if self._cookie_worker is not None:
            self._cookie_worker.request_cancel()

    def _on_cookie_export_done(self, result: CookieExportResult) -> None:
        self.cookie_login_btn.setEnabled(True)
        self.cookie_refresh_btn.setEnabled(True)
        self.cookie_logout_btn.setEnabled(True)
        self.cookie_save_now_btn.hide()
        self.cookie_cancel_btn.hide()

        if result.cancelled:
            self.cookie_status_label.setText(tr("settings.cookie_cancelled"))
            self.cookie_status_label.setStyleSheet("")
            return
        if result.ok and result.cookies_path is not None:
            self.cookies_file_input.setText(str(result.cookies_path))
            if result.filtered_count > 0:
                self.cookie_status_label.setText(
                    tr("settings.cookie_saved_filtered", count=result.cookie_count, filtered=result.filtered_count)
                )
            else:
                self.cookie_status_label.setText(tr("settings.cookie_saved", count=result.cookie_count))
            self.cookie_status_label.setStyleSheet("color: #16a34a;")
        else:
            self.cookie_status_label.setText(tr("settings.cookie_failed", error=result.error))
            self.cookie_status_label.setStyleSheet("color: #dc2626;")

    def _cleanup_cookie_worker(self) -> None:
        if self._cookie_worker is not None:
            self._cookie_worker.deleteLater()
            self._cookie_worker = None

    def _logout_and_delete_cookies(self) -> None:
        ans = QMessageBox.question(
            self,
            tr("settings.group_cookies"),
            tr("settings.cookie_logout_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        if self._app_data_dir is not None:
            delete_auth_cookies(self._app_data_dir, self.cookies_file_input.text().strip() or None)
        self.cookies_file_input.clear()
        self.cookie_status_label.setText(tr("settings.cookie_logged_out"))
        self.cookie_status_label.setStyleSheet("")

    def _refresh_ytdlp_status(self) -> None:
        if self._app_data_dir is None:
            from src.core.ytdlp_updater import get_bundled_ytdlp_version

            ver = get_bundled_ytdlp_version()
            self.ytdlp_version_label.setText(ver)
            return
        info = resolve_active_ytdlp_engine(self._app_data_dir, prefer_external=self.ytdlp_prefer_ext_cb.isChecked())
        src_label = tr(f"settings.ytdlp_source_{info.source}")
        self.ytdlp_version_label.setText(f"{info.version} ({src_label})")

    def _on_update_ytdlp_clicked(self) -> None:
        if self._ytdlp_worker is not None and self._ytdlp_worker.isRunning():
            return
        if self._downloads_active:
            ans = QMessageBox.question(
                self,
                tr("settings.group_ytdlp"),
                tr("settings.ytdlp_busy_warn"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                return

        target_dir = self._app_data_dir or Path.cwd()
        self.ytdlp_update_btn.setEnabled(False)
        self.ytdlp_status_label.setText(tr("settings.ytdlp_updating"))
        self.ytdlp_status_label.setStyleSheet("")

        self._ytdlp_worker = YtdlpUpdateWorker(target_dir, parent=self)
        self._ytdlp_worker.completed.connect(self._on_ytdlp_update_done)
        self._ytdlp_worker.finished.connect(self._cleanup_ytdlp_worker)
        self._ytdlp_worker.start()

    def _on_ytdlp_update_done(self, result: YtdlpUpdateResult) -> None:
        self.ytdlp_update_btn.setEnabled(True)
        if result.ok:
            msg = result.message
            if result.restart_required:
                msg = f"{msg} — {tr('settings.ytdlp_restart_note')}"
            self.ytdlp_status_label.setText(msg)
            self.ytdlp_status_label.setStyleSheet("color: #16a34a;")
            self._refresh_ytdlp_status()
        else:
            self.ytdlp_status_label.setText(tr("settings.ytdlp_failed", error=result.message))
            self.ytdlp_status_label.setStyleSheet("color: #dc2626;")

    def _cleanup_ytdlp_worker(self) -> None:
        if self._ytdlp_worker is not None:
            self._ytdlp_worker.deleteLater()
            self._ytdlp_worker = None

    def _on_check_app_update(self) -> None:
        if self._release_worker is not None and self._release_worker.isRunning():
            return
        self.app_update_btn.setEnabled(False)
        self.app_update_status_label.setText(tr("settings.app_checking_update"))
        self._release_worker = AppReleaseCheckWorker(APP_VERSION, parent=self)
        self._release_worker.completed.connect(self._on_app_update_done)
        self._release_worker.finished.connect(self._cleanup_release_worker)
        self._release_worker.start()

    def _on_app_update_done(self, result: AppUpdateCheckResult) -> None:
        self.app_update_btn.setEnabled(True)
        if not result.ok:
            self.app_update_status_label.setText(tr("settings.app_update_failed", error=result.error))
            self.app_update_status_label.setStyleSheet("color: #dc2626;")
            return
        if result.has_update:
            self.app_update_status_label.setText(
                tr("settings.app_update_available", version=result.latest_version, url=result.release_url)
            )
            self.app_update_status_label.setStyleSheet("color: #16a34a;")
        else:
            self.app_update_status_label.setText(tr("settings.app_up_to_date", version=result.current_version))
            self.app_update_status_label.setStyleSheet("")

    def _cleanup_release_worker(self) -> None:
        if self._release_worker is not None:
            self._release_worker.deleteLater()
            self._release_worker = None

    def _refresh_storage_summary(self) -> None:
        if self._app_data_dir is None:
            self.storage_summary_label.setText("")
            return
        usage = compute_storage_usage(self._app_data_dir, self._base_config)
        self.storage_summary_label.setText(
            tr(
                "settings.storage_summary",
                downloads=format_bytes(usage.downloads_bytes),
                db=format_bytes(usage.db_bytes),
                logs=format_bytes(usage.logs_bytes),
            )
        )

    def _open_data_dir(self) -> None:
        if self._app_data_dir is None:
            return
        if os.name == "nt":
            subprocess.Popen(["explorer", str(self._app_data_dir)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._app_data_dir)))

    def _open_log_file(self) -> None:
        if self._app_data_dir is None:
            return
        for candidate in (
            self._app_data_dir / "logs" / "app.log",
            self._app_data_dir / "log" / "app.log",
            self._app_data_dir / "logs",
        ):
            if candidate.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(candidate)))
                return
        QMessageBox.information(self, tr("settings.group_maintenance"), tr("settings.log_not_found"))

    def _clean_missing_records(self) -> None:
        if self._download_repo is None:
            return
        removed = self._download_repo.delete_missing()
        self.history_cleaned.emit(removed)
        self._refresh_storage_summary()
        QMessageBox.information(
            self,
            tr("settings.group_maintenance"),
            tr("settings.clean_missing_done", count=removed),
        )

    def _export_backup(self) -> None:
        if self._playlist_repo is None:
            return
        default_name = f"ytmusic_backup_{datetime.now().strftime('%Y%m%d')}.json"
        dest, _ = QFileDialog.getSaveFileName(
            self,
            tr("settings.export_backup_btn"),
            default_name,
            "JSON Files (*.json)",
        )
        if not dest:
            return
        try:
            export_backup_json(Path(dest), self.to_config(), self._playlist_repo)
            QMessageBox.information(self, tr("settings.group_maintenance"), tr("settings.backup_exported"))
        except OSError as exc:
            QMessageBox.warning(self, tr("settings.group_maintenance"), str(exc))

    def _import_backup(self) -> None:
        if self._playlist_repo is None:
            return
        src, _ = QFileDialog.getOpenFileName(
            self,
            tr("settings.import_backup_btn"),
            "",
            "JSON Files (*.json)",
        )
        if not src:
            return
        try:
            restored_cfg, pl_count, item_count = import_backup_json(Path(src), self._playlist_repo)
            self.backup_restored.emit(restored_cfg)
            QMessageBox.information(
                self,
                tr("settings.group_maintenance"),
                tr("settings.backup_imported", playlists=pl_count, items=item_count),
            )
            if restored_cfg is not None:
                self._base_config = restored_cfg
                self.accept()
        except Exception as exc:
            QMessageBox.warning(self, tr("settings.group_maintenance"), str(exc))

    def _reset_defaults(self) -> None:
        ans = QMessageBox.question(
            self,
            tr("settings.group_maintenance"),
            tr("settings.reset_defaults_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.reset_requested.emit()
            self.reject()

    def closeEvent(self, event) -> None:
        if self._cookie_worker is not None and self._cookie_worker.isRunning():
            self._cookie_worker.request_cancel()
            self._cookie_worker.wait(2500)
        if self._ytdlp_worker is not None and self._ytdlp_worker.isRunning():
            self._ytdlp_worker.wait(2000)
        if self._release_worker is not None and self._release_worker.isRunning():
            self._release_worker.wait(1500)
        super().closeEvent(event)

    def to_config(self) -> AppConfig:
        browser = str(self.cookies_combo.currentData() or "").strip() or None
        raw_tpl = self.filename_template_input.text().strip() or "%(title)s - %(artist)s.%(ext)s"
        return AppConfig(
            schema_version=4,
            download_mode=str(self.default_mode_combo.currentData() or "audio"),
            download_dir=self.download_dir_input.text().strip() or "downloads",
            audio_format=str(self.audio_format_combo.currentData() or "mp3"),
            bitrate_kbps=int(self.bitrate_combo.currentData()),
            embed_thumbnail=self.embed_thumb_cb.isChecked(),
            crop_thumbnail_square=self.crop_square_cb.isChecked(),
            write_metadata=self.write_metadata_cb.isChecked(),
            video_download_dir=self.video_dir_input.text().strip(),
            video_format=str(self.video_format_combo.currentData() or "mp4"),
            video_quality=str(self.video_quality_combo.currentData() or "best"),
            embed_subtitles=self.embed_subs_cb.isChecked(),
            subtitle_langs=self.subtitle_langs_input.text().strip() or "vi,en",
            embed_video_thumbnail=self.embed_video_thumb_cb.isChecked(),
            embed_video_metadata=self.embed_video_meta_cb.isChecked(),
            filename_template=raw_tpl,
            theme=str(self.theme_combo.currentData()),
            language=str(self.language_combo.currentData() or "en"),
            volume=self._base_config.volume,
            audio_output_device_id=str(self.audio_output_combo.currentData() or "").strip(),
            autoplay_next=self.autoplay_cb.isChecked(),
            auto_play_after_download=self.auto_play_after_download_cb.isChecked(),
            shuffle_enabled=self._base_config.shuffle_enabled,
            repeat_mode=self._base_config.repeat_mode,
            local_music_dir=self._base_config.local_music_dir,
            max_concurrent_downloads=int(self.concurrency_spin.value()),
            cookies_from_browser=browser,
            cookies_file=self.cookies_file_input.text().strip(),
            ffmpeg_custom_path=self.ffmpeg_input.text().strip(),
            resume_last_track=self.resume_last_track_cb.isChecked(),
            mini_player_pos_x=self._base_config.mini_player_pos_x,
            mini_player_pos_y=self._base_config.mini_player_pos_y,
            mini_player_always_on_top=self._base_config.mini_player_always_on_top,
            minimize_to_tray_on_close=self.minimize_tray_cb.isChecked(),
            tray_close_hint_shown=self._base_config.tray_close_hint_shown,
            global_hotkeys_enabled=self.global_hotkeys_cb.isChecked(),
            clipboard_monitor_enabled=self.clipboard_monitor_cb.isChecked(),
            clipboard_auto_fetch=self.clipboard_auto_fetch_cb.isChecked(),
            play_videos_in_app=self.play_videos_in_app_cb.isChecked(),
            eq_enabled=self._base_config.eq_enabled,
            eq_preset=self._base_config.eq_preset,
            eq_bands_db=list(self._base_config.eq_bands_db),
            loudness_norm_enabled=self.loudness_norm_cb.isChecked(),
            loudness_target_lufs=float(self.loudness_target_spin.value()),
            lyrics_auto_fetch=self.lyrics_auto_fetch_cb.isChecked(),
            ytdlp_prefer_external_binary=self.ytdlp_prefer_ext_cb.isChecked(),
            local_scan_recursive=self._base_config.local_scan_recursive,
            tray_notifications_enabled=self.tray_notifications_cb.isChecked(),
            start_with_windows=self.start_with_windows_cb.isChecked(),
            playlist_create_subfolder=self.playlist_subfolder_cb.isChecked(),
            download_rate_limit_kbps=int(self.rate_limit_spin.value()),
            proxy_url=self.proxy_input.text().strip(),
            sponsorblock_enabled=self.sponsorblock_cb.isChecked(),
            sponsorblock_categories=self.sponsorblock_cats_input.text().strip() or "music_offtopic,sponsor,intro,outro",
            download_loudnorm_enabled=self.download_loudnorm_cb.isChecked(),
            auto_create_local_playlist=self.auto_create_playlist_cb.isChecked(),
        )
