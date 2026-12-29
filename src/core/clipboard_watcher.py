from __future__ import annotations

import re
from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from src.ui.widgets.url_input_bar import is_youtube_url

_URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def extract_youtube_url(text: str) -> Optional[str]:
    """Return the first valid YouTube URL contained inside clipboard text, if any."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if is_youtube_url(cleaned):
        return cleaned
    for match in _URL_EXTRACT_RE.finditer(cleaned):
        candidate = match.group(0).rstrip(").,;!?]")
        if is_youtube_url(candidate):
            return candidate
    return None


class ClipboardWatcher(QObject):
    """Event-driven watcher emitting newly copied YouTube links without polling."""

    youtube_url_detected = pyqtSignal(str)

    def __init__(self, enabled: bool = True, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._enabled = bool(enabled)
        self._last_seen_url = ""
        self._suppressed_url = ""
        self._connected = False
        self._connect_clipboard()

    def _connect_clipboard(self) -> None:
        if self._connected:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard_changed)
            self._connected = True
            # Seed last seen so pre-existing clipboard contents do not pop on startup.
            existing = extract_youtube_url(clipboard.text())
            if existing:
                self._last_seen_url = existing

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if self._enabled:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                existing = extract_youtube_url(clipboard.text())
                if existing:
                    self._last_seen_url = existing

    def suppress_url(self, url: str) -> None:
        """Mark a URL copied by the app itself so the banner never reacts to self-copies."""
        extracted = extract_youtube_url(url) or (url or "").strip()
        if extracted:
            self._suppressed_url = extracted
            self._last_seen_url = extracted

    def handle_text(self, text: str) -> Optional[str]:
        """Process clipboard text directly (useful for unit tests)."""
        if not self._enabled:
            return None
        url = extract_youtube_url(text)
        if not url:
            return None
        if url == self._suppressed_url:
            self._suppressed_url = ""
            return None
        if url == self._last_seen_url:
            return None
        self._last_seen_url = url
        self.youtube_url_detected.emit(url)
        return url

    def _on_clipboard_changed(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        self.handle_text(clipboard.text())

    def reset_last_seen(self) -> None:
        self._last_seen_url = ""
        self._suppressed_url = ""

    def stop(self) -> None:
        if not self._connected:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            try:
                clipboard.dataChanged.disconnect(self._on_clipboard_changed)
            except (TypeError, RuntimeError):
                pass
        self._connected = False
