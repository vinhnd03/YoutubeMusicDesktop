from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from src.core.config_manager import ConfigManager
from src.core.local_library import LocalMediaItem, build_local_media_item, scan_local_folder
from src.core.models import LOCAL_AUDIO_EXTENSIONS, AppConfig, TrackInfo
from src.database.connection import session
from src.database.download_repo import DownloadRepository
from src.database.migrations import SCHEMA_VERSION, run_migrations
from src.database.playlist_repo import PlaylistRepository
from src.ui.main_window import MainWindow
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.local_music_panel import LocalMusicPanel
from src.ui.widgets.playlist_panel import PlaylistPanel


def _make_audio_file(path: Path, payload: bytes = b"\x00" * 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_migration_v3_upgrades_and_cascades_delete(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    assert run_migrations(db_path) == SCHEMA_VERSION
    assert SCHEMA_VERSION >= 3

    repo = PlaylistRepository(db_path)
    pl = repo.create_playlist("Chill")
    song = _make_audio_file(tmp_path / "a" / "song1.mp3")
    item = build_local_media_item(song)
    assert item is not None
    added, skipped = repo.add_items(pl.id, [item])
    assert (added, skipped) == (1, 0)

    assert repo.delete_playlist(pl.id) is True
    with session(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM playlist_items;").fetchone()[0]
    assert count == 0
    assert song.is_file() is True
    repo.close()


def test_playlist_repo_crud_multi_folder_dedup_reorder_and_remove(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = PlaylistRepository(db_path)

    with pytest.raises(ValueError):
        repo.create_playlist("   ")

    pl = repo.create_playlist("Road Trip")
    with pytest.raises(ValueError):
        repo.create_playlist("road trip")  # case-insensitive unique

    renamed = repo.rename_playlist(pl.id, "Drive Mix")
    assert renamed.name == "Drive Mix"

    f1 = _make_audio_file(tmp_path / "folder_a" / "track1.mp3")
    f2 = _make_audio_file(tmp_path / "folder_b" / "track2.flac")
    f3 = _make_audio_file(tmp_path / "folder_c" / "track3.m4a")

    items = [build_local_media_item(p) for p in (f1, f2, f3)]
    assert all(i is not None for i in items)
    added, skipped = repo.add_items(pl.id, items)  # type: ignore[arg-type]
    assert (added, skipped) == (3, 0)

    # Duplicate insertion across different case path is skipped
    dup = LocalMediaItem(
        path=str(f1).upper() if str(f1).upper() != str(f1) else str(f1).lower(),
        file_name=f1.name,
        title="track1",
        artist="",
        duration_sec=0,
        file_size_bytes=64,
        extension=".mp3",
        media_type="audio",
        modified_at=1.0,
    )
    added2, skipped2 = repo.add_items(pl.id, [dup])
    assert (added2, skipped2) == (0, 1)

    loaded = repo.list_items(pl.id)
    assert [Path(i.file_path).name for i in loaded] == ["track1.mp3", "track2.flac", "track3.m4a"]
    assert [i.position for i in loaded] == [0, 1, 2]

    # Reorder: move track3 to front, track1 to end
    repo.reorder_items(pl.id, [loaded[2].id, loaded[1].id, loaded[0].id])
    reordered = repo.list_items(pl.id)
    assert [Path(i.file_path).name for i in reordered] == ["track3.m4a", "track2.flac", "track1.mp3"]
    assert [i.position for i in reordered] == [0, 1, 2]

    # Remove middle item recompacts positions
    removed = repo.remove_items(pl.id, [reordered[1].id])
    assert removed == 1
    remaining = repo.list_items(pl.id)
    assert [Path(i.file_path).name for i in remaining] == ["track3.m4a", "track1.mp3"]
    assert [i.position for i in remaining] == [0, 1]

    listed = repo.list_playlists()
    assert len(listed) == 1
    assert listed[0].item_count == 2
    repo.close()


def test_scan_local_folder_audio_extensions_only(tmp_path: Path) -> None:
    for name in ("a.mp3", "b.wav", "c.flac", "d.m4a", "e.ogg", "f.aac", "clip.mp4", "pic.webp", "note.txt"):
        _make_audio_file(tmp_path / name)

    items = scan_local_folder(tmp_path, extensions=LOCAL_AUDIO_EXTENSIONS)
    assert {item.file_name for item in items} == {"a.mp3", "b.wav", "c.flac", "d.m4a", "e.ogg", "f.aac"}
    assert all(item.media_type == "audio" for item in items)


def test_playlist_panel_ui_reorder_filter_and_missing_badge(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = PlaylistRepository(db_path)
    pl = repo.create_playlist("Focus")

    f1 = _make_audio_file(tmp_path / "d1" / "Alpha.mp3")
    f2 = _make_audio_file(tmp_path / "d2" / "Beta.mp3")
    repo.add_items(pl.id, [build_local_media_item(f1), build_local_media_item(f2)])  # type: ignore[list-item]
    items = repo.list_items(pl.id)

    panel = PlaylistPanel(theme="dark")
    qtbot.addWidget(panel)
    panel.set_playlists(repo.list_playlists(), selected_id=pl.id)
    panel.set_items(repo.get_playlist(pl.id), items, missing_ids={items[1].id})

    assert panel.table.rowCount() == 2
    assert "Missing" in panel.table.item(1, 1).text()
    assert panel.table.dragEnabled() is True

    # Selecting second row enables move up and emits new order
    panel.table.selectRow(1)
    reordered_emits: list[tuple[int, list[int]]] = []
    panel.reorder_items_requested.connect(lambda pid, ids: reordered_emits.append((pid, ids)))
    panel.move_up_button.click()
    assert reordered_emits == [(pl.id, [items[1].id, items[0].id])]

    # Filtering disables drag-and-drop reorder
    panel.search_input.setText("Alpha")
    assert panel.table.rowCount() == 1
    assert panel.table.dragEnabled() is False
    assert panel.move_up_button.isEnabled() is False
    repo.close()


def test_local_music_panel_add_to_playlist_filters_audio_only(qtbot) -> None:
    panel = LocalMusicPanel(theme="dark")
    qtbot.addWidget(panel)

    items = [
        LocalMediaItem("C:/m/a.mp3", "a.mp3", "Alpha", "", 10, 100, ".mp3", "audio", 1.0),
        LocalMediaItem("C:/m/b.mp4", "b.mp4", "Clip", "", 20, 200, ".mp4", "video", 2.0),
        LocalMediaItem("C:/m/c.webp", "c.webp", "Pic", "", 0, 50, ".webp", "image", 3.0),
    ]
    panel.set_folder("C:/m", items)
    panel.select_all_cb.setChecked(True)

    emitted: list[list[str]] = []
    panel.add_to_playlist_requested.connect(emitted.append)
    assert panel.add_to_playlist_button.isEnabled() is True
    panel.add_to_playlist_button.click()
    assert emitted == [["C:/m/a.mp3"]]


def test_mainwindow_playlist_playback_skips_missing_and_preserves_files(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    pl_repo = PlaylistRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), lyrics_auto_fetch=False)
    cfg_mgr.save(cfg)

    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
        playlist_repo=pl_repo,
    )
    qtbot.addWidget(win)

    f1 = _make_audio_file(tmp_path / "dir1" / "one.mp3")
    f_missing = _make_audio_file(tmp_path / "dir2" / "gone.mp3")
    f2 = _make_audio_file(tmp_path / "dir3" / "two.mp3")

    pl = pl_repo.create_playlist("Multi Folder")
    pl_repo.add_items(
        pl.id,
        [build_local_media_item(f1), build_local_media_item(f_missing), build_local_media_item(f2)],  # type: ignore[list-item]
    )
    f_missing.unlink()

    win._refresh_playlists(select_id=pl.id)
    assert win._tabs.count() >= 6
    assert win._chip_playlist.text() == "Playlist (1)"

    win._play_playlist_all(pl.id)
    assert win._playback_context == "playlist"
    assert win._player.current_path == f1.resolve()

    active = win._get_active_audio_playlist()
    assert len(active) == 2
    assert [Path(p).name for _t, p in active] == ["one.mp3", "two.mp3"]

    win._play_relative_track(1)
    assert win._player.current_path == f2.resolve()

    # Deleting playlist does not delete source files
    with patch("src.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
        win._delete_playlist_dialog(pl.id)

    assert pl_repo.list_playlists() == []
    assert f1.is_file() is True
    assert f2.is_file() is True


def test_history_table_add_to_playlist_filters_audio_and_row_button(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    a1 = _make_audio_file(tmp_path / "a1.mp3")
    v1 = _make_audio_file(tmp_path / "v1.mp4")

    repo.upsert_completed(
        TrackInfo("aud1", "https://youtu.be/aud1", "Audio Song", "Artist A", 180, media_type="audio"),
        a1,
        1024,
        "mp3",
        192,
    )
    repo.upsert_completed(
        TrackInfo("vid1", "https://youtu.be/vid1", "Video Clip", "Channel B", 120, media_type="video"),
        v1,
        2048,
        "mp4",
        0,
        media_type="video",
    )

    ht = HistoryTable(theme="dark")
    qtbot.addWidget(ht)
    ht.set_records(repo.list_all())
    assert ht.add_to_playlist_button.isEnabled() is False

    # Selecting all enables button and emits only audio video_ids
    emitted: list[list[str]] = []
    ht.add_to_playlist_requested.connect(emitted.append)
    ht.select_all_cb.setChecked(True)
    assert ht.add_to_playlist_button.isEnabled() is True
    ht.add_to_playlist_button.click()
    assert emitted == [["aud1"]]

    # Per-row playlist button exists only for audio row
    records = repo.list_all()
    audio_row = next(i for i, r in enumerate(records) if r.video_id == "aud1")
    video_row = next(i for i, r in enumerate(records) if r.video_id == "vid1")
    audio_btns = ht.table.cellWidget(audio_row, 6).findChildren(type(ht.add_to_playlist_button))
    video_btns = ht.table.cellWidget(video_row, 6).findChildren(type(ht.add_to_playlist_button))
    assert any(b.toolTip() == "Add to playlist" for b in audio_btns)
    assert not any(b.toolTip() == "Add to playlist" for b in video_btns)

    pl_btn = next(b for b in audio_btns if b.toolTip() == "Add to playlist")
    pl_btn.click()
    assert emitted == [["aud1"], ["aud1"]]
    repo.close()


def test_mainwindow_add_history_videos_to_playlist_skips_missing_and_uses_fallback(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    pl_repo = PlaylistRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), lyrics_auto_fetch=False)
    cfg_mgr.save(cfg)

    existing_mp3 = _make_audio_file(tmp_path / "downloads" / "raw_name.mp3")
    missing_mp3 = tmp_path / "downloads" / "deleted.mp3"
    video_mp4 = _make_audio_file(tmp_path / "downloads" / "clip.mp4")

    repo.upsert_completed(
        TrackInfo("h_ok", "https://youtu.be/h_ok", "Pretty Title", "Pretty Artist", 215, media_type="audio"),
        existing_mp3,
        64,
        "mp3",
        192,
    )
    repo.upsert_completed(
        TrackInfo("h_miss", "https://youtu.be/h_miss", "Missing Song", "Ghost", 100, media_type="audio"),
        missing_mp3,
        64,
        "mp3",
        192,
    )
    repo.upsert_completed(
        TrackInfo("h_vid", "https://youtu.be/h_vid", "Video Only", "Chan", 90, media_type="video"),
        video_mp4,
        64,
        "mp4",
        0,
        media_type="video",
    )

    pl = pl_repo.create_playlist("From History")
    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
        playlist_repo=pl_repo,
    )
    qtbot.addWidget(win)

    with patch("src.ui.main_window.QInputDialog.getItem", return_value=(f"{pl.name} (0)", True)):
        win._on_add_history_videos_to_playlist(["h_ok", "h_miss", "h_vid"])

    items = pl_repo.list_items(pl.id)
    assert len(items) == 1
    assert items[0].title == "Pretty Title"
    assert items[0].artist == "Pretty Artist"
    assert items[0].duration_sec == 215
    assert "skipped 1 missing file" in win._status_bar.currentMessage()
    pl_repo.close()
    repo.close()
