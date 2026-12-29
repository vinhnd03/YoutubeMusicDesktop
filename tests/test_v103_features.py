from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from src.core.cache_service import CacheService
from src.core.cookie_exporter import (
    delete_auth_cookies,
    format_netscape_cookies,
    format_netscape_cookies_detailed,
    has_youtube_auth_cookies,
    inspect_cookie_file,
    is_allowed_cookie_domain,
    is_essential_cookie,
    write_cookies_atomic,
)
from src.core.downloader import (
    YtDlpWorker,
    build_audio_format_selector,
    parse_sponsorblock_categories,
)
from src.core.local_library import scan_local_folder
from src.core.maintenance import (
    compute_storage_usage,
    export_backup_json,
    import_backup_json,
)
from src.core.models import AppConfig, TrackInfo
from src.core.playlist_io import export_m3u8, parse_m3u8
from src.database.download_repo import DownloadRepository
from src.database.migrations import SCHEMA_VERSION, _MIGRATION_V1, _MIGRATION_V3, _MIGRATION_V4, run_migrations
from src.database.playlist_repo import PlaylistRepository
from src.i18n import set_language
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.media_preview_panel import MediaPreviewPanel
from src.ui.widgets.settings_dialog import SettingsDialog
from src.utils.paths import get_cookies_txt_path, get_yt_auth_profile_dir
from src.utils.sanitize import render_filename_stem


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_migration_v4_to_v5_unique_video_and_media_type(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v4.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_MIGRATION_V1)
    conn.execute("ALTER TABLE downloads ADD COLUMN media_type TEXT NOT NULL DEFAULT 'audio';")
    conn.execute("ALTER TABLE downloads ADD COLUMN quality_label TEXT NOT NULL DEFAULT '';")
    conn.executescript(_MIGRATION_V3)
    conn.executescript(_MIGRATION_V4)
    conn.execute(
        """
        INSERT INTO downloads (
            video_id, source_url, title, artist, duration_sec, file_path,
            file_size_bytes, audio_format, bitrate_kbps, status, download_count,
            play_count, created_at, updated_at, media_type, quality_label
        ) VALUES ('vid1', 'https://youtube.com/watch?v=vid1', 'Song', 'Artist', 120,
                  'C:/music/song.mp3', 1000, 'mp3', 320, 'completed', 1, 3,
                  '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', 'audio', 'MP3 · 320 kbps');
        """
    )
    conn.execute("PRAGMA user_version = 4;")
    conn.commit()
    conn.close()

    assert run_migrations(db_path) == SCHEMA_VERSION == 5

    repo = DownloadRepository(db_path)
    try:
        mp3_file = tmp_path / "song.mp3"
        mp4_file = tmp_path / "song.mp4"
        mp3_file.write_bytes(b"mp3data")
        mp4_file.write_bytes(b"mp4data")

        t_audio = TrackInfo(video_id="vid1", source_url="https://youtube.com/watch?v=vid1", title="Song", media_type="audio")
        t_video = TrackInfo(video_id="vid1", source_url="https://youtube.com/watch?v=vid1", title="Song", media_type="video")
        repo.upsert_completed(t_audio, mp3_file, 7, "mp3", 320, media_type="audio")
        repo.upsert_completed(t_video, mp4_file, 7, "mp4", 0, media_type="video", quality_label="MP4 · Best")

        rows = repo.list_all()
        assert len(rows) == 2
        assert {r.media_type for r in rows} == {"audio", "video"}

        cache = CacheService(repo)
        assert cache.lookup("vid1", media_type="audio").path == mp3_file  # type: ignore[union-attr]
        assert cache.lookup("vid1", media_type="video").path == mp4_file  # type: ignore[union-attr]

        assert repo.delete_by_video_id("vid1", media_type="video") is True
        assert repo.get_by_video_id("vid1", media_type="audio") is not None
        assert repo.get_by_video_id("vid1", media_type="video") is None
    finally:
        repo.close()


def test_delete_missing_records(tmp_path: Path) -> None:
    db_path = tmp_path / "missing.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    try:
        existing = tmp_path / "ok.mp3"
        existing.write_bytes(b"abc")
        t1 = TrackInfo(video_id="a1", source_url="https://youtube.com/watch?v=a1", title="Keep")
        t2 = TrackInfo(video_id="a2", source_url="https://youtube.com/watch?v=a2", title="Missing")
        repo.upsert_completed(t1, existing, 3, "mp3", 320)
        repo.upsert_completed(t2, tmp_path / "gone.mp3", 3, "mp3", 320)
        assert repo.delete_missing() == 1
        assert [r.video_id for r in repo.list_all()] == ["a1"]
    finally:
        repo.close()


