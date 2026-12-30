from __future__ import annotations

import types

from src.core import global_hotkeys as gh
from src.core.global_hotkeys import GlobalHotkeyManager, _WinHotkeyEventFilter


class _FakeUser32:
    def __init__(self, fail_vks: set[int] | None = None) -> None:
        self.fail_vks = fail_vks or set()
        self.registered: list[tuple[int, int, int]] = []
        self.unregistered: list[int] = []

    def RegisterHotKey(self, _hwnd, hk_id: int, mods: int, vk: int) -> int:
        if vk in self.fail_vks:
            return 0
        self.registered.append((hk_id, mods, vk))
        return 1

    def UnregisterHotKey(self, _hwnd, hk_id: int) -> int:
        self.unregistered.append(hk_id)
        return 1


def test_global_hotkeys_noop_on_non_windows(monkeypatch) -> None:
    monkeypatch.setattr(gh.os, "name", "posix")
    mgr = GlobalHotkeyManager()
    assert mgr.register_all() == {}
    assert mgr.statuses == {}
    assert mgr.conflict_labels == []
    assert mgr.set_enabled(True) == {}
    mgr.unregister_all()


def test_global_hotkeys_register_conflict_dispatch_and_unregister(qtbot, monkeypatch) -> None:
    fake_user32 = _FakeUser32(fail_vks={gh._VK_MEDIA_STOP, gh._VK_RIGHT})
    fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(user32=fake_user32))
    monkeypatch.setattr(gh.os, "name", "nt")
    monkeypatch.setattr(gh, "ctypes", fake_ctypes)

    mgr = GlobalHotkeyManager()
    try:
        statuses = mgr.register_all()
        assert len(statuses) == len(gh._HOTKEY_SPECS)
        assert statuses["Media Play/Pause"] is True
        assert statuses["Media Stop"] is False
        assert statuses["Ctrl+Alt+Right"] is False
        assert mgr.conflict_labels == ["Media Stop", "Ctrl+Alt+Right"]

        emitted: list[str] = []
        mgr.action_triggered.connect(emitted.append)
        mgr._dispatch_hotkey_id(101)  # play_pause
        mgr._dispatch_hotkey_id(102)  # next
        mgr._dispatch_hotkey_id(104)  # unregistered (conflict)
        mgr._dispatch_hotkey_id(999)  # unknown id
        assert emitted == ["play_pause", "next"]

        unreg_before = len(fake_user32.unregistered)
        mgr.set_enabled(False)
        assert len(fake_user32.unregistered) - unreg_before == len(gh._HOTKEY_SPECS) - 2
        assert mgr.statuses == {}
        assert mgr.conflict_labels == []
    finally:
        mgr.unregister_all()


def test_win_hotkey_event_filter_dispatches_wm_hotkey_and_ignores_others(qtbot) -> None:
    import ctypes
    from ctypes import wintypes

    mgr = GlobalHotkeyManager()
    mgr._registered_ids[101] = "play_pause"
    flt = _WinHotkeyEventFilter(mgr)

    emitted: list[str] = []
    mgr.action_triggered.connect(emitted.append)

    # Unrelated event type and null Windows message pointer are safely ignored
    assert flt.nativeEventFilter(b"xcb_generic_event_t", 0) == (False, 0)
    assert flt.nativeEventFilter(b"windows_generic_MSG", 0) == (False, 0)

    # Non-WM_HOTKEY Windows message is ignored
    msg_other = wintypes.MSG()
    msg_other.message = 0x0001
    assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg_other)) == (False, 0)
    assert emitted == []

    # Matching WM_HOTKEY message dispatches registered action
    msg_hk = wintypes.MSG()
    msg_hk.message = gh._WM_HOTKEY
    msg_hk.wParam = 101
    assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg_hk)) == (True, 0)
    assert emitted == ["play_pause"]
