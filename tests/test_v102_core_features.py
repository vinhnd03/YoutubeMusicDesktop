from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.core.clipboard_watcher import ClipboardWatcher, extract_youtube_url
from src.core.config_manager import ConfigManager
from src.core.eq_audio_engine import build_eq_filter_chain
from src.core.loudness_service import compute_gain_factor, parse_ebur128_summary
from src.core.lyrics_service import (
    active_lyric_index,
    clean_track_title,
    fetch_lrclib_lyrics,
    find_sidecar_lyrics,
    parse_lrc,
    parse_srt,
    parse_vtt,
)
from src.core.metadata_editor import EditableMetadata, read_editable_metadata, write_editable_metadata
from src.core.models import AppConfig, TrackInfo
from src.core.sleep_timer import SleepTimerController, format_sleep_remaining
from src.core.ytdlp_subprocess import parse_progress_line
from src.core.ytdlp_updater import (
    compute_sha256,
    is_version_newer,
    parse_sha256sums,
    parse_version_tuple,
    resolve_active_ytdlp_engine,
    update_ytdlp_binary,
)
from src.database.connection import session
from src.database.download_repo import DownloadRepository
from src.database.migrations import SCHEMA_VERSION, _MIGRATION_V1, _MIGRATION_V3, _apply_migration_v2, run_migrations
from src.database.playlist_repo import PlaylistRepository
from src.database.state_repo import LastPlaybackSession, StateRepository
from src.ui.main_window import MainWindow


def test_app_icon_contains_all_standard_windows_sizes() -> None:
    icon_path = Path("src/resources/app_icon.ico")
    assert icon_path.is_file()
    with Image.open(icon_path) as img:
        sizes = set(img.info.get("sizes", ()))
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)}.issubset(sizes)


def test_migration_v3_to_v4_and_state_repo_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v3.db"
    with session(db_path) as conn:
        conn.executescript(_MIGRATION_V1)
        _apply_migration_v2(conn)
        conn.executescript(_MIGRATION_V3)
        conn.execute("PRAGMA user_version = 3;")

    assert run_migrations(db_path) == SCHEMA_VERSION
    assert SCHEMA_VERSION == 4

    state = StateRepository(db_path)
    state.save_position("vid1", "C:/a.mp3", 45123, 180000)
    assert state.get_position("vid1") == 45123

    sess = LastPlaybackSession(
        track_key="vid1",
        file_path="C:/a.mp3",
        title="My Track",
        artist="Artist",
        position_ms=45123,
    )
    state.save_last_session(sess)
    loaded = state.get_last_session()
    assert loaded is not None and loaded.position_ms == 45123 and loaded.title == "My Track"

    state.save_loudness("c:\\a.mp3", 100.0, -16.5, -0.5)
    assert state.get_loudness("c:\\a.mp3", expected_mtime=100.0) is not None
    assert state.get_loudness("c:\\a.mp3", expected_mtime=250.0) is None
    state.clear_last_session()
    assert state.get_last_session() is None
    state.close()


def test_mainwindow_resume_session_clears_missing_file(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    state = StateRepository(db_path)
    state.save_last_session(
        LastPlaybackSession(track_key="gone", file_path=str(tmp_path / "missing.mp3"), title="Missing", position_ms=9000)
    )
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), resume_last_track=True)
    cfg_mgr.save(cfg)

    win = MainWindow(tmp_path, cfg_mgr, cfg, repo, show_welcome=False)
    qtbot.addWidget(win)
    assert win._player.current_track is None
    assert state.get_last_session() is None
    state.close()


def test_sleep_timer_controller_and_formatting(qtbot) -> None:
    assert format_sleep_remaining(0) == "00:00"
    assert format_sleep_remaining(75) == "01:15"
    assert format_sleep_remaining(3665) == "1:01:05"

    ctrl = SleepTimerController()
    assert ctrl.start_minutes(0) == 60  # clamped to min 1 min
    assert ctrl.start_minutes(9999) == 720 * 60  # clamped to max 720 min
    ctrl.cancel()
    assert ctrl.remaining_sec == 0

    expired: list[bool] = []
    ctrl.expired.connect(lambda: expired.append(True))
    ctrl.start_seconds(1)
    qtbot.waitUntil(lambda: len(expired) == 1, timeout=2000)
    assert ctrl.remaining_sec == 0


