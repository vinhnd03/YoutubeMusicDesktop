from __future__ import annotations

import ctypes
import logging
import os
import weakref
from ctypes import wintypes
from typing import Callable, Optional

from PyQt6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, pyqtSignal

logger = logging.getLogger("yt_music.hotkeys")

_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_NOREPEAT = 0x4000

_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_STOP = 0xB2
_VK_MEDIA_PLAY_PAUSE = 0xB3
_VK_SPACE = 0x20
_VK_LEFT = 0x25
_VK_RIGHT = 0x27

# (id, action_name, modifiers, virtual_key, display_label)
_HOTKEY_SPECS: tuple[tuple[int, str, int, int, str], ...] = (
    (101, "play_pause", _MOD_NOREPEAT, _VK_MEDIA_PLAY_PAUSE, "Media Play/Pause"),
    (102, "next", _MOD_NOREPEAT, _VK_MEDIA_NEXT_TRACK, "Media Next"),
    (103, "prev", _MOD_NOREPEAT, _VK_MEDIA_PREV_TRACK, "Media Previous"),
    (104, "stop", _MOD_NOREPEAT, _VK_MEDIA_STOP, "Media Stop"),
    (105, "play_pause", _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_SPACE, "Ctrl+Alt+Space"),
    (106, "prev", _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_LEFT, "Ctrl+Alt+Left"),
    (107, "next", _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_RIGHT, "Ctrl+Alt+Right"),
)


class _WinHotkeyEventFilter(QAbstractNativeEventFilter):
    """Receives WM_HOTKEY messages from the Windows message loop on the main thread."""

    def __init__(self, owner: "GlobalHotkeyManager") -> None:
        super().__init__()
        self._owner_ref = weakref.ref(owner)

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        owner = self._owner_ref()
        if owner is None:
            return False, 0
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                addr = int(message)
                if not addr:
                    return False, 0
                msg = wintypes.MSG.from_address(addr)
                if msg.message == _WM_HOTKEY:
                    owner._dispatch_hotkey_id(int(msg.wParam))
                    return True, 0
            except Exception as exc:
                logger.debug("Hotkey nativeEventFilter error: %s", exc)
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers Windows system-wide media and playback hotkeys with zero extra deps."""

    action_triggered = pyqtSignal(str)  # "play_pause" | "next" | "prev" | "stop"

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._registered_ids: dict[int, str] = {}
        self._statuses: dict[str, bool] = {}
        self._filter: Optional[_WinHotkeyEventFilter] = None
        self._enabled = False

    def __del__(self) -> None:
        try:
            self.unregister_all()
        except Exception:
            pass

    @property
    def statuses(self) -> dict[str, bool]:
        """Return mapping of hotkey display label -> registration success boolean."""
        return dict(self._statuses)

    @property
    def conflict_labels(self) -> list[str]:
        return [label for label, ok in self._statuses.items() if not ok]

    def register_all(self) -> dict[str, bool]:
        self.unregister_all()
        if os.name != "nt":
            self._statuses = {}
            return {}

        user32 = ctypes.windll.user32
        app = QCoreApplication.instance()
        if app is not None and self._filter is None:
            self._filter = _WinHotkeyEventFilter(self)
            app.installNativeEventFilter(self._filter)

        statuses: dict[str, bool] = {}
        for hk_id, action, mods, vk, label in _HOTKEY_SPECS:
            ok = bool(user32.RegisterHotKey(None, hk_id, mods, vk))
            statuses[label] = ok
            if ok:
                self._registered_ids[hk_id] = action
            else:
                logger.warning("Global hotkey registration conflict or failure: %s", label)
        self._statuses = statuses
        self._enabled = bool(self._registered_ids)
        return dict(statuses)

    def unregister_all(self) -> None:
        if os.name == "nt" and self._registered_ids:
            user32 = ctypes.windll.user32
            for hk_id in list(self._registered_ids.keys()):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
        self._registered_ids.clear()
        self._statuses.clear()
        self._enabled = False
        app = QCoreApplication.instance()
        if app is not None and self._filter is not None:
            try:
                app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
            self._filter = None

    def set_enabled(self, enabled: bool) -> dict[str, bool]:
        if enabled:
            return self.register_all()
        self.unregister_all()
        return {}

    def _dispatch_hotkey_id(self, hk_id: int) -> None:
        action = self._registered_ids.get(hk_id)
        if action:
            self.action_triggered.emit(action)
