from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from src.i18n import tr
from src.ui.widgets.controls import ElidedLabel


class ClipboardBanner(QFrame):
    """Non-intrusive top toast inviting the user to preview a newly copied YouTube link."""

    preview_requested = pyqtSignal(str)
    dismissed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("queueBulkBar")
        self._current_url = ""

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.setInterval(12000)
        self._auto_hide_timer.timeout.connect(self.dismiss)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        self._prefix_label = QLabel(tr("clip.detected"), self)
        self._prefix_label.setObjectName("queueBulkCount")

        self._url_label = ElidedLabel("", self)
        self._url_label.setObjectName("mutedLabel")

        self.preview_button = QPushButton(tr("clip.preview_btn"), self)
        self.preview_button.setObjectName("primaryButton")
        self.preview_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_button.clicked.connect(self._emit_preview)

        self.dismiss_button = QPushButton(tr("clip.dismiss_btn"), self)
        self.dismiss_button.setObjectName("queueToolbarBtn")
        self.dismiss_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dismiss_button.clicked.connect(self.dismiss)

        layout.addWidget(self._prefix_label)
        layout.addWidget(self._url_label, stretch=1)
        layout.addWidget(self.preview_button)
        layout.addWidget(self.dismiss_button)
        self.hide()

    @property
    def current_url(self) -> str:
        return self._current_url

    def retranslate_ui(self) -> None:
        self._prefix_label.setText(tr("clip.detected"))
        self.preview_button.setText(tr("clip.preview_btn"))
        self.dismiss_button.setText(tr("clip.dismiss_btn"))

    def show_url(self, url: str) -> None:
        self._current_url = url.strip()
        self._url_label.setText(self._current_url)
        self._url_label.setToolTip(self._current_url)
        self.show()
        self._auto_hide_timer.start()

    def dismiss(self) -> None:
        self._auto_hide_timer.stop()
        self._current_url = ""
        self.hide()
        self.dismissed.emit()

    def _emit_preview(self) -> None:
        url = self._current_url
        self._auto_hide_timer.stop()
        self.hide()
        if url:
            self.preview_requested.emit(url)
