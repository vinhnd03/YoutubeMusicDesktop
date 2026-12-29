from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QPixmap, QWheelEvent
from PyQt6.QtWidgets import QGroupBox

from src.core.config_manager import ConfigManager
from src.core.local_library import LocalMediaItem, build_local_media_item
from src.core.models import AppConfig, DownloadStatus, DownloadTask, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.database.playlist_repo import PlaylistRepository
from src.ui.main_window import MainWindow
from src.ui.widgets.controls import NoWheelComboBox
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.local_music_panel import LocalMusicPanel
from src.ui.widgets.media_preview_panel import MediaPreviewPanel
from src.ui.widgets.now_playing_panel import NowPlayingPanel
from src.ui.widgets.playlist_panel import PlaylistPanel
from src.ui.widgets.queue_panel import QueuePanel
from src.ui.widgets.settings_dialog import SettingsDialog


def test_no_wheel_combobox_ignores_scroll_event(qtbot) -> None:
    combo = NoWheelComboBox()
    combo.addItems(["A", "B", "C"])
    combo.setCurrentIndex(1)
    qtbot.addWidget(combo)
    combo.show()

    wheel = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    combo.wheelEvent(wheel)
    assert wheel.isAccepted() is False
    assert combo.currentIndex() == 1


def test_app_config_auto_play_after_download_defaults_false_and_settings_tabs(qtbot) -> None:
    cfg = AppConfig()
    assert cfg.auto_play_after_download is False
    assert cfg.language == "en"

    loaded = AppConfig.from_dict({"language": "invalid", "auto_play_after_download": True})
    assert loaded.language == "en"
    assert loaded.auto_play_after_download is True

    dialog = SettingsDialog(loaded)
    qtbot.addWidget(dialog)
    assert dialog.tabs.count() == 4
    assert dialog.tabs.tabText(0) == "General"
    assert dialog.tabs.tabText(1) == "Music && Video"
    assert dialog.tabs.tabText(2) == "Network && Account"
    assert dialog.tabs.tabText(3) == "System && Maintenance"

    # Combined Music & Video tab holds Audio, Naming/Playlist/SponsorBlock, and Video groups
    groups = dialog.tabs.widget(1).findChildren(QGroupBox)
    assert len(groups) == 3

    lang_idx = dialog.language_combo.findData("vi")
    dialog.language_combo.setCurrentIndex(lang_idx)
    dialog.auto_play_after_download_cb.setChecked(False)
    out = dialog.to_config()
    assert out.language == "vi"
    assert out.auto_play_after_download is False


def test_preview_panel_respects_auto_play_after_download(qtbot) -> None:
    panel = MediaPreviewPanel(theme="dark", mode="audio")
    panel.set_config(AppConfig(auto_play_after_download=False))
    qtbot.addWidget(panel)

    track = TrackInfo("ap1", "https://youtu.be/ap1", "Song AP", "Artist", 120)
    panel.set_tracks([track], mode="audio")

    emitted: list[tuple[list[TrackInfo], str, bool]] = []
    panel.download_requested.connect(lambda trks, mode, auto: emitted.append((trks, mode, auto)))

    from PyQt6.QtWidgets import QPushButton

    buttons = [b.text() for b in panel.findChildren(QPushButton)]
    assert "Download Audio" in buttons
    assert "Download && Play" not in buttons
    primary_btn = next(b for b in panel.findChildren(QPushButton) if b.text() == "Download Audio")
    primary_btn.click()
    assert emitted[-1][2] is False

    # Turning option ON shows "Download && Play" (renders as "Download & Play") + "Add to queue"
    panel.set_config(AppConfig(auto_play_after_download=True))
    buttons_on = [b.text() for b in panel.findChildren(QPushButton)]
    assert "Download && Play" in buttons_on
    assert "Add to queue" in buttons_on
    play_btn = next(b for b in panel.findChildren(QPushButton) if b.text() == "Download && Play")
    play_btn.click()
    assert emitted[-1][2] is True
    panel.cleanup()


def test_now_playing_volume_sync_and_full_bleed_vinyl_render(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), volume=70)
    cfg_mgr.save(cfg)

    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
    )
    qtbot.addWidget(win)

    assert win._now_playing_panel.volume_slider.value() == 70
    assert win._player_bar.volume_slider.value() == 70

    # Changing volume on NowPlayingPanel syncs PlayerBar & AudioPlayer
    win._now_playing_panel.volume_slider.setValue(35)
    assert win._player_bar.volume_slider.value() == 35
    assert win._player.volume() == 35
    assert win._now_playing_panel.volume_value_label.text() == "35%"

    # Muting on PlayerBar syncs NowPlayingPanel
    win._player_bar.toggle_mute()
    assert win._now_playing_panel.volume_slider.value() == 0
    assert win._player.volume() == 0

    # Non-square cover art renders cleanly on full-bleed disc
    wide = QPixmap(640, 360)
    wide.fill(Qt.GlobalColor.darkCyan)
    win._now_playing_panel.vinyl_disc.resize(360, 360)
    win._now_playing_panel.vinyl_disc.set_cover(wide, has_track=True)
    rendered = win._now_playing_panel.vinyl_disc.grab()
    assert not rendered.isNull()
    assert win._now_playing_panel.vinyl_disc._cover_pixmap.width() == 512
    assert win._now_playing_panel.vinyl_disc._cover_pixmap.height() == 512


