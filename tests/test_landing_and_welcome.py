from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.core.config_manager import ConfigManager
from src.core.downloader import (
    MetadataWorker,
    estimate_audio_size_bytes,
    estimate_video_size_bytes,
)
from src.core.models import AppConfig, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.ui.main_window import MainWindow
from src.ui.widgets.media_preview_panel import (
    MediaPreviewPanel,
    format_file_size,
    format_upload_date,
    format_view_count,
)
from src.ui.widgets.url_input_bar import UrlInputBar, is_youtube_url
from src.ui.widgets.welcome_overlay import WelcomeOverlay


def test_size_and_format_helpers() -> None:
    assert estimate_audio_size_bytes(200, 192) == 4_800_000
    assert estimate_audio_size_bytes(0, 192) is None
    assert estimate_audio_size_bytes(200, 0) is None

    info = {
        "duration": 100,
        "formats": [
            {"ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 20_000_000},
            {"ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 2160, "filesize": 80_000_000},
            {"ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize_approx": 1_600_000},
        ],
    }
    est_1080, res_1080 = estimate_video_size_bytes(info, "mp4", "1080")
    assert est_1080 == 21_600_000
    assert res_1080 == "1080p"

    est_best, res_best = estimate_video_size_bytes(info, "mp4", "best")
    assert est_best == 81_600_000
    assert res_best == "4K (2160p)"

    # tbr fallback when filesize is missing
    info_tbr = {
        "duration": 10,
        "formats": [
            {"ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "height": 720, "tbr": 800},
        ],
    }
    est_tbr, res_tbr = estimate_video_size_bytes(info_tbr, "mp4", "720")
    assert est_tbr == 1_000_000
    assert res_tbr == "720p"

    assert format_file_size(512_000) == "~500 KB"
    assert format_file_size(5 * 1024 * 1024) == "~5.0 MB"
    assert format_file_size(None) == "Đang tính..."
    assert format_view_count(1_500_000) == "1.5M lượt xem"
    assert format_view_count(24_300) == "24.3K lượt xem"
    assert format_upload_date("20250318") == "18/03/2025"


def test_metadata_worker_populates_extended_preview_fields(monkeypatch) -> None:
    class _FakeYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "_FakeYDL":
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            return {
                "id": "abc123",
                "title": "Sample Song",
                "uploader": "Sample Artist",
                "duration": 180,
                "view_count": 250000,
                "upload_date": "20241201",
                "description": "Line 1\nLine 2",
                "thumbnail": "https://i.ytimg.com/vi/abc123/hqdefault.jpg",
                "formats": [
                    {"ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 30_000_000},
                    {"ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize": 2_800_000},
                ],
            }

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=_FakeYDL))

    worker = MetadataWorker("https://youtu.be/abc123", AppConfig(bitrate_kbps=192))
    results: list[list[TrackInfo]] = []
    worker.metadata_ready.connect(results.append)
    worker.run()

    assert len(results) == 1
    track = results[0][0]
    assert track.description == "Line 1\nLine 2"
    assert track.view_count == 250000
    assert track.upload_date == "20241201"
    assert track.estimated_audio_bytes == estimate_audio_size_bytes(180, 192)
    assert track.estimated_video_bytes == 32_800_000
    assert track.resolution_label == "1080p"


def test_is_youtube_url_and_auto_submit_on_paste(qtbot) -> None:
    assert is_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is True
    assert is_youtube_url("https://youtu.be/dQw4w9WgXcQ") is True
    assert is_youtube_url("https://music.youtube.com/watch?v=dQw4w9WgXcQ") is True
    assert is_youtube_url("https://www.youtube.com/playlist?list=PL12345") is True
    assert is_youtube_url("https://example.com/not-youtube") is False
    assert is_youtube_url("not a url") is False

    bar = UrlInputBar(theme="dark", mode="audio")
    bar.set_auto_submit_on_paste(True)
    qtbot.addWidget(bar)
    submitted: list[str] = []
    bar.url_submitted.connect(submitted.append)

    # Short typing should not auto-submit
    bar.url_input.setText("https://")
    qtbot.wait(500)
    assert submitted == []

    # Pasting a full valid YouTube URL triggers debounced submit once
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    bar.url_input.setText(url)
    qtbot.waitUntil(lambda: len(submitted) == 1, timeout=1500)
    assert submitted == [url]


def test_welcome_overlay_paint_and_skip(qtbot) -> None:
    overlay = WelcomeOverlay(theme="dark", duration_sec=2.0)
    overlay.resize(820, 520)
    qtbot.addWidget(overlay)

    finished_flags: list[bool] = []
    overlay.finished.connect(lambda: finished_flags.append(True))

    overlay.start()
    assert overlay.is_active is True
    assert overlay.isVisible() is True
    qtbot.wait(40)
    pix = overlay.grab()
    assert not pix.isNull()

    # Theme switch works live
    overlay.set_theme("light")
    assert not overlay.grab().isNull()

    # Skip fades out quickly and stops timer
    overlay.skip()
    qtbot.waitUntil(lambda: len(finished_flags) == 1, timeout=1200)
    assert overlay.is_active is False
    assert overlay.isHidden() is True
    assert overlay._timer.isActive() is False


def test_media_preview_panel_states(qtbot) -> None:
    panel = MediaPreviewPanel(theme="dark", mode="audio")
    panel.resize(900, 500)
    panel.set_config(AppConfig(bitrate_kbps=320))
    qtbot.addWidget(panel)
    panel.show()

    assert panel.current_state == "empty"

    panel.set_loading("https://youtu.be/abc123")
    assert panel.current_state == "loading"

    panel.set_error("Lỗi test", "https://youtu.be/abc123")
    assert panel.current_state == "error"

    single = TrackInfo(
        video_id="abc123",
        source_url="https://youtu.be/abc123",
        title="Test Song",
        artist="Test Artist",
        duration_sec=120,
        description="Mô tả bài hát test",
        view_count=12345,
        upload_date="20250115",
        estimated_audio_bytes=4_800_000,
        estimated_video_bytes=25_000_000,
        resolution_label="1080p",
    )
    panel.set_tracks([single], mode="audio")
    assert panel.current_state == "single"
    panel.set_mode("video")
    assert panel.current_state == "single"

    # Playlist mode
    pl_tracks = [
        TrackInfo("v1", "https://youtu.be/v1", "Track 1", "Artist A", 120, playlist_title="My PL"),
        TrackInfo("v2", "https://youtu.be/v2", "Track 2", "Artist B", 180, playlist_title="My PL"),
    ]
    panel.set_tracks(pl_tracks, mode="audio")
    assert panel.current_state == "playlist"
    panel.cleanup()


def test_mainwindow_landing_transition_and_preview_flow(qtbot, tmp_path: Path) -> None:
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
    win.show()

    # Starts on clean Google-style landing page with PlayerBar hidden
    assert win.view_mode == "landing"
    assert win._hero_header.isVisible() is True
    assert win._landing_nav_row.isVisible() is True
    assert win._results_container.isHidden() is True
    assert win._player_bar.isHidden() is True
    assert win._url_bar.home_button.isHidden() is True

    # Receiving metadata transitions to Preview card WITHOUT auto-enqueueing
    track = TrackInfo(
        video_id="prev1",
        source_url="https://youtu.be/prev1",
        title="Preview Track",
        artist="Artist",
        duration_sec=180,
        estimated_audio_bytes=4_320_000,
    )
    win._on_metadata_ready([track])
    qtbot.waitUntil(lambda: win._transition_group is None, timeout=1500)
    assert win.view_mode == "results"
    assert win._tabs.currentWidget() is win._preview_panel
    assert win._preview_panel.current_state == "single"
    assert win._url_bar.home_button.isVisible() is True
    assert win._top_spacer.height() == 0
    assert win._queue.get_ready_tracks() == []

    # Returning home animates back to centered landing state
    win._transition_to_landing(animate=True)
    qtbot.waitUntil(lambda: win._transition_group is None, timeout=1500)
    assert win.view_mode == "landing"
    assert win._top_spacer.height() > 0
    assert win._url_bar.home_button.isHidden() is True
    assert win._results_container.isHidden() is True
