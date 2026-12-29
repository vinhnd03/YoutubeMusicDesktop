from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.core.downloader import MetadataWorker, _apply_browser_cookies, classify_metadata_error, classify_ytdlp_error
from src.core.models import AppConfig
from src.i18n import set_language
from src.ui.widgets.settings_dialog import SettingsDialog


def test_classify_metadata_error_cases() -> None:
    set_language("vi")
    try:
        msg_429_bot = classify_metadata_error(
            errors=[
                "ERROR: [youtube] IrOg6rQx9wI: Sign in to confirm you\u2019re not a bot. "
                "Use --cookies-from-browser or --cookies for the authentication. "
                "See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ"
            ],
            warnings=[
                "[youtube] IrOg6rQx9wI: Unable to download webpage: HTTP Error 429: Too Many Requests"
            ],
        )
        assert "429" in msg_429_bot
        assert "bot" in msg_429_bot
        assert "cookies.txt" in msg_429_bot

        msg_bot_only = classify_metadata_error(
            errors=["ERROR: [youtube] abc: Sign in to confirm you're not a bot."]
        )
        assert "bot" in msg_bot_only
        assert "429" not in msg_bot_only

        msg_429_only = classify_metadata_error(
            errors=[],
            warnings=["HTTP Error 429: Too Many Requests"],
        )
        assert "429" in msg_429_only
        assert "bot" not in msg_429_only

        msg_cookie_locked = classify_metadata_error(
            errors=["ERROR: Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271"]
        )
        assert "khóa" in msg_cookie_locked.lower()
        assert "cookies.txt" in msg_cookie_locked.lower()

        msg_dpapi = classify_metadata_error(
            errors=["ERROR: Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"]
        )
        assert "dpapi" in msg_dpapi.lower()
        assert "cookies.txt" in msg_dpapi.lower()

        msg_browser_missing = classify_metadata_error(
            errors=["could not find firefox cookies database in 'C:\\Users\\ADMIN\\AppData\\Roaming\\Mozilla\\Firefox'"]
        )
        assert "không tìm thấy dữ liệu cookie" in msg_browser_missing.lower()
        assert "cookies.txt" in msg_browser_missing.lower()

        msg_cookie_file_missing = classify_metadata_error(
            errors=["Không tìm thấy file cookie: C:\\tmp\\cookies.txt"]
        )
        assert "cookies.txt" in msg_cookie_file_missing.lower()

        msg_ejs = classify_metadata_error(
            errors=["ERROR: [youtube] x: Requested format is not available."],
            warnings=[
                "[youtube] [jsc] Remote component challenge solver script (node) was skipped.",
                "[youtube] x: Signature solving failed: Some (or all) formats may be missing.",
            ],
        )
        assert "yt-dlp-ejs" in msg_ejs
        assert "node/deno" in msg_ejs

        msg_private = classify_metadata_error(errors=["ERROR: [youtube] x: Private video"])
        assert "riêng tư" in msg_private.lower()

        msg_members = classify_metadata_error(errors=["ERROR: [youtube] x: Join this channel to get access"])
        assert "hội viên" in msg_members.lower()

        msg_removed = classify_metadata_error(errors=["ERROR: [youtube] x: Video unavailable"])
        assert "bị xóa" in msg_removed.lower() or "không còn khả dụng" in msg_removed.lower()

        msg_other = classify_metadata_error(
            errors=["\x1b[0;31mERROR:\x1b[0m [youtube] x: Something unusual happened. See https://example.com/wiki"]
        )
        assert "Something unusual happened." in msg_other
        assert "https://example.com/wiki" not in msg_other
        assert "\x1b" not in msg_other

        assert classify_metadata_error(errors=[], fallback="FALLBACK") == "FALLBACK"
    finally:
        set_language("en")

    # Verify English structured error classification flags cookie guide appropriately.
    en_dpapi = classify_ytdlp_error(errors=["ERROR: Failed to decrypt with DPAPI."])
    assert en_dpapi.needs_cookie_guide is True
    assert "dpapi" in en_dpapi.message.lower()
    assert "cookies.txt" in en_dpapi.message.lower()
    en_gone = classify_ytdlp_error(errors=["ERROR: Video unavailable"])
    assert en_gone.needs_cookie_guide is False


