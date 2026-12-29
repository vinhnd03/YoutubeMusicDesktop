from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QMessageBox

from src.core.config_manager import ConfigManager
from src.core.local_library import LocalMediaItem, scan_local_folder
from src.core.models import AppConfig, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.ui.main_window import MainWindow
from src.ui.widgets.local_music_panel import LocalMusicPanel
from src.ui.widgets.player_bar import PlayerBar
from src.ui.widgets.settings_dialog import SettingsDialog
from src.utils import file_ops


def test_scan_local_folder_depth_one_and_supported_extensions(tmp_path: Path) -> None:
    mp3 = tmp_path / "Bài hát tiếng Việt.mp3"
    mp4 = tmp_path / "Clip demo.MP4"
    webp = tmp_path / "Ảnh bìa.webp"
    ignored_wav = tmp_path / "other.wav"
    ignored_txt = tmp_path / "notes.txt"
    nested_dir = tmp_path / "subfolder"
    nested_dir.mkdir()
    nested_mp3 = nested_dir / "nested.mp3"

    for p in (mp3, mp4, webp, ignored_wav, ignored_txt, nested_mp3):
        p.write_bytes(b"data")

    items = scan_local_folder(tmp_path)
    names = {item.file_name for item in items}
    assert names == {mp3.name, mp4.name, webp.name, ignored_wav.name}

    by_ext = {item.extension: item for item in items}
    assert by_ext[".mp3"].media_type == "audio"
    assert by_ext[".wav"].media_type == "audio"
    assert by_ext[".mp4"].media_type == "video"
    assert by_ext[".webp"].media_type == "image"
    assert nested_mp3.name not in names


def test_local_music_panel_sort_filter_selection_and_highlight(qtbot) -> None:
    panel = LocalMusicPanel(theme="dark")
    qtbot.addWidget(panel)

    items = [
        LocalMediaItem("C:/m/b.mp3", "b.mp3", "Beta", "Artist B", 120, 2000, ".mp3", "audio", 1.0),
        LocalMediaItem("C:/m/a.mp3", "a.mp3", "Alpha", "Artist A", 240, 1000, ".mp3", "audio", 2.0),
        LocalMediaItem("C:/m/c.webp", "c.webp", "Cover", "", 0, 500, ".webp", "image", 3.0),
    ]
    panel.set_folder("C:/m", items)
    assert [i.title for i in panel.visible_items] == ["Alpha", "Beta", "Cover"]

    # Sort descending by title
    panel._on_header_clicked(1)
    assert [i.title for i in panel.visible_items] == ["Cover", "Beta", "Alpha"]

    # Sort ascending by duration (col 4)
    panel._on_header_clicked(4)
    assert [i.title for i in panel.visible_items] == ["Cover", "Beta", "Alpha"]

    # Filter by extension
    panel.search_input.setText(".webp")
    qtbot.waitUntil(lambda: len(panel.visible_items) == 1, timeout=1000)
    assert panel.visible_items[0].file_name == "c.webp"

    panel.search_input.setText("")
    qtbot.waitUntil(lambda: len(panel.visible_items) == 3, timeout=1000)

    # Mark playing highlights title item bold
    alpha_id = panel.visible_items[2].track_id
    panel.mark_playing(alpha_id)
    assert panel.table.item(2, 1).font().bold() is True
    assert panel.table.item(0, 1).font().bold() is False

    # Select all + bulk delete emission
    panel.select_all_cb.setChecked(True)
    emitted: list[list[str]] = []
    panel.bulk_delete_requested.connect(emitted.append)
    panel.bulk_delete_button.click()
    assert len(emitted) == 1
    assert len(emitted[0]) == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows SHFileOperationW test")
def test_send_to_recycle_bin_uses_allowundo_and_handles_errors(tmp_path: Path) -> None:
    import ctypes

    target = tmp_path / "song.mp3"
    target.write_bytes(b"123")
    expected = f"{target.resolve()}\0\0"

    captured: dict[str, object] = {}

    def fake_sh_file_op(op_ptr):
        op = op_ptr._obj
        captured["wFunc"] = op.wFunc
        captured["fFlags"] = op.fFlags
        captured["pFrom"] = ctypes.wstring_at(op.pFrom, len(expected))
        return 0

    fake_shell32 = SimpleNamespace(SHFileOperationW=fake_sh_file_op)
    with patch("src.utils.file_ops.ctypes.windll", SimpleNamespace(shell32=fake_shell32)):
        file_ops.send_to_recycle_bin(target)

    assert captured["wFunc"] == file_ops._FO_DELETE
    assert int(captured["fFlags"]) & file_ops._FOF_ALLOWUNDO
    assert captured["pFrom"] == expected

    def fake_fail(_op_ptr):
        return 120

    fail_shell32 = SimpleNamespace(SHFileOperationW=fake_fail)
    with patch("src.utils.file_ops.ctypes.windll", SimpleNamespace(shell32=fail_shell32)):
        with pytest.raises(OSError):
            file_ops.send_to_recycle_bin(target)