def test_local_library_recursive_and_extended_audio(tmp_path: Path) -> None:
    sub = tmp_path / "Artist" / "Album"
    sub.mkdir(parents=True)
    (tmp_path / "root.mp3").write_bytes(b"1")
    (sub / "nested.flac").write_bytes(b"2")
    (sub / "nested.m4a").write_bytes(b"3")
    (sub / "ignore.txt").write_bytes(b"4")

    flat = scan_local_folder(tmp_path, recursive=False)
    assert [i.file_name for i in flat] == ["root.mp3"]

    rec = scan_local_folder(tmp_path, recursive=True)
    assert {i.file_name for i in rec} == {"root.mp3", "nested.flac", "nested.m4a"}


def test_cookie_exporter_netscape_format_and_cleanup(tmp_path: Path) -> None:
    assert is_allowed_cookie_domain(".youtube.com") is True
    assert is_allowed_cookie_domain("music.youtube.com") is True
    assert is_allowed_cookie_domain("accounts.google.com") is True
    assert is_allowed_cookie_domain("mail.google.com") is False
    assert is_allowed_cookie_domain("googleusercontent.com") is False
    assert is_allowed_cookie_domain("example.com") is False

    assert is_essential_cookie(".youtube.com", "SAPISID") is True
    assert is_essential_cookie(".youtube.com", "YSC") is True
    assert is_essential_cookie(".youtube.com", "_ga") is False
    assert is_essential_cookie(".google.com", "SID") is True
    assert is_essential_cookie(".google.com", "NID") is False
    assert is_essential_cookie(".google.com", "YSC") is False

    raw = [
        {"domain": ".youtube.com", "path": "/", "secure": True, "httpOnly": True, "expires": 1893456000, "name": "SAPISID", "value": "old"},
        {"domain": ".youtube.com", "path": "/", "secure": True, "httpOnly": True, "expires": 1993456000, "name": "SAPISID", "value": "secret"},
        {"domain": ".youtube.com", "path": "/", "secure": False, "httpOnly": False, "expires": -1, "name": "LOGIN_INFO", "value": "abc"},
        {"domain": ".youtube.com", "path": "/", "secure": True, "httpOnly": False, "expires": 1000, "name": "PREF", "value": "expired"},
        {"domain": ".youtube.com", "path": "/", "secure": False, "httpOnly": False, "expires": -1, "name": "_ga", "value": "junk"},
        {"domain": ".google.com", "path": "/", "secure": True, "httpOnly": False, "expires": 1993456000, "name": "NID", "value": "tracking"},
        {"domain": ".evil.com", "path": "/", "secure": True, "httpOnly": False, "expires": 1893456000, "name": "TRACK", "value": "nope"},
    ]
    assert has_youtube_auth_cookies(raw) is True
    text, count, filtered = format_netscape_cookies_detailed(raw, now_ts=1700000000)
    assert count == 2
    assert filtered == 5
    assert "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1993456000\tSAPISID\tsecret" in text
    assert ".youtube.com\tTRUE\t/\tFALSE\t0\tLOGIN_INFO\tabc" in text
    assert "evil.com" not in text
    assert "_ga" not in text
    assert "NID" not in text
    assert "expired" not in text

    # Backward-compatible wrapper returns (content, count)
    compat_text, compat_count = format_netscape_cookies(raw)
    assert compat_count == 2
    assert "SAPISID\tsecret" in compat_text

    out = write_cookies_atomic(get_cookies_txt_path(tmp_path), text)
    audit_clean = inspect_cookie_file(out)
    assert audit_clean.total_count == 2
    assert audit_clean.essential_count == 2
    assert audit_clean.extra_count == 0
    assert audit_clean.has_auth_cookie is True

    noisy_file = tmp_path / "noisy_cookies.txt"
    noisy_file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".youtube.com\tTRUE\t/\tTRUE\t1993456000\tSAPISID\tabc\n"
        ".google.com\tTRUE\t/\tTRUE\t1993456000\tNID\ttracking\n"
        ".example.com\tTRUE\t/\tTRUE\t1993456000\tSID\tforeign\n",
        encoding="utf-8",
    )
    audit_noisy = inspect_cookie_file(noisy_file)
    assert audit_noisy.total_count == 3
    assert audit_noisy.essential_count == 1
    assert audit_noisy.extra_count == 2
    assert audit_noisy.foreign_domain_count == 1

    profile = get_yt_auth_profile_dir(tmp_path)
    profile.mkdir(parents=True)
    (profile / "Cookies").write_bytes(b"data")
    assert out.is_file()

    delete_auth_cookies(tmp_path)
    assert not out.exists()
    assert not profile.exists()


