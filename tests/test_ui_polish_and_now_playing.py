from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import QApplication

from src.core.config_manager import ConfigManager
from src.core.models import AppConfig, TrackInfo
from src.core.player import AudioPlayer
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.ui.main_window import MainWindow, apply_theme
from src.ui.widgets.media_preview_panel import MediaPreviewPanel
from src.ui.widgets.now_playing_panel import NowPlayingPanel


def test_apply_theme_resolves_placeholders_and_palette(qtbot) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)

    for theme, expected_hl in (("dark", "#1e3a5f"), ("light", "#dbeafe")):
        apply_theme(app, theme)
        qss = app.styleSheet()
        assert "{{" not in qss
        assert "}}" not in qss
        assert app.palette().highlight().color().name().lower() == expected_hl


def test_playlist_preview_marks_downloaded_and_updates_in_place(qtbot) -> None:
    panel = MediaPreviewPanel(theme="dark", mode="audio")
    panel.resize(960, 600)
    panel.set_config(AppConfig(bitrate_kbps=320))
    qtbot.addWidget(panel)
    panel.show()

    tracks = [
        TrackInfo("v1", "https://youtu.be/v1", "Song One", "Artist A", 180, playlist_title="My Mix"),
        TrackInfo("v2", "https://youtu.be/v2", "Song Two", "Artist B", 200, playlist_title="My Mix"),
        TrackInfo("v3", "https://youtu.be/v3", "Song Three", "Artist C", 210, playlist_title="My Mix"),
    ]
    panel.set_tracks(tracks, mode="audio", downloaded_ids={"v1"}, pending_ids={"v2"})

    row1, cb1, _t1, badge1, btn1 = panel._playlist_row_refs["v1"]
    _row2, cb2, _t2, badge2, _btn2 = panel._playlist_row_refs["v2"]
    _row3, cb3, _t3, badge3, _btn3 = panel._playlist_row_refs["v3"]

    assert badge1.text() == "Saved"
    assert cb1.isChecked() is False
    assert badge2.text() == "Pending"
    assert cb2.isChecked() is True
    assert badge3.isHidden() is True
    assert cb3.isChecked() is True
    assert panel._playlist_dl_all_btn.text() == "Download remaining (2)"

    # Clicking action button on downloaded track emits play_requested, NOT download_requested
    with qtbot.waitSignal(panel.play_requested, timeout=1000) as blocker:
        btn1.click()
    assert blocker.args == ["v1"]

    # In-place update when v2 completes keeps the exact same row frame instance!
    panel.set_download_states(downloaded_ids={"v1", "v2"}, downloading_ids=set(), pending_ids=set())
    assert panel._playlist_row_refs["v1"][0] is row1
    assert badge2.text() == "Saved"
    assert cb2.isChecked() is False
    assert panel._playlist_dl_all_btn.text() == "Download remaining (1)"

    # All downloaded disables bulk download button
    panel.set_download_states(downloaded_ids={"v1", "v2", "v3"})
    assert panel._playlist_dl_all_btn.text() == "All downloaded"
    assert panel._playlist_dl_all_btn.isEnabled() is False
    panel.cleanup()