def test_player_bar_playback_controls_and_click_seek(qtbot) -> None:
    bar = PlayerBar(initial_volume=50, theme="dark", shuffle_enabled=False, repeat_mode="off")
    qtbot.addWidget(bar)
    bar.resize(700, 90)
    bar.show()

    shuffles: list[bool] = []
    repeats: list[str] = []
    bar.shuffle_toggled.connect(shuffles.append)
    bar.repeat_mode_changed.connect(repeats.append)

    bar.shuffle_button.click()
    bar.shuffle_button.click()
    assert shuffles == [True, False]

    bar.repeat_button.click()
    bar.repeat_button.click()
    bar.repeat_button.click()
    assert repeats == ["all", "one", "off"]

    with qtbot.waitSignal(bar.prev_clicked, timeout=1000):
        bar.prev_button.click()
    with qtbot.waitSignal(bar.next_clicked, timeout=1000):
        bar.next_button.click()

    # Click near center of seek slider jumps directly to ~50%
    bar.update_duration(100_000)
    seeks: list[int] = []
    bar.seek_requested.connect(seeks.append)
    slider = bar.seek_slider
    click_pos = QPointF(slider.width() * 0.6, slider.height() / 2)
    event = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        click_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    slider.mousePressEvent(event)
    assert len(seeks) == 1
    assert 35_000 <= seeks[0] <= 80_000


def test_config_and_settings_preserve_new_playback_and_folder_fields(qtbot, tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    manager = ConfigManager(cfg_path)
    cfg = AppConfig(
        local_music_dir=str(tmp_path),
        shuffle_enabled=True,
        repeat_mode="one",
    )
    manager.save(cfg)
    loaded = manager.load()
    assert loaded.local_music_dir == str(tmp_path)
    assert loaded.shuffle_enabled is True
    assert loaded.repeat_mode == "one"

    invalid = AppConfig.from_dict({"repeat_mode": "invalid"})
    assert invalid.repeat_mode == "off"

    dialog = SettingsDialog(loaded)
    qtbot.addWidget(dialog)
    saved = dialog.to_config()
    assert saved.local_music_dir == str(tmp_path)
    assert saved.shuffle_enabled is True
    assert saved.repeat_mode == "one"


def _make_window(qtbot, tmp_path: Path) -> tuple[MainWindow, DownloadRepository]:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"))
    cfg_mgr.save(cfg)
    win = MainWindow(app_data_dir=tmp_path, config_manager=cfg_mgr, config=cfg, repo=repo)
    qtbot.addWidget(win)
    return win, repo


def test_bulk_delete_keeps_db_row_when_recycle_bin_fails(qtbot, tmp_path: Path) -> None:
    win, repo = _make_window(qtbot, tmp_path)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir(exist_ok=True)
    f_ok = dl_dir / "ok.mp3"
    f_fail = dl_dir / "fail.mp3"
    f_ok.write_bytes(b"ok")
    f_fail.write_bytes(b"locked")

    repo.upsert_completed(TrackInfo("id_ok", "https://youtu.be/id_ok", "OK"), f_ok, 2, "mp3", 192)
    repo.upsert_completed(TrackInfo("id_fail", "https://youtu.be/id_fail", "Locked"), f_fail, 6, "mp3", 192)
    win._refresh_history()

    def fake_recycle(path: Path) -> None:
        if Path(path) == f_fail.resolve():
            raise OSError("File in use")

    class _FakeMsgBox:
        ButtonRole = QMessageBox.ButtonRole

        def __init__(self, _parent=None):
            self._buttons: list[object] = []

        def setWindowTitle(self, _t):
            pass

        def setText(self, _t):
            pass

        def addButton(self, label, _role):
            self._buttons.append(label)
            return label

        def setDefaultButton(self, _btn):
            pass

        def exec(self):
            return 0

        def clickedButton(self):
            return self._buttons[0]  # "Xóa lịch sử & chuyển file vào Thùng rác"

    with (
        patch("src.ui.main_window.QMessageBox", _FakeMsgBox) as _m,
        patch("src.ui.main_window.send_to_recycle_bin", side_effect=fake_recycle),
    ):
        _m.warning = lambda *args, **kwargs: None
        win._delete_many_by_video_ids(["id_ok", "id_fail"])

    assert repo.get_by_video_id("id_ok") is None
    assert repo.get_by_video_id("id_fail") is not None


def test_mainwindow_local_playback_context_repeat_and_shuffle(qtbot, tmp_path: Path) -> None:
    win, _repo = _make_window(qtbot, tmp_path)
    music_dir = tmp_path / "local"
    music_dir.mkdir()
    p1 = music_dir / "01.mp3"
    p2 = music_dir / "02.mp3"
    p3 = music_dir / "03.webp"
    for p in (p1, p2, p3):
        p.write_bytes(b"\x00" * 64)

    items = scan_local_folder(music_dir)
    win._local_panel.set_folder(str(music_dir), items)

    # Start playing first audio track (skips .webp image in audio playlist context)
    win._play_local_file(str(p1))
    assert win._playback_context == "local"
    playlist = win._get_active_audio_playlist()
    assert len(playlist) == 2

    # Repeat all wraps around forward & backward
    win._config.repeat_mode = "all"
    win._play_relative_track(1)
    assert win._player.current_path == p2.resolve()
    win._play_relative_track(1)
    assert win._player.current_path == p1.resolve()
    win._play_relative_track(-1)
    assert win._player.current_path == p2.resolve()

    # Repeat one replays current track on track_ended
    win._config.repeat_mode = "one"
    win._on_track_ended()
    assert win._player.current_path == p2.resolve()

    # Shuffle picks the other track and prev returns to shuffle history
    win._config.repeat_mode = "off"
    win._config.shuffle_enabled = True
    win._play_relative_track(1)
    assert win._player.current_path == p1.resolve()
    win._play_relative_track(-1)
    assert win._player.current_path == p2.resolve()

    # Local delete releases active lock before sending to Recycle Bin
    recycled: list[Path] = []
    with (
        patch("src.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes),
        patch("src.ui.main_window.send_to_recycle_bin", side_effect=lambda p: recycled.append(Path(p))),
        patch.object(win, "_refresh_local_folder"),
    ):
        win._delete_local_file(str(p2))
    assert win._player.current_path is None
    assert recycled == [p2]