def test_video_playback_balance_cookie_guide_and_playlist_desc_autofetch(qtbot, tmp_path: Path) -> None:
    from src.ui.widgets.cookie_guide_dialog import CookieGuideDialog
    from src.ui.widgets.now_playing_panel import NowPlayingPanel

    # 1) NowPlayingPanel rebalances layout for video (13:7) vs audio (4:6)
    np_panel = NowPlayingPanel(theme="dark")
    qtbot.addWidget(np_panel)
    fake_mp4 = tmp_path / "clip.mp4"
    fake_mp4.write_bytes(b"mp4")
    fake_mp3 = tmp_path / "song.mp3"
    fake_mp3.write_bytes(b"mp3")
    t_vid = TrackInfo(video_id="v1", source_url="https://youtu.be/v1", title="Video", media_type="video")
    t_aud = TrackInfo(video_id="a1", source_url="https://youtu.be/a1", title="Audio", media_type="audio")

    np_panel.update_track(t_vid, fake_mp4)
    assert np_panel._root_layout.stretch(0) == 13
    assert np_panel._root_layout.stretch(1) == 7
    assert np_panel._stage_hint_label.isHidden() is True
    assert np_panel.stage_stack.currentIndex() == 1

    np_panel.update_track(t_aud, fake_mp3)
    assert np_panel._root_layout.stretch(0) == 4
    assert np_panel._root_layout.stretch(1) == 6
    assert np_panel._stage_hint_label.isHidden() is False
    assert np_panel.stage_stack.currentIndex() == 0
    np_panel.cleanup()

    # 2) CookieGuideDialog shows beginner 1-click & manual steps in EN and VI
    from PyQt6.QtWidgets import QLabel

    for lang, expected_phrase in (("en", "1-click"), ("vi", "1 chạm")):
        set_language(lang)
        dlg = CookieGuideDialog(theme="dark")
        qtbot.addWidget(dlg)
        text_blob = "\n".join(lbl.text() for lbl in dlg.findChildren(QLabel))
        assert expected_phrase in text_blob
        assert "Get cookies.txt LOCALLY" in text_blob
    set_language("en")

    # 3) Playlist preview automatically triggers description fetch for initial track without description
    panel = MediaPreviewPanel()
    qtbot.addWidget(panel)
    panel.set_config(AppConfig())
    panel.set_app_data_dir(tmp_path)
    p1 = TrackInfo(video_id="pl1", source_url="https://youtube.com/watch?v=pl1", title="One", duration_sec=100)
    p2 = TrackInfo(video_id="pl2", source_url="https://youtube.com/watch?v=pl2", title="Two", duration_sec=120)
    with patch.object(panel, "_load_thumbnail"), patch("src.ui.widgets.media_preview_panel.TrackDetailWorker") as mock_worker_cls:
        panel.set_tracks([p1, p2], mode="audio")
        assert panel._pending_detail_track is p1
        assert panel._detail_status_lbl is not None and panel._detail_status_lbl.isHidden() is False
        assert panel._detail_desc_lbl is not None and panel._detail_desc_lbl.isHidden() is True
        qtbot.wait(320)
        assert mock_worker_cls.call_count == 1
        assert mock_worker_cls.call_args.args[0] is p1
        assert mock_worker_cls.call_args.kwargs["app_data_dir"] == tmp_path
    panel.cleanup()


