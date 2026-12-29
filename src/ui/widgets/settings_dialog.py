from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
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

from src.core.models import VALID_BITRATES, AppConfig
from src.core.player import list_audio_output_devices
from src.core.ytdlp_updater import YtdlpUpdateResult, YtdlpUpdateWorker, resolve_active_ytdlp_engine
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import NoWheelComboBox
from src.ui.widgets.cookie_guide_dialog import CookieGuideDialog
from src.utils.paths import get_ffmpeg_path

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


class SettingsDialog(QDialog):
    """Modal dialog with scrollable General, Music & Video, and Playback & Audio tabs."""

    open_eq_requested = pyqtSignal()

    def __init__(
        self,
        config: AppConfig,
        parent=None,
        app_data_dir: Optional[Path] = None,
        hotkey_statuses: Optional[dict[str, bool]] = None,
        downloads_active: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("settings.title"))
        self.setMinimumWidth(650)
        self.setMinimumHeight(520)
        self._base_config = config
        self._app_data_dir = Path(app_data_dir) if app_data_dir is not None else None
        self._hotkey_statuses = dict(hotkey_statuses or {})
        self._downloads_active = bool(downloads_active)
        self._ytdlp_worker: Optional[YtdlpUpdateWorker] = None
        self._media_devices = QMediaDevices(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_general_tab(config), tr("settings.tab_general"))
        self.tabs.addTab(self._build_media_tab(config), tr("settings.tab_media"))
        self.tabs.addTab(self._build_playback_tab(config), tr("settings.tab_playback"))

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
        self._refresh_ytdlp_status()
        self._refresh_hotkey_status()
        self._sync_video_format_constraints()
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

        self.concurrency_spin = QSpinBox(host)
        self.concurrency_spin.setRange(1, 3)
        self.concurrency_spin.setValue(max(1, min(3, config.max_concurrent_downloads)))
        self.concurrency_spin.setToolTip(tr("settings.concurrency_tip"))
        form.addRow(tr("settings.concurrency"), self.concurrency_spin)

        # Cookies
        self.cookies_combo = NoWheelComboBox(host)
        self.cookies_combo.addItem(tr("settings.cookies_none"), "")
        for browser in ("chrome", "edge", "firefox", "brave"):
            self.cookies_combo.addItem(browser.title(), browser)
        c_idx = self.cookies_combo.findData(config.cookies_from_browser or "")
        if c_idx >= 0:
            self.cookies_combo.setCurrentIndex(c_idx)
        form.addRow(tr("settings.cookies_browser"), self.cookies_combo)

        cookies_file_row = QHBoxLayout()
        self.cookies_file_input = QLineEdit(config.cookies_file, host)
        self.cookies_file_input.setClearButtonEnabled(True)
        self.cookies_file_input.setPlaceholderText(tr("settings.cookies_file_placeholder"))
        browse_cookies_btn = self._make_browse_button(host, self._browse_cookies_file)
        self.cookies_help_btn = QPushButton(host)
        self.cookies_help_btn.setObjectName("iconButton")
        self.cookies_help_btn.setFixedSize(34, 34)
        self.cookies_help_btn.setIcon(get_icon("help", theme_icon_color(config.theme), 17))
        self.cookies_help_btn.setToolTip(tr("settings.cookies_help_tip"))
        self.cookies_help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cookies_help_btn.clicked.connect(self._open_cookie_guide)
        cookies_file_row.addWidget(self.cookies_file_input, stretch=1)
        cookies_file_row.addWidget(browse_cookies_btn)
        cookies_file_row.addWidget(self.cookies_help_btn)
        form.addRow(tr("settings.cookies_file"), cookies_file_row)

        # FFmpeg
        ffmpeg_row = QHBoxLayout()
        self.ffmpeg_input = QLineEdit(config.ffmpeg_custom_path, host)
        self.ffmpeg_input.setPlaceholderText(tr("settings.ffmpeg_placeholder"))
        self.ffmpeg_input.textChanged.connect(self._refresh_ffmpeg_status)
        browse_ff_btn = self._make_browse_button(host, self._browse_ffmpeg)
        ffmpeg_row.addWidget(self.ffmpeg_input, stretch=1)
        ffmpeg_row.addWidget(browse_ff_btn)
        form.addRow(tr("settings.ffmpeg_path"), ffmpeg_row)

        self.ffmpeg_status_label = QLabel(host)
        self.ffmpeg_status_label.setWordWrap(True)
        form.addRow(tr("settings.ffmpeg_status"), self.ffmpeg_status_label)
        outer.addLayout(form)

        # Desktop & Automation Group
        desktop_group = QGroupBox(tr("settings.group_desktop"), host)
        desktop_layout = QVBoxLayout(desktop_group)
        desktop_layout.setContentsMargins(14, 14, 14, 14)
        desktop_layout.setSpacing(8)

        self.minimize_tray_cb = QCheckBox(tr("settings.minimize_to_tray"), desktop_group)
        self.minimize_tray_cb.setChecked(config.minimize_to_tray_on_close)
        desktop_layout.addWidget(self.minimize_tray_cb)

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
        outer.addWidget(ytdlp_group)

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
        layout.addWidget(video_group)
        layout.addStretch(1)
        return self._wrap_scroll(host)

    def _build_playback_tab(self, config: AppConfig) -> QWidget:
        host = QWidget(self)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(14)

        form = QFormLayout()
        form.setVerticalSpacing(11)
        form.setHorizontalSpacing(16)

        audio_output_row = QHBoxLayout()
        self.audio_output_combo = NoWheelComboBox(host)
        self.audio_output_combo.setToolTip(tr("settings.audio_output_tip"))
        self.audio_output_refresh_btn = QPushButton(host)
        self.audio_output_refresh_btn.setFixedWidth(36)
        self.audio_output_refresh_btn.setIcon(get_icon("refresh", theme_icon_color(config.theme), 16))
        self.audio_output_refresh_btn.setToolTip(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setAccessibleName(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_output_refresh_btn.clicked.connect(lambda: self._refresh_audio_outputs())
        audio_output_row.addWidget(self.audio_output_combo, stretch=1)
        audio_output_row.addWidget(self.audio_output_refresh_btn)
        form.addRow(tr("settings.audio_output"), audio_output_row)
        self._refresh_audio_outputs(preserve_device_id=config.audio_output_device_id)

        self.autoplay_cb = QCheckBox(tr("settings.autoplay_next"), host)
        self.autoplay_cb.setChecked(config.autoplay_next)
        form.addRow("", self.autoplay_cb)

        self.auto_play_after_download_cb = QCheckBox(tr("settings.auto_play_after_download"), host)
        self.auto_play_after_download_cb.setChecked(config.auto_play_after_download)
        form.addRow("", self.auto_play_after_download_cb)

        self.resume_last_track_cb = QCheckBox(tr("settings.resume_last_track"), host)
        self.resume_last_track_cb.setChecked(config.resume_last_track)
        form.addRow("", self.resume_last_track_cb)

        self.play_videos_in_app_cb = QCheckBox(tr("settings.play_videos_in_app"), host)
        self.play_videos_in_app_cb.setChecked(config.play_videos_in_app)
        form.addRow("", self.play_videos_in_app_cb)

        self.lyrics_auto_fetch_cb = QCheckBox(tr("settings.lyrics_auto_fetch"), host)
        self.lyrics_auto_fetch_cb.setChecked(config.lyrics_auto_fetch)
        form.addRow("", self.lyrics_auto_fetch_cb)
        outer.addLayout(form)

        dsp_group = QGroupBox(tr("settings.group_audio_dsp"), host)
        dsp_form = QFormLayout(dsp_group)
        dsp_form.setContentsMargins(14, 14, 14, 14)
        dsp_form.setVerticalSpacing(10)
        dsp_form.setHorizontalSpacing(16)

        self.loudness_norm_cb = QCheckBox(tr("settings.loudness_norm"), dsp_group)
        self.loudness_norm_cb.setChecked(config.loudness_norm_enabled)
        dsp_form.addRow("", self.loudness_norm_cb)

        self.loudness_target_spin = QDoubleSpinBox(dsp_group)
        self.loudness_target_spin.setRange(-24.0, -8.0)
        self.loudness_target_spin.setSingleStep(0.5)
        self.loudness_target_spin.setSuffix(" LUFS")
        self.loudness_target_spin.setValue(max(-24.0, min(-8.0, float(config.loudness_target_lufs))))
        dsp_form.addRow(tr("settings.loudness_target"), self.loudness_target_spin)

        open_eq_btn = QPushButton(tr("settings.open_eq_btn"), dsp_group)
        open_eq_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_eq_btn.clicked.connect(self.open_eq_requested.emit)
        dsp_form.addRow("", open_eq_btn)

        outer.addWidget(dsp_group)
        outer.addStretch(1)
        return self._wrap_scroll(host)

    def focus_cookies_section(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.cookies_file_input.setFocus()
        self.cookies_file_input.selectAll()

    def _open_cookie_guide(self) -> None:
        dlg = CookieGuideDialog(theme=self._base_config.theme, parent=self)
        if dlg.exec() and dlg.open_settings_requested:
            self.focus_cookies_section()

    def _sync_video_format_constraints(self) -> None:
        fmt = str(self.video_format_combo.currentData() or "mp4")
        supports_embed = fmt in ("mp4", "mkv")
        self.embed_video_thumb_cb.setEnabled(supports_embed)
        self.embed_subs_cb.setEnabled(supports_embed)
        self.subtitle_langs_input.setEnabled(supports_embed and self.embed_subs_cb.isChecked())
        self.webm_note_label.setVisible(not supports_embed)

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

    def closeEvent(self, event) -> None:
        if self._ytdlp_worker is not None and self._ytdlp_worker.isRunning():
            self._ytdlp_worker.wait(2000)
        super().closeEvent(event)

    def to_config(self) -> AppConfig:
        browser = str(self.cookies_combo.currentData() or "").strip() or None
        return AppConfig(
            schema_version=3,
            download_mode=str(self.default_mode_combo.currentData() or "audio"),
            download_dir=self.download_dir_input.text().strip() or "downloads",
            audio_format=self._base_config.audio_format,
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
            filename_template=self._base_config.filename_template,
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
        )
