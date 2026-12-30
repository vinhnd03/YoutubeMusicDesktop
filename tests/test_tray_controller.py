from __future__ import annotations

from PyQt6.QtWidgets import QSystemTrayIcon, QWidget

from src.i18n import set_language, tr
from src.ui.widgets.tray_controller import TrayController


def test_tray_controller_unavailable_is_safe_noop(qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    tray = TrayController()
    assert tray.is_available is False
    tray.update_track("Title", "Artist")
    tray.update_playing_state(True)
    tray.update_window_visible(False)
    tray.show_message("Title", "Message")
    tray.retranslate_ui()
    tray.hide()
    tray.cleanup()
    tray.cleanup()


def test_tray_controller_menu_signals_truncation_and_cleanup(qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)

    parent = QWidget()
    qtbot.addWidget(parent)
    tray = TrayController(parent=parent)
    try:
        assert tray.is_available is True
        assert tray._menu is not None
        assert tray._menu.parent() is parent

        # Normal track & artist update
        tray.update_track("Song", "Artist")
        assert tray._title_action.text() == "Song — Artist"
        assert "Song — Artist" in tray._tray.toolTip()

        # Long track title truncated to 60 chars and tooltip capped at 127 chars
        long_title = "A" * 80
        long_artist = "B" * 80
        tray.update_track(long_title, long_artist)
        assert len(tray._title_action.text()) == 60
        assert tray._title_action.text().endswith("...")
        assert len(tray._tray.toolTip()) <= 127

        # Empty track resets label & tooltip
        tray.update_track("", "")
        assert tray._title_action.text() == tr("tray.no_track")
        assert tray._tray.toolTip() == tr("tray.tooltip")

        # Window visibility toggles action text
        tray.update_window_visible(True)
        assert tray._show_action.text() == tr("tray.hide_window")
        tray.update_window_visible(False)
        assert tray._show_action.text() == tr("tray.show_window")

        # Signals wired properly
        events: list[tuple[str, object]] = []
        tray.play_pause_requested.connect(lambda: events.append(("play_pause", None)))
        tray.prev_requested.connect(lambda: events.append(("prev", None)))
        tray.next_requested.connect(lambda: events.append(("next", None)))
        tray.toggle_window_requested.connect(lambda: events.append(("toggle", None)))
        tray.mini_player_requested.connect(lambda: events.append(("mini", None)))
        tray.sleep_minutes_requested.connect(lambda m: events.append(("sleep", m)))
        tray.sleep_custom_requested.connect(lambda: events.append(("sleep_custom", None)))
        tray.quit_requested.connect(lambda: events.append(("quit", None)))

        tray._play_pause_action.trigger()
        tray._prev_action.trigger()
        tray._next_action.trigger()
        tray._show_action.trigger()
        tray._mini_action.trigger()
        for act, _key, _mins in tray._sleep_actions:
            act.trigger()
        tray._quit_action.trigger()
        tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
        tray._on_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        tray._on_activated(QSystemTrayIcon.ActivationReason.Context)

        assert events == [
            ("play_pause", None),
            ("prev", None),
            ("next", None),
            ("toggle", None),
            ("mini", None),
            ("sleep", 0),
            ("sleep", 15),
            ("sleep", 30),
            ("sleep", 60),
            ("sleep_custom", None),
            ("quit", None),
            ("toggle", None),
            ("toggle", None),
        ]

        # Retranslate updates core menu strings
        try:
            set_language("vi")
            tray.retranslate_ui()
            assert tray._quit_action.text() == tr("tray.quit")
            assert tray._mini_action.text() == tr("tray.mini_player")
            assert tray._sleep_menu.title() == tr("tray.sleep_menu")
        finally:
            set_language("en")

        # Cleanup releases tray and menu cleanly and is idempotent
        tray.cleanup()
        assert tray._tray is None
        assert tray._menu is None
        assert tray.is_available is False
        tray.cleanup()
    finally:
        tray.cleanup()