def test_run_metadata_subprocess_flat_playlist_flag(tmp_path: Path) -> None:
    from src.core.ytdlp_subprocess import run_metadata_subprocess

    captured_cmds: list[list[str]] = []

    class _FakeProc:
        stdout = json.dumps({"id": "abc", "title": "Song", "description": "Hello world"})
        stderr = ""
        returncode = 0

    def _fake_run(cmd, **_kwargs):
        captured_cmds.append(list(cmd))
        return _FakeProc()

    with patch("src.core.ytdlp_subprocess.subprocess.run", side_effect=_fake_run):
        info_full, _err, _warn = run_metadata_subprocess(
            tmp_path / "yt-dlp.exe",
            "https://www.youtube.com/watch?v=abc",
            AppConfig(),
            flat_playlist=False,
        )
        info_flat, _err2, _warn2 = run_metadata_subprocess(
            tmp_path / "yt-dlp.exe",
            "https://www.youtube.com/playlist?list=PL1",
            AppConfig(),
            flat_playlist=True,
        )

    assert info_full is not None and info_full["description"] == "Hello world"
    assert "--no-playlist" in captured_cmds[0]
    assert "--flat-playlist" not in captured_cmds[0]
    assert info_flat is not None
    assert "--flat-playlist" in captured_cmds[1]


def test_cookie_worker_survives_launcher_relaunch_exit(tmp_path: Path) -> None:
    from src.core.cookie_exporter import CookieExportWorker

    class _FakeExitedProc:
        def poll(self):
            return 0  # simulates Edge/Chrome launcher delegating to child process

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    closed_ws: list[str] = []
    results = []
    worker = CookieExportWorker(tmp_path, preferred_browser="chrome")
    worker.completed.connect(results.append)
    fake_cookies = [
        {"domain": ".youtube.com", "path": "/", "secure": True, "httpOnly": True, "expires": 1893456000, "name": "SAPISID", "value": "ok"}
    ]
    with (
        patch("src.core.cookie_exporter.find_chromium_browser", return_value=Path("msedge.exe")),
        patch("src.core.cookie_exporter.subprocess.Popen", return_value=_FakeExitedProc()),
        patch("src.core.cookie_exporter.fetch_cdp_ws_url", return_value="ws://127.0.0.1:9222/devtools/browser/test"),
        patch("src.core.cookie_exporter.cdp_get_cookies", return_value=fake_cookies),
        patch("src.core.cookie_exporter.cdp_close_browser", side_effect=lambda u, timeout=2.5: closed_ws.append(u) or True),
    ):
        worker.run()

    assert len(results) == 1
    assert results[0].ok is True
    assert results[0].cookie_count == 1
    assert closed_ws == ["ws://127.0.0.1:9222/devtools/browser/test"]


def test_settings_four_tabs_history_sort_and_preview_detail(qtbot, tmp_path: Path) -> None:
    for lang in ("en", "vi"):
        set_language(lang)
        cfg = AppConfig(language=lang, audio_format="m4a", filename_template="%(artist)s - %(title)s.%(ext)s")
        dlg = SettingsDialog(cfg, app_data_dir=tmp_path)
        qtbot.addWidget(dlg)
        assert dlg.tabs.count() == 4
        out = dlg.to_config()
        assert out.audio_format == "m4a"
        assert out.filename_template == "%(artist)s - %(title)s.%(ext)s"

    set_language("en")
    ht = HistoryTable()
    qtbot.addWidget(ht)
    from src.core.models import DownloadRecord

    r1 = DownloadRecord(
        video_id="v1", source_url="u1", title="Old Popular", artist="A", duration_sec=60,
        file_path="a.mp3", file_size_bytes=100, audio_format="mp3", bitrate_kbps=320,
        thumbnail_url=None, playlist_id=None, playlist_index=None, status="completed",
        error_message=None, download_count=1, play_count=20, created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00", last_played_at="2026-02-01T00:00:00+00:00", id=1,
    )
    r2 = DownloadRecord(
        video_id="v2", source_url="u2", title="New Huge", artist="B", duration_sec=60,
        file_path="b.mp3", file_size_bytes=9999, audio_format="mp3", bitrate_kbps=320,
        thumbnail_url=None, playlist_id=None, playlist_index=None, status="completed",
        error_message=None, download_count=1, play_count=1, created_at="2026-03-01T00:00:00+00:00",
        updated_at="2026-03-01T00:00:00+00:00", last_played_at="2026-03-01T00:00:00+00:00", id=2,
    )
    ht.set_records([r1, r2])
    ht.set_sort_mode("most_played")
    assert ht.table.item(0, 1).text() == "Old Popular"  # type: ignore[union-attr]
    ht.set_sort_mode("largest")
    assert ht.table.item(0, 1).text() == "New Huge"  # type: ignore[union-attr]

    panel = MediaPreviewPanel()
    qtbot.addWidget(panel)
    panel.set_config(AppConfig())
    t1 = TrackInfo(video_id="p1", source_url="https://youtube.com/watch?v=p1", title="First", duration_sec=100)
    t2 = TrackInfo(video_id="p2", source_url="https://youtube.com/watch?v=p2", title="Second", duration_sec=200, description="Full info")
    panel._detail_cache["p2"] = t2
    with patch.object(panel, "_load_thumbnail"):
        panel.set_tracks([t1, t2], mode="audio")
        panel._select_playlist_track(t2)
        assert panel._detail_title_lbl is not None
        assert panel._detail_title_lbl.text() == "Second"
        assert panel._detail_desc_lbl is not None
        assert panel._detail_desc_lbl.text() == "Full info"
    panel.cleanup()