def test_playlist_shuffle_order_and_shuffle_play(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    pl_repo = PlaylistRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), lyrics_auto_fetch=False)
    cfg_mgr.save(cfg)

    pl = pl_repo.create_playlist("Mix")
    files = []
    for name in ("01.mp3", "02.mp3", "03.mp3", "04.mp3"):
        p = tmp_path / name
        p.write_bytes(b"\x00" * 64)
        files.append(p)
    pl_repo.add_items(pl.id, [build_local_media_item(p) for p in files])  # type: ignore[list-item]
    before_ids = [item.id for item in pl_repo.list_items(pl.id)]

    panel = PlaylistPanel(theme="dark")
    qtbot.addWidget(panel)
    panel.set_playlists(pl_repo.list_playlists(), selected_id=pl.id)
    panel.set_items(pl_repo.get_playlist(pl.id), pl_repo.list_items(pl.id))

    reorders: list[tuple[int, list[int]]] = []
    panel.reorder_items_requested.connect(lambda pid, ids: reorders.append((pid, ids)))
    panel.shuffle_order_button.click()
    assert len(reorders) == 1
    assert reorders[0][0] == pl.id
    assert sorted(reorders[0][1]) == sorted(before_ids)
    assert reorders[0][1] != before_ids

    # Shuffle order is disabled while searching
    panel.search_input.setText("01")
    assert panel.shuffle_order_button.isEnabled() is False
    panel.search_input.setText("")

    # Shuffle play enables shuffle mode & loads a track in MainWindow
    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
        playlist_repo=pl_repo,
    )
    qtbot.addWidget(win)
    win._play_playlist_shuffle(pl.id)
    assert win._config.shuffle_enabled is True
    assert win._playback_context == "playlist"
    assert win._player.current_path is not None


def test_table_media_filters_isolate_bulk_selection(qtbot, tmp_path: Path) -> None:
    # 1) HistoryTable
    db_path = tmp_path / "hist.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    f_aud = tmp_path / "song.mp3"
    f_vid = tmp_path / "clip.mp4"
    f_aud.write_bytes(b"123")
    f_vid.write_bytes(b"456")
    repo.upsert_completed(TrackInfo("a1", "https://youtu.be/a1", "Song", media_type="audio"), f_aud, 3, "mp3", 192)
    repo.upsert_completed(TrackInfo("v1", "https://youtu.be/v1", "Clip", media_type="video"), f_vid, 3, "mp4", 0, media_type="video")

    ht = HistoryTable(theme="dark")
    qtbot.addWidget(ht)
    ht.set_records(repo.list_all())
    assert ht.table.rowCount() == 2
    assert ht._filter_buttons["audio"].text() == "Music (1)"
    assert ht._filter_buttons["video"].text() == "Video (1)"

    ht._filter_buttons["video"].click()
    assert ht.table.rowCount() == 1
    ht.select_all_cb.setChecked(True)
    assert ht.get_target_video_ids() == ["v1"]
    ht._filter_buttons["audio"].click()
    assert ht.table.rowCount() == 1
    assert ht.get_target_video_ids() == []
    repo.close()

    # 2) LocalMusicPanel
    lp = LocalMusicPanel(theme="dark")
    qtbot.addWidget(lp)
    lp.set_folder(
        "C:/m",
        [
            LocalMediaItem("C:/m/a.mp3", "a.mp3", "A", "", 10, 100, ".mp3", "audio", 1.0),
            LocalMediaItem("C:/m/v.mp4", "v.mp4", "V", "", 20, 200, ".mp4", "video", 2.0),
            LocalMediaItem("C:/m/i.webp", "i.webp", "I", "", 0, 50, ".webp", "image", 3.0),
        ],
    )
    lp._filter_buttons["video"].click()
    assert [i.file_name for i in lp.visible_items] == ["v.mp4"]
    lp._filter_buttons["image"].click()
    assert [i.file_name for i in lp.visible_items] == ["i.webp"]

    # 3) QueuePanel media filter combo
    qp = QueuePanel(theme="dark")
    qtbot.addWidget(qp)
    qp.set_tasks(
        [
            DownloadTask(track=TrackInfo("qa", "https://youtu.be/qa", "QA", media_type="audio"), status=DownloadStatus.PENDING),
            DownloadTask(track=TrackInfo("qv", "https://youtu.be/qv", "QV", media_type="video"), status=DownloadStatus.PENDING),
        ]
    )
    assert qp.table.rowCount() == 2
    idx_vid = qp.media_filter_combo.findData("video")
    qp.media_filter_combo.setCurrentIndex(idx_vid)
    assert qp.table.rowCount() == 1
    assert qp.table.item(0, 0).data(Qt.ItemDataRole.UserRole) == "qv"
