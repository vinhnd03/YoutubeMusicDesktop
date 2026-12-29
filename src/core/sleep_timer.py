from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

MIN_SLEEP_MINUTES = 1
MAX_SLEEP_MINUTES = 720


def format_sleep_remaining(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class SleepTimerController(QObject):
    """Shared countdown timer that keeps running across hidden tabs and tray mode."""

    remaining_changed = pyqtSignal(int)  # remaining seconds (0 when stopped)
    expired = pyqtSignal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._remaining_sec = 0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)

    @property
    def remaining_sec(self) -> int:
        return self._remaining_sec

    @property
    def is_active(self) -> bool:
        return self._remaining_sec > 0 and self._timer.isActive()

    def start_seconds(self, seconds: int) -> int:
        secs = max(0, min(MAX_SLEEP_MINUTES * 60, int(seconds)))
        if secs <= 0:
            self.cancel()
            return 0
        self._remaining_sec = secs
        self._timer.start()
        self.remaining_changed.emit(self._remaining_sec)
        return self._remaining_sec

    def start_minutes(self, minutes: int) -> int:
        clamped_min = max(MIN_SLEEP_MINUTES, min(MAX_SLEEP_MINUTES, int(minutes)))
        return self.start_seconds(clamped_min * 60)

    def cancel(self) -> None:
        was_active = self._remaining_sec > 0 or self._timer.isActive()
        self._timer.stop()
        self._remaining_sec = 0
        if was_active:
            self.remaining_changed.emit(0)

    def _on_tick(self) -> None:
        if self._remaining_sec <= 1:
            self._timer.stop()
            self._remaining_sec = 0
            self.remaining_changed.emit(0)
            self.expired.emit()
            return
        self._remaining_sec -= 1
        self.remaining_changed.emit(self._remaining_sec)