def test_filename_template_and_downloader_opts(tmp_path: Path) -> None:
    track = TrackInfo(
        video_id="abc123",
        source_url="https://youtube.com/watch?v=abc123",
        title="My: Song?",
        artist="Singer",
        playlist_index=3,
        playlist_title="Favorites/2026",
    )
    assert render_filename_stem("%(artist)s - %(title)s.%(ext)s", track) == "Singer - My_ Song_"
    assert render_filename_stem("%(playlist_index)02d - %(title)s.%(ext)s", track) == "03 - My_ Song_"
    assert render_filename_stem("%(playlist_index)02d - %(title)s", TrackInfo(video_id="x", source_url="u", title="Solo")) == "Solo"

    assert "ext=m4a" in build_audio_format_selector("m4a")
    assert "acodec=opus" in build_audio_format_selector("opus")
    assert parse_sponsorblock_categories("music_offtopic, invalid, intro") == ["music_offtopic", "intro"]

    cfg = AppConfig(
        audio_format="m4a",
        download_rate_limit_kbps=512,
        proxy_url="http://127.0.0.1:8080",
        sponsorblock_enabled=True,
        download_loudnorm_enabled=True,
        playlist_create_subfolder=True,
    )
    worker = YtDlpWorker(track, cfg, tmp_path)
    opts = worker._build_audio_opts(tmp_path, tmp_path)
    assert opts["ratelimit"] == 512 * 1024
    assert opts["proxy"] == "http://127.0.0.1:8080"
    assert any(pp.get("key") == "SponsorBlock" for pp in opts["postprocessors"])
    assert "extractaudio" in opts["postprocessor_args"]
    target_dir = worker._resolve_target_output_dir(track)
    assert target_dir.parent == tmp_path.resolve()


def test_m3u8_roundtrip_and_maintenance_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "pl.db"
    run_migrations(db_path)
    pl_repo = PlaylistRepository(db_path)
    try:
        pl = pl_repo.create_playlist("Chill")
        song = tmp_path / "track1.mp3"
        song.write_bytes(b"1234")
        from src.core.local_library import build_local_media_item

        item = build_local_media_item(song)
        assert item is not None
        item.title = "Track One"
        item.artist = "Artist A"
        item.duration_sec = 185
        pl_repo.add_items(pl.id, [item])
        items = pl_repo.list_items(pl.id)

        m3u_path = tmp_path / "chill.m3u8"
        assert export_m3u8(m3u_path, items, relative_paths=True) == 1
        parsed = parse_m3u8(m3u_path)
        assert len(parsed) == 1
        assert parsed[0][0] == song.resolve()
        assert parsed[0][1] == "Track One"
        assert parsed[0][2] == "Artist A"
        assert parsed[0][3] == 185

        backup_path = tmp_path / "backup.json"
        cfg = AppConfig(audio_format="opus", download_rate_limit_kbps=1024)
        export_backup_json(backup_path, cfg, pl_repo)
        usage = compute_storage_usage(tmp_path, cfg)
        assert usage.db_bytes >= 0

        pl_repo.delete_playlist(pl.id)
        restored_cfg, pl_added, item_added = import_backup_json(backup_path, pl_repo)
        assert restored_cfg is not None
        assert restored_cfg.audio_format == "opus"
        assert pl_added == 1
        assert item_added == 1
    finally:
        pl_repo.close()
