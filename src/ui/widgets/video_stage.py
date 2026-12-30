from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color


class VideoStage(QWidget):
    """Embedded QVideoWidget stage with fullscreen and full playback keyboard shortcuts."""

    open_external_requested = pyqtSignal(str)
    toggle_play_requested = pyqtSignal()
    seek_relative_requested = pyqtSignal(int)  # delta_ms
    seek_fraction_requested = pyqtSignal(float)  # 0.0 .. 0.9
    toggle_mute_requested = pyqtSignal()
    volume_delta_requested = pyqtSignal(int)  # delta_percent
    relative_track_requested = pyqtSignal(int)  # -1 / +1

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._current_path: Optional[Path] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        self._frame = QFrame(self)
        self._frame.setObjectName("videoStageFrame")
        self._frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        frame_layout = QVBoxLayout(self._frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)

        self.video_widget = QVideoWidget(self._frame)
        self.video_widget.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.video_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.video_widget.installEventFilter(self)
        frame_layout.addWidget(self.video_widget)

        self.error_banner = QLabel("", self)
        self.error_banner.setWordWrap(True)
        self.error_banner.setObjectName("queueRowMeta")
        self.error_banner.setProperty("error", "true")
        self.error_banner.hide()

        controls = QHBoxLayout()
        controls.setContentsMargins(2, 0, 2, 0)
        controls.setSpacing(8)

        self.status_label = QLabel(tr("np.stage_idle"), self)
        self.status_label.setObjectName("mutedLabel")
        controls.addWidget(self.status_label)
        controls.addStretch()

        self.fullscreen_button = QPushButton(tr("video.fullscreen_btn"), self)
        self.fullscreen_button.setObjectName("queueToolbarBtn")
        self.fullscreen_button.setIconSize(QSize(15, 15))
        self.fullscreen_button.setToolTip(tr("video.fullscreen_tip"))
        self.fullscreen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)

        self.external_button = QPushButton(tr("video.open_external"), self)
        self.external_button.setObjectName("queueToolbarBtn")
        self.external_button.setIconSize(QSize(15, 15))
        self.external_button.setToolTip(tr("video.open_external_tip"))
        self.external_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.external_button.clicked.connect(self._emit_external)

        controls.addWidget(self.fullscreen_button)
        controls.addWidget(self.external_button)

        root.addWidget(self._frame, stretch=1)
        root.addWidget(self.error_banner)
        root.addLayout(controls)
        self.apply_icon_theme(theme)

    def set_status_text(self, text: str) -> None:
        self.status_label.setText(text)

    def set_current_file(self, file_path: Optional[Path]) -> None:
        self._current_path = file_path
        self.external_button.setEnabled(file_path is not None and file_path.is_file())
        self.error_banner.hide()

    def show_codec_error(self, message: str) -> None:
        self.error_banner.setText(tr("video.codec_error", error=message))
        self.error_banner.show()

    def is_fullscreen(self) -> bool:
        return bool(self.video_widget.isFullScreen())

    def toggle_fullscreen(self) -> None:
        entering = not self.video_widget.isFullScreen()
        self.video_widget.setFullScreen(entering)
        if entering:
            self.video_widget.activateWindow()
            self.video_widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def exit_fullscreen(self) -> None:
        if self.video_widget.isFullScreen():
            self.video_widget.setFullScreen(False)

    def retranslate_ui(self) -> None:
        self.fullscreen_button.setText(tr("video.fullscreen_btn"))
        self.fullscreen_button.setToolTip(tr("video.fullscreen_tip"))
        self.external_button.setText(tr("video.open_external"))
        self.external_button.setToolTip(tr("video.open_external_tip"))

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        self.fullscreen_button.setIcon(get_icon("fullscreen", fg, 15))
        self.external_button.setIcon(get_icon("external_link", fg, 15))

    def _emit_external(self) -> None:
        if self._current_path is not None:
            self.exit_fullscreen()
            self.open_external_requested.emit(str(self._current_path))

    def _handle_video_key_event(self, event) -> bool:
        key = event.key()
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.AltModifier:
            return False
        has_ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        has_shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_Escape:
            if self.video_widget.isFullScreen():
                self.exit_fullscreen()
                return True
            return False
        if key == Qt.Key.Key_F and not has_ctrl:
            self.toggle_fullscreen()
            return True
        if key in (Qt.Key.Key_Space, Qt.Key.Key_K) and not has_ctrl:
            self.toggle_play_requested.emit()
            return True
        if key == Qt.Key.Key_Left:
            if has_ctrl:
                self.relative_track_requested.emit(-1)
            else:
                self.seek_relative_requested.emit(-5000)
            return True
        if key == Qt.Key.Key_Right:
            if has_ctrl:
                self.relative_track_requested.emit(1)
            else:
                self.seek_relative_requested.emit(5000)
            return True
        if key == Qt.Key.Key_J and not has_ctrl:
            self.seek_relative_requested.emit(-10000)
            return True
        if key == Qt.Key.Key_L and not has_ctrl:
            self.seek_relative_requested.emit(10000)
            return True
        if key == Qt.Key.Key_M and not has_ctrl:
            self.toggle_mute_requested.emit()
            return True
        if key == Qt.Key.Key_Up and not has_ctrl:
            self.volume_delta_requested.emit(5)
            return True
        if key == Qt.Key.Key_Down and not has_ctrl:
            self.volume_delta_requested.emit(-5)
            return True
        if key == Qt.Key.Key_N and has_shift and not has_ctrl:
            self.relative_track_requested.emit(1)
            return True
        if key == Qt.Key.Key_P and has_shift and not has_ctrl:
            self.relative_track_requested.emit(-1)
            return True
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9 and not has_ctrl and not has_shift:
            self.seek_fraction_requested.emit((key - Qt.Key.Key_0) / 10.0)
            return True
        if key in (Qt.Key.Key_MediaPlay, Qt.Key.Key_MediaTogglePlayPause):
            self.toggle_play_requested.emit()
            return True
        if key == Qt.Key.Key_MediaPrevious:
            self.relative_track_requested.emit(-1)
            return True
        if key == Qt.Key.Key_MediaNext:
            self.relative_track_requested.emit(1)
            return True
        return False

    def eventFilter(self, obj, event):  # type: ignore[override]
        if obj is self.video_widget:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
            if event.type() == QEvent.Type.KeyPress:
                if self._handle_video_key_event(event):
                    return True
        return super().eventFilter(obj, event)
