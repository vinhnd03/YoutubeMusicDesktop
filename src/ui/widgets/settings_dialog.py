from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtMultimedia import QMediaDevices
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.models import VALID_BITRATES, AppConfig
from src.core.player import list_audio_output_devices
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import NoWheelComboBox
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
    """Modal dialog with General and combined Music & Video settings tabs."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("settings.title"))
        self.setMinimumWidth(600)
        self.setMinimumHeight(480)
        self._base_config = config
        self._media_devices = QMediaDevices(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_general_tab(config), tr("settings.tab_general"))
        self.tabs.addTab(self._build_media_tab(config), tr("settings.tab_media"))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if save_btn is not None:
            save_btn.setText(tr("settings.save"))
            save_btn.setObjectName("primaryButton")
            save_btn.setMinimumWidth(124)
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
        self._sync_video_format_constraints()
        self._media_devices.audioOutputsChanged.connect(lambda: self._refresh_audio_outputs())

    def _make_browse_button(self, parent: QWidget, slot) -> QPushButton:
        btn = QPushButton(tr("common.browse"), parent)
        btn.setMinimumWidth(82)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(slot)
        return btn

    def _build_general_tab(self, config: AppConfig) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(18, 18, 18, 18)
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(16)

        # Language
        self.language_combo = NoWheelComboBox(page)
        self.language_combo.addItem(tr("settings.lang_vi"), "vi")
        self.language_combo.addItem(tr("settings.lang_en"), "en")
        lang_idx = self.language_combo.findData(config.language)
        if lang_idx >= 0:
            self.language_combo.setCurrentIndex(lang_idx)
        form.addRow(tr("settings.language"), self.language_combo)

        # Theme
        self.theme_combo = NoWheelComboBox(page)
        self.theme_combo.addItem(tr("settings.theme_dark"), "dark")
        self.theme_combo.addItem(tr("settings.theme_light"), "light")
        theme_idx = self.theme_combo.findData(config.theme)
        if theme_idx >= 0:
            self.theme_combo.setCurrentIndex(theme_idx)
        form.addRow(tr("settings.theme"), self.theme_combo)

        # Default download mode
        self.default_mode_combo = NoWheelComboBox(page)
        self.default_mode_combo.addItem(tr("common.audio_mp3"), "audio")
        self.default_mode_combo.addItem(tr("common.video"), "video")
        m_idx = self.default_mode_combo.findData(config.download_mode)
        if m_idx >= 0:
            self.default_mode_combo.setCurrentIndex(m_idx)
        form.addRow(tr("settings.default_mode"), self.default_mode_combo)

        # Playback options
        self.autoplay_cb = QCheckBox(tr("settings.autoplay_next"), page)
        self.autoplay_cb.setChecked(config.autoplay_next)
        form.addRow("", self.autoplay_cb)

        self.auto_play_after_download_cb = QCheckBox(tr("settings.auto_play_after_download"), page)
        self.auto_play_after_download_cb.setChecked(config.auto_play_after_download)
        form.addRow("", self.auto_play_after_download_cb)

        # Audio output device
        audio_output_row = QHBoxLayout()
        self.audio_output_combo = NoWheelComboBox(page)
        self.audio_output_combo.setToolTip(tr("settings.audio_output_tip"))
        self.audio_output_refresh_btn = QPushButton(page)
        self.audio_output_refresh_btn.setFixedWidth(34)
        self.audio_output_refresh_btn.setIcon(get_icon("refresh", theme_icon_color(config.theme), 16))
        self.audio_output_refresh_btn.setToolTip(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setAccessibleName(tr("settings.audio_output_refresh_tip"))
        self.audio_output_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_output_refresh_btn.clicked.connect(lambda: self._refresh_audio_outputs())
        audio_output_row.addWidget(self.audio_output_combo, stretch=1)
        audio_output_row.addWidget(self.audio_output_refresh_btn)
        form.addRow(tr("settings.audio_output"), audio_output_row)
        self._refresh_audio_outputs(preserve_device_id=config.audio_output_device_id)

        self.concurrency_spin = QSpinBox(page)
        self.concurrency_spin.setRange(1, 3)
        self.concurrency_spin.setValue(max(1, min(3, config.max_concurrent_downloads)))
        self.concurrency_spin.setToolTip(tr("settings.concurrency_tip"))
        form.addRow(tr("settings.concurrency"), self.concurrency_spin)

        # Optional cookies browser
        self.cookies_combo = NoWheelComboBox(page)
        self.cookies_combo.addItem(tr("settings.cookies_none"), "")
        for browser in ("chrome", "edge", "firefox", "brave"):
            self.cookies_combo.addItem(browser.title(), browser)
        c_idx = self.cookies_combo.findData(config.cookies_from_browser or "")
        if c_idx >= 0:
            self.cookies_combo.setCurrentIndex(c_idx)
        form.addRow(tr("settings.cookies_browser"), self.cookies_combo)

        # Optional Netscape cookies.txt file
        cookies_file_row = QHBoxLayout()
        self.cookies_file_input = QLineEdit(config.cookies_file, page)
        self.cookies_file_input.setClearButtonEnabled(True)
        self.cookies_file_input.setPlaceholderText(tr("settings.cookies_file_placeholder"))
        browse_cookies_btn = self._make_browse_button(page, self._browse_cookies_file)
        cookies_file_row.addWidget(self.cookies_file_input, stretch=1)
        cookies_file_row.addWidget(browse_cookies_btn)
        form.addRow(tr("settings.cookies_file"), cookies_file_row)

        # FFmpeg custom path + status
        ffmpeg_row = QHBoxLayout()
        self.ffmpeg_input = QLineEdit(config.ffmpeg_custom_path, page)
        self.ffmpeg_input.setPlaceholderText(tr("settings.ffmpeg_placeholder"))
        self.ffmpeg_input.textChanged.connect(self._refresh_ffmpeg_status)
        browse_ff_btn = self._make_browse_button(page, self._browse_ffmpeg)
        ffmpeg_row.addWidget(self.ffmpeg_input, stretch=1)
        ffmpeg_row.addWidget(browse_ff_btn)
        form.addRow(tr("settings.ffmpeg_path"), ffmpeg_row)

        self.ffmpeg_status_label = QLabel(page)
        self.ffmpeg_status_label.setWordWrap(True)
        form.addRow(tr("settings.ffmpeg_status"), self.ffmpeg_status_label)
        return page

    def _build_media_tab(self, config: AppConfig) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("previewScroll")

        host = QWidget(scroll)
        host.setObjectName("previewContentHost")
        layout = QVBoxLayout(host)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        # --- Audio (MP3) Group ---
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

        # --- Video Group ---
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

        scroll.setWidget(host)
        return scroll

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

    def to_config(self) -> AppConfig:
        browser = str(self.cookies_combo.currentData() or "").strip() or None
        return AppConfig(
            schema_version=2,
            download_mode=str(self.default_mode_combo.currentData() or "audio"),
            download_dir=self.download_dir_input.text().strip() or "downloads",
            audio_format=self._base_config.audio_format,
            bitrate_kbps=int(self.bitrate_combo.currentData()),
            embed_thumbnail=self.embed_thumb_cb.isChecked(),
            crop_thumbnail_square=self.crop_square_cb.isChecked(),
            write_metadata=self.write_metadata_cb.isChecked(),
            video_download_dir=self.video_dir_input.text().strip(),
            video_format=str(self.video_format_combo.currentData() or "mp4"),
            video_quality=str(self.video_quality_combo.currentData() or "1080"),
            embed_subtitles=self.embed_subs_cb.isChecked(),
            subtitle_langs=self.subtitle_langs_input.text().strip() or "vi,en",
            embed_video_thumbnail=self.embed_video_thumb_cb.isChecked(),
            embed_video_metadata=self.embed_video_meta_cb.isChecked(),
            filename_template=self._base_config.filename_template,
            theme=str(self.theme_combo.currentData()),
            language=str(self.language_combo.currentData() or "vi"),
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
        )