def test_metadata_editor_mp3_and_repo_sync(tmp_path: Path) -> None:
    # Minimal valid silent MP3 frame from mutagen test convention
    mp3_path = tmp_path / "song.mp3"
    # Build tiny valid MPEG1 Layer3 frame header + silence so mutagen ID3 saves cleanly.
    mp3_path.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)

    img = Image.new("RGB", (120, 80), color=(37, 99, 235))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    meta = EditableMetadata(
        title="Tiêu đề tiếng Việt",
        artist="Nghệ sĩ Mới",
        album="Album 2026",
        year="2026",
        genre="Ballad",
        cover_bytes=buf.getvalue(),
    )
    assert write_editable_metadata(mp3_path, meta, replace_cover=True) is True
    read_back = read_editable_metadata(mp3_path)
    assert read_back.title == "Tiêu đề tiếng Việt"
    assert read_back.artist == "Nghệ sĩ Mới"
    assert read_back.album == "Album 2026"
    assert read_back.year == "2026"
    assert read_back.genre == "Ballad"
    assert read_back.cover_bytes is not None

    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    dl_repo = DownloadRepository(db_path)
    pl_repo = PlaylistRepository(db_path)
    dl_repo.upsert_completed(TrackInfo("m1", "https://youtu.be/m1", "Old", "OldA"), mp3_path, 417, "mp3", 320)
    updated = dl_repo.update_metadata("m1", meta.title, meta.artist)
    assert updated is not None and updated.title == "Tiêu đề tiếng Việt"

    from src.core.local_library import build_local_media_item, normalize_local_path

    pl = pl_repo.create_playlist("Sync Test")
    pl_repo.add_items(pl.id, [build_local_media_item(mp3_path)])  # type: ignore[list-item]
    assert pl_repo.update_item_metadata_by_path(normalize_local_path(mp3_path), "Renamed", "New Artist") == 1
    assert pl_repo.list_items(pl.id)[0].title == "Renamed"
    dl_repo.close()
    pl_repo.close()


def test_clipboard_watcher_extract_dedup_and_suppress(qtbot) -> None:
    assert extract_youtube_url("Check https://youtu.be/dQw4w9WgXcQ! cool") == "https://youtu.be/dQw4w9WgXcQ"
    assert extract_youtube_url("https://example.com/nope") is None

    watcher = ClipboardWatcher(enabled=True)
    watcher.reset_last_seen()
    seen: list[str] = []
    watcher.youtube_url_detected.connect(seen.append)

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    watcher.handle_text(url)
    watcher.handle_text(url)  # duplicate ignored
    assert seen == [url]

    url2 = "https://youtu.be/abc12345678"
    watcher.suppress_url(url2)
    watcher.handle_text(url2)  # self-copy ignored
    assert seen == [url]

    watcher.set_enabled(False)
    watcher.handle_text("https://youtu.be/xyz98765432")
    assert seen == [url]


def test_loudness_and_eq_filter_chain() -> None:
    sample_stderr = """
    [Parsed_ebur128_0] Summary:
      Integrated loudness:
        I:         -18.5 LUFS
        Threshold: -28.6 LUFS
      True peak:
        Peak:       -1.2 dBFS
    """
    parsed = parse_ebur128_summary(sample_stderr)
    assert parsed == (-18.5, -1.2)
    assert parse_ebur128_summary("I: -70.0 LUFS") is None

    boost = compute_gain_factor(-20.0, -14.0)
    assert 1.9 < boost <= 2.0
    assert compute_gain_factor(-40.0, -14.0) == 2.0
    assert compute_gain_factor(5.0, -14.0) == 0.25

    chain = build_eq_filter_chain([6.0, 0.0, -2.0, 0.0, 3.0], playback_rate=2.25, gain_factor=1.2)
    assert "equalizer=f=60" in chain
    assert "equalizer=f=910" in chain
    assert "volume=1.2000" in chain
    assert "atempo=2.0" in chain
    assert "alimiter=limit=0.95" in chain


