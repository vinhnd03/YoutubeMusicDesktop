from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

import main as app_main
from src.core.models import TrackInfo
from src.i18n import set_language, tr
from src.ui.widgets.video_stage import VideoStage
from src.utils import paths


def _send_key(widget, key: Qt.Key, mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier) -> bool:
    event = QKeyEvent(QEvent.Type.KeyPress, int(key), mods)
    return QApplication.sendEvent(widget, event)


def test_mediadock_branding_strings() -> None:
    assert app_main.APP_TITLE == "MediaDock"
    assert app_main.APP_USER_MODEL_ID == "MediaDock.App"
    assert paths.APP_NAME == "MediaDock"

    for lang in ("en", "vi"):
        set_language(lang)
        assert tr("app.title") == "MediaDock"
        assert tr("tray.tooltip") == "MediaDock"
        assert "MediaDock" in tr("tray.hidden_msg")
        assert "F" in tr("video.fullscreen_tip")
    set_language("en")


def test_video_stage_keyboard_shortcuts_and_fullscreen_controls(qtbot, tmp_path: Path, monkeypatch) -> None:
    stage = VideoStage(theme="dark")
    qtbot.addWidget(stage)
    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"mp4")
    stage.set_current_file(clip)

    # Track fullscreen state via monkeypatch so headless Qt tests stay deterministic.
    fs_state = {"value": False}
    monkeypatch.setattr(stage.video_widget, "isFullScreen", lambda: fs_state["value"])
    monkeypatch.setattr(stage.video_widget, "setFullScreen", lambda flag: fs_state.__setitem__("value", bool(flag)))

    events: list[tuple[str, object]] = []
    stage.toggle_play_requested.connect(lambda: events.append(("play_pause", None)))
    stage.seek_relative_requested.connect(lambda d: events.append(("seek_rel", d)))
    stage.seek_fraction_requested.connect(lambda f: events.append(("seek_frac", f)))
    stage.toggle_mute_requested.connect(lambda: events.append(("mute", None)))
    stage.volume_delta_requested.connect(lambda v: events.append(("vol", v)))
    stage.relative_track_requested.connect(lambda r: events.append(("track", r)))

    # Press F -> enters fullscreen
    _send_key(stage.video_widget, Qt.Key.Key_F)
    assert fs_state["value"] is True

    # While fullscreen: play/pause, seek, mute, volume, jump %, next/prev, and Alt passthrough
    _send_key(stage.video_widget, Qt.Key.Key_Space)
    _send_key(stage.video_widget, Qt.Key.Key_K)
    _send_key(stage.video_widget, Qt.Key.Key_Left)
    _send_key(stage.video_widget, Qt.Key.Key_Right)
    _send_key(stage.video_widget, Qt.Key.Key_J)
    _send_key(stage.video_widget, Qt.Key.Key_L)
    _send_key(stage.video_widget, Qt.Key.Key_M)
    _send_key(stage.video_widget, Qt.Key.Key_Up)
    _send_key(stage.video_widget, Qt.Key.Key_Down)
    _send_key(stage.video_widget, Qt.Key.Key_5)
    _send_key(stage.video_widget, Qt.Key.Key_0)
    _send_key(stage.video_widget, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    _send_key(stage.video_widget, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    _send_key(stage.video_widget, Qt.Key.Key_N, Qt.KeyboardModifier.ShiftModifier)
    _send_key(stage.video_widget, Qt.Key.Key_P, Qt.KeyboardModifier.ShiftModifier)

    # Alt+F4 / Alt+Left must NOT trigger video actions
    _send_key(stage.video_widget, Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier)
    assert fs_state["value"] is True

    assert events == [
        ("play_pause", None),
        ("play_pause", None),
        ("seek_rel", -5000),
        ("seek_rel", 5000),
        ("seek_rel", -10000),
        ("seek_rel", 10000),
        ("mute", None),
        ("vol", 5),
        ("vol", -5),
        ("seek_frac", 0.5),
        ("seek_frac", 0.0),
        ("track", 1),
        ("track", -1),
        ("track", 1),
        ("track", -1),
    ]

    # Escape exits fullscreen
    _send_key(stage.video_widget, Qt.Key.Key_Escape)
    assert fs_state["value"] is False


def test_main_window_wires_mediadock_title_and_video_stage_shortcuts(qtbot, tmp_path: Path, monkeypatch) -> None:
    from src.core.config_manager import ConfigManager
    from src.core.models import AppConfig
    from src.core.player import AudioPlayer
    from src.database.download_repo import DownloadRepository
    from src.database.migrations import run_migrations
    from src.ui.main_window import MainWindow

    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(AudioPlayer, "toggle_play_pause", lambda _self: calls.append(("toggle", None)))
    monkeypatch.setattr(AudioPlayer, "seek_relative", lambda _self, d: calls.append(("seek_rel", d)))
    monkeypatch.setattr(AudioPlayer, "seek", lambda _self, p: calls.append(("seek", p)))
    monkeypatch.setattr(AudioPlayer, "duration_ms", lambda _self: 100_000)
    monkeypatch.setattr(AudioPlayer, "volume", lambda _self: 50)
    monkeypatch.setattr(MainWindow, "_play_relative_track", lambda _self, r: calls.append(("track", r)))

    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"))
    cfg_mgr.save(cfg)
    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
    )
    qtbot.addWidget(win)
    try:
        assert win.windowTitle() == "MediaDock"
        assert win._hero_title.text() == "MediaDock"

        monkeypatch.setattr(win, "_on_volume_changed", lambda v: calls.append(("vol", v)))

        vs = win._now_playing_panel.video_stage
        vs.toggle_play_requested.emit()
        vs.seek_relative_requested.emit(10000)
        vs.seek_fraction_requested.emit(0.4)
        vs.volume_delta_requested.emit(5)
        vs.relative_track_requested.emit(1)

        assert calls == [
            ("toggle", None),
            ("seek_rel", 10000),
            ("seek", 40_000),
            ("vol", 55),
            ("track", 1),
        ]

        # Test video active check & text-input guard for MainWindow shortcuts
        win._now_playing_panel.update_track(
            TrackInfo("v1", "https://www.bilibili.tv/en/video/123", "Clip", "Artist", media_type="video"),
            None,
        )
        assert win._is_video_active() is True
        win._shortcut_seek_fraction(0.5)
        assert calls[-1] == ("seek", 50_000)
    finally:
        win._hotkeys.unregister_all()