def test_now_playing_vinyl_disc_controls_and_sleep_timer(qtbot, tmp_path: Path) -> None:
    panel = NowPlayingPanel(theme="dark")
    panel.resize(960, 560)
    qtbot.addWidget(panel)
    panel.show()

    t1 = TrackInfo("n1", "https://youtu.be/n1", "Henceforth", "MyGO!!!!!", 235)
    t2 = TrackInfo("n2", "https://youtu.be/n2", "Haruhikage", "CRYCHIC", 260)
    panel.set_playlist([(t1, str(tmp_path / "n1.mp3")), (t2, str(tmp_path / "n2.mp3"))])
    panel.update_track(t1, tmp_path / "n1.mp3", source_context="history")
    panel.update_playback_state(QMediaPlayer.PlaybackState.PlayingState)

    assert panel.vinyl_disc.is_animating is True
    start_angle = panel.vinyl_disc.angle_deg
    qtbot.waitUntil(lambda: panel.vinyl_disc.angle_deg > start_angle, timeout=1000)

    # Speed selector emits playback_rate_changed
    with qtbot.waitSignal(panel.playback_rate_changed, timeout=1000) as speed_blocker:
        idx_15 = panel.speed_combo.findData(1.5)
        panel.speed_combo.setCurrentIndex(idx_15)
    assert speed_blocker.args == [1.5]

    # Sleep timer activates countdown badge
    panel.sleep_combo.setCurrentIndex(1)  # 15 minutes
    assert panel.sleep_remaining_sec == 15 * 60
    assert panel.sleep_status_badge.isHidden() is False
    panel.sleep_combo.setCurrentIndex(0)
    assert panel.sleep_remaining_sec == 0
    assert panel.sleep_status_badge.isHidden() is True

    # Clicking up-next row emits playlist_track_selected
    with qtbot.waitSignal(panel.playlist_track_selected, timeout=1000) as sel_blocker:
        item2 = panel.up_next_list.item(1)
        panel.up_next_list.itemClicked.emit(item2)
    assert sel_blocker.args == ["n2"]

    # Hiding widget pauses vinyl timer to save CPU
    panel.hide()
    assert panel.vinyl_disc.is_animating is False
    panel.cleanup()


def test_audio_player_playback_rate_clamping(qtbot) -> None:
    player = AudioPlayer()
    player.set_playback_rate(1.25)
    assert abs(player.playback_rate() - 1.25) < 0.01
    player.set_playback_rate(9.0)
    assert abs(player.playback_rate() - 2.5) < 0.01
    player.set_playback_rate(0.1)
    assert abs(player.playback_rate() - 0.5) < 0.01


def test_mainwindow_hides_player_bar_on_now_playing_tab(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), lyrics_auto_fetch=False)
    cfg_mgr.save(cfg)

    mp3 = tmp_path / "song.mp3"
    mp3.write_bytes(b"\x00" * 64)
    track = TrackInfo("t1", "https://youtu.be/t1", "Song 1", "Artist 1", 120)

    win = MainWindow(
        app_data_dir=tmp_path,
        config_manager=cfg_mgr,
        config=cfg,
        repo=repo,
        show_welcome=False,
    )
    qtbot.addWidget(win)
    win.show()

    # No track loaded -> player bar stays hidden everywhere
    win._transition_to_results(win._history_table, animate=False)
    assert win._player_bar.isHidden() is True

    # Playing a track on History tab shows the bottom player bar
    win._play_context_track(track, str(mp3))
    assert win._player_bar.isVisible() is True

    # Switching to Now Playing tab hides the bottom player bar
    win._tabs.setCurrentWidget(win._now_playing_panel)
    assert win._player_bar.isHidden() is True

    # Playing/reloading another track while on Now Playing tab keeps it hidden
    track2 = TrackInfo("t2", "https://youtu.be/t2", "Song 2", "Artist 2", 150)
    win._play_context_track(track2, str(mp3))
    assert win._player_bar.isHidden() is True

    # Switching to Local or History tab shows the bottom player bar again
    win._tabs.setCurrentWidget(win._local_panel)
    assert win._player_bar.isVisible() is True

    # Returning to landing page keeps player bar visible while track is loaded
    win._transition_to_landing(animate=False)
    assert win._player_bar.isVisible() is True

    # Jumping from landing directly to Now Playing tab hides player bar
    win._transition_to_results(win._now_playing_panel, animate=False)
    assert win._player_bar.isHidden() is True

    # Unloading active track keeps player bar hidden even on other tabs
    win._player.stop_and_unload()
    win._tabs.setCurrentWidget(win._history_table)
    assert win._player_bar.isHidden() is True