def test_lyrics_parsers_dedup_and_lrclib(tmp_path: Path) -> None:
    assert clean_track_title("My Song [Official MV] (Lyrics) 【HD】") == "My Song"

    lrc = parse_lrc("[00:10.50]First line\n[00:20.00]Second line\n")
    assert lrc.synced is True and len(lrc.lines) == 2
    assert active_lyric_index(lrc, 9000) == -1
    assert active_lyric_index(lrc, 11000) == 0
    assert active_lyric_index(lrc, 19600, offset_ms=500) == 1

    vtt = """WEBVTT

00:00:01.000 --> 00:00:02.000
<c>Hello</c>

00:00:02.000 --> 00:00:04.000
Hello world

00:00:04.000 --> 00:00:05.000
Hello world
"""
    vtt_doc = parse_vtt(vtt)
    assert vtt_doc.synced is True
    assert [line.text for line in vtt_doc.lines] == ["Hello world"]

    srt = "1\n00:00:05,250 --> 00:00:07,000\nLine A\n"
    srt_doc = parse_srt(srt)
    assert srt_doc.synced is True and srt_doc.lines[0].timestamp_ms == 5250

    media = tmp_path / "track.mp3"
    media.write_bytes(b"mp3")
    sidecar = tmp_path / "track.lrc"
    sidecar.write_text("[00:01.00]Hi", encoding="utf-8")
    assert find_sidecar_lyrics(media) == sidecar

    fake_payload = {"syncedLyrics": "[00:01.00]Synced line\n[00:05.00]Next"}
    with patch("src.core.lyrics_service._http_get_json", return_value=fake_payload):
        doc = fetch_lrclib_lyrics(TrackInfo("l1", "https://youtu.be/l1", "Track [MV]", "Artist", 120))
    assert doc is not None and doc.source == "lrclib" and doc.synced is True


def test_ytdlp_updater_versions_sha256_and_progress_parser(tmp_path: Path) -> None:
    assert parse_version_tuple("2026.12.12") == (2026, 12, 12)
    assert is_version_newer("2027.01.01", "2026.12.12") is True
    assert is_version_newer("2026.12.12", "2026.12.12") is False

    sample_bin = b"fake-ytdlp-binary"
    good_sha = hashlib.sha256(sample_bin).hexdigest()
    sums_text = f"{good_sha}  yt-dlp.exe\n"
    assert parse_sha256sums(sums_text, "yt-dlp.exe") == good_sha

    p = tmp_path / "f.bin"
    p.write_bytes(sample_bin)
    assert compute_sha256(p) == good_sha

    # Verify mismatch aborts safely without leaving a corrupted binary behind.
    fake_release = {
        "tag_name": "2099.01.01",
        "assets": [
            {"name": "yt-dlp.exe", "browser_download_url": "https://example.com/yt-dlp.exe"},
            {"name": "SHA2-256SUMS", "browser_download_url": "https://example.com/SHA2-256SUMS"},
        ],
    }

    class _FakeResp:
        def __init__(self, data: bytes) -> None:
            self._buf = io.BytesIO(data)

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _fake_urlopen(req, timeout=20):  # type: ignore[no-untyped-def]
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "releases/latest" in url:
            return _FakeResp(json.dumps(fake_release).encode("utf-8"))
        if "SHA2-256SUMS" in url:
            return _FakeResp(("0" * 64 + "  yt-dlp.exe\n").encode("utf-8"))
        return _FakeResp(sample_bin)

    with patch("src.core.ytdlp_updater.urllib.request.urlopen", side_effect=_fake_urlopen):
        res = update_ytdlp_binary(tmp_path)
    assert res.ok is False and "SHA-256 mismatch" in res.message
    assert not (tmp_path / "bin" / "yt-dlp.exe").exists()

    engine = resolve_active_ytdlp_engine(tmp_path, prefer_external=True)
    assert engine.executable_path is None

    parsed_prog = parse_progress_line("YTMUSIC_PROG| 50.0%|500|1000|NA|1024.0|10")
    assert parsed_prog == (50.0, 1024.0, 10)
