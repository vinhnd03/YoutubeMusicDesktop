from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtMultimedia import QMediaPlayer

from src.core.config_manager import ConfigManager
from src.core.lyrics_service import LyricLine, LyricsDocument
from src.core.models import EQ_PRESETS, AppConfig, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import set_language
from src.ui.main_window import MainWindow
from src.ui.widgets.controls import ElidedLabel
from src.ui.widgets.cookie_guide_dialog import CookieGuideDialog
from src.ui.widgets.eq_dialog import EqDialog
from src.ui.widgets.lyrics_panel import LyricsPanel
from src.ui.widgets.media_preview_panel import MediaPreviewPanel
from src.ui.widgets.mini_player import MiniPlayerWindow, clamp_window_position
from src.ui.widgets.now_playing_panel import NowPlayingPanel
from src.ui.widgets.settings_dialog import SettingsDialog


def test_cookie_guide_dialog_and_preview_error_buttons(qtbot) -> None:
    dlg = CookieGuideDialog(theme="dark")
    qtbot.addWidget(dlg)
    assert dlg.open_settings_requested is False
    dlg.open_settings_button.click()
    assert dlg.open_settings_requested is True

    panel = MediaPreviewPanel(theme="dark", mode="audio")
    qtbot.addWidget(panel)
    panel.set_error("YouTube bot check", "https://youtu.be/abc", needs_cookie_guide=True)
    from PyQt6.QtWidgets import QPushButton

    texts = [b.text() for b in panel.findChildren(QPushButton)]
    assert "How to fix cookies" in texts
    assert "Open Cookie Settings" in texts

    settings = SettingsDialog(AppConfig())
    qtbot.addWidget(settings)
    settings.tabs.setCurrentIndex(2)
    settings.focus_cookies_section()
    assert settings.tabs.currentIndex() == 0
    panel.cleanup()


def test_mini_player_sync_and_screen_clamp(qtbot, tmp_path: Path) -> None:
    mini = MiniPlayerWindow(theme="dark", always_on_top=True)
    qtbot.addWidget(mini)
    track = TrackInfo("mp1", "https://youtu.be/mp1", "A Very Long Song Title That Should Elide Properly", "Artist")
    mini.update_track(track, None)
    mini.update_duration(180000)
    mini.update_position(65000)
    mini.update_playback_state(QMediaPlayer.PlaybackState.PlayingState)
    mini.update_sleep_remaining(125)
    assert mini.cur_time.text() == "01:05"
    assert mini.tot_time.text() == "03:00"
    assert mini.sleep_badge.text() == "02:05"
    assert mini.sleep_badge.isHidden() is False

    clamped = clamp_window_position(-99999, -99999, mini.width(), mini.height())
    assert clamped.x() >= 0 and clamped.y() >= 0


def test_now_playing_video_stage_and_lyrics_panel(qtbot, tmp_path: Path) -> None:
    panel = NowPlayingPanel(theme="dark")
    qtbot.addWidget(panel)
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"mp4")

    panel.update_track(TrackInfo("v1", "https://youtu.be/v1", "Video", "Chan", media_type="video"), mp4)
    assert panel.stage_stack.currentIndex() == 1
    panel.video_stage.show_codec_error("missing codec")
    assert panel.video_stage.error_banner.isHidden() is False

    mp3 = tmp_path / "song.mp3"
    mp3.write_bytes(b"mp3")
    panel.update_track(TrackInfo("a1", "https://youtu.be/a1", "Song", "Art", media_type="audio"), mp3)
    assert panel.stage_stack.currentIndex() == 0

    lyrics = LyricsPanel(theme="dark")
    qtbot.addWidget(lyrics)
    doc = LyricsDocument(
        lines=[LyricLine(1000, "Line 1"), LyricLine(5000, "Line 2")],
        synced=True,
        source="lrclib",
    )
    lyrics.set_lyrics(doc)
    lyrics.update_position(5200)
    assert lyrics._active_idx == 1

    seeks: list[int] = []
    lyrics.seek_requested.connect(seeks.append)
    lyrics.lines_list.itemClicked.emit(lyrics.lines_list.item(0))
    assert seeks == [1000]
    panel.cleanup()


def test_eq_dialog_presets_and_loudness_signals(qtbot) -> None:
    dlg = EqDialog(
        eq_enabled=False,
        eq_preset="flat",
        eq_bands_db=[0.0, 0.0, 0.0, 0.0, 0.0],
        loudness_enabled=False,
        target_lufs=-14.0,
    )
    qtbot.addWidget(dlg)

    eq_events: list[tuple[bool, str, list[float]]] = []
    loud_events: list[tuple[bool, float]] = []
    dlg.eq_changed.connect(lambda en, pre, bands: eq_events.append((en, pre, bands)))
    dlg.loudness_changed.connect(lambda en, tgt: loud_events.append((en, tgt)))

    bass_idx = dlg.preset_combo.findData("bass_boost")
    dlg.preset_combo.setCurrentIndex(bass_idx)
    assert dlg.current_bands() == list(EQ_PRESETS["bass_boost"])
    assert eq_events[-1][1] == "bass_boost"

    dlg.loudness_cb.setChecked(True)
    assert loud_events[-1][0] is True


def test_elided_label_and_spontaneous_tray_guard(qtbot, tmp_path: Path) -> None:
    lbl = ElidedLabel("X" * 120)
    lbl.resize(80, 24)
    qtbot.addWidget(lbl)
    assert lbl.text().endswith("…") or lbl.text().endswith("...")
    assert lbl.full_text == "X" * 120
    assert lbl.minimumSizeHint().height() >= lbl.fontMetrics().height()
    assert lbl.sizeHint().height() >= lbl.fontMetrics().height()

    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), minimize_to_tray_on_close=True)
    cfg_mgr.save(cfg)

    win = MainWindow(tmp_path, cfg_mgr, cfg, repo, show_welcome=False)
    qtbot.addWidget(win)
    assert "&&" in win._chip_history.text()
    prog_event = QCloseEvent()
    assert win._should_minimize_to_tray(prog_event) is False
    # Calling win.close() in code must shut down cleanly, never trap in tray.
    win.close()
    assert win._shutdown_done is True

    # Ensure bilingual SettingsDialog stays valid in both locales
    try:
        for lang in ("en", "vi"):
            set_language(lang)
            sd = SettingsDialog(AppConfig(language=lang))
            qtbot.addWidget(sd)
            assert sd.tabs.count() == 3
    finally:
        set_language("en")
