from __future__ import annotations

from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QComboBox


class NoWheelComboBox(QComboBox):
    """QComboBox that ignores mouse-wheel scrolling so options never change accidentally."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()