def test_metadata_worker_reports_captured_bot_check_when_info_is_none(monkeypatch, caplog) -> None:
    captured_opts: list[dict[str, Any]] = []

    class _FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            captured_opts.append(opts)
            self._logger = opts["logger"]

        def __enter__(self) -> "_FakeYDL":
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def extract_info(self, _url: str, download: bool = False) -> None:
            assert download is False
            self._logger.warning("[youtube] id1: Unable to download webpage: HTTP Error 429: Too Many Requests")
            self._logger.error(
                "ERROR: [youtube] id1: Sign in to confirm you\u2019re not a bot. "
                "See https://github.com/yt-dlp/yt-dlp/wiki/FAQ"
            )
            return None

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=_FakeYDL))

    worker = MetadataWorker("https://youtu.be/id1", AppConfig())
    errors: list[str] = []
    tracks: list[list] = []
    worker.error_occurred.connect(errors.append)
    worker.metadata_ready.connect(tracks.append)

    with caplog.at_level(logging.ERROR, logger="yt_music.downloader"):
        worker.run()

    assert tracks == []
    assert len(errors) == 1
    assert "429" in errors[0]
    assert "bot" in errors[0]
    assert captured_opts[0]["ignoreerrors"] is True
    assert captured_opts[0]["no_warnings"] is False
    assert any("HTTP Error 429" in rec.message for rec in caplog.records)


def test_metadata_worker_keeps_valid_playlist_entries_when_one_item_fails(monkeypatch) -> None:
    class _FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            self._logger = opts["logger"]

        def __enter__(self) -> "_FakeYDL":
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            self._logger.error("ERROR: [youtube] bad1: Private video")
            return {
                "id": "PL123",
                "entries": [
                    None,
                    {"id": "ok1", "title": "Valid Track", "uploader": "Artist"},
                ],
            }

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=_FakeYDL))

    worker = MetadataWorker("https://www.youtube.com/playlist?list=PL123", AppConfig())
    errors: list[str] = []
    tracks: list[list] = []
    worker.error_occurred.connect(errors.append)
    worker.metadata_ready.connect(tracks.append)
    worker.run()

    assert errors == []
    assert len(tracks) == 1
    assert [t.video_id for t in tracks[0]] == ["ok1"]


def test_metadata_worker_classifies_chained_dpapi_exception(monkeypatch) -> None:
    class _FakeYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "_FakeYDL":
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def extract_info(self, _url: str, download: bool = False) -> None:
            try:
                raise RuntimeError("Failed to decrypt with DPAPI")
            except RuntimeError as inner:
                raise RuntimeError("failed to load cookies") from inner

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=_FakeYDL))

    worker = MetadataWorker("https://youtu.be/id2", AppConfig(cookies_from_browser="edge"))
    errors: list[str] = []
    worker.error_occurred.connect(errors.append)
    worker.run()

    assert len(errors) == 1
    assert "dpapi" in errors[0].lower()
    assert "cookies.txt" in errors[0].lower()


def test_apply_cookies_prefers_cookies_file_and_settings_dialog_saves_it(qtbot, tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookies.txt"
    cookie_path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    opts: dict[str, Any] = {}
    _apply_browser_cookies(opts, AppConfig(cookies_from_browser="chrome", cookies_file=str(cookie_path)))
    assert opts == {"cookiefile": str(cookie_path)}

    with pytest.raises(FileNotFoundError, match="Không tìm thấy file cookie"):
        _apply_browser_cookies({}, AppConfig(cookies_file=str(tmp_path / "missing.txt")))

    dialog = SettingsDialog(AppConfig(cookies_from_browser="chrome", cookies_file=str(cookie_path)))
    qtbot.addWidget(dialog)
    assert dialog.to_config().cookies_file == str(cookie_path)


def test_detect_js_runtimes_includes_bundled_deno_without_path(monkeypatch, tmp_path: Path) -> None:
    from src.core import downloader

    bundled_deno = tmp_path / "deno.exe"
    bundled_deno.write_bytes(b"fake")
    monkeypatch.setattr(downloader, "get_deno_path", lambda: bundled_deno)
    monkeypatch.setattr(downloader.shutil, "which", lambda _name: None)

    runtimes = downloader.detect_js_runtimes()
    assert runtimes == {"deno": {"path": str(bundled_deno)}}
