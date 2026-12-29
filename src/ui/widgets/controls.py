from __future__ import annotations

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QResizeEvent, QWheelEvent
from PyQt6.QtWidgets import QComboBox, QLabel, QSizePolicy


class NoWheelComboBox(QComboBox):
    """QComboBox that ignores mouse-wheel scrolling so options never change accidentally."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class ElidedLabel(QLabel):
    """Single-line QLabel that cleanly elides text with '...' instead of mid-character clipping."""

    def __init__(
        self,
        text: str = "",
        parent=None,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
    ) -> None:
        super().__init__(parent)
        self._full_text = str(text or "")
        self._elide_mode = elide_mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._update_elided()

    @property
    def full_text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        margins = self.contentsMargins()
        h = metrics.height() + margins.top() + margins.bottom() + 4
        w = max(40, metrics.horizontalAdvance(self._full_text) + margins.left() + margins.right())
        return QSize(w, h)

    def minimumSizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        margins = self.contentsMargins()
        h = metrics.height() + margins.top() + margins.bottom() + 4
        return QSize(24, h)

    def setText(self, text: str) -> None:  # type: ignore[override]
        self._full_text = str(text or "")
        self._update_elided()
        self.updateGeometry()

    def set_elide_mode(self, mode: Qt.TextElideMode) -> None:
        self._elide_mode = mode
        self._update_elided()

    def _update_elided(self) -> None:
        width = max(12, self.contentsRect().width())
        elided = self.fontMetrics().elidedText(self._full_text, self._elide_mode, width)
        super().setText(elided)
        if elided != self._full_text:
            self.setToolTip(self._full_text)
        else:
            self.setToolTip("")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Polish):
            self.updateGeometry()
            self._update_elided()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_elided()
