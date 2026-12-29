from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.cache_service import CacheService
from src.core.downloader import (
    build_video_format_selector,
    build_video_postprocessors,
    format_video_quality_label,
    parse_subtitle_langs,
)
from src.core.models import AppConfig, TrackInfo
from src.core.queue_manager import QueueManager
from src.database.connection import session
from src.database.download_repo import DownloadRepository
from src.database.migrations import _MIGRATION_V1, SCHEMA_VERSION, run_migrations
from src.ui.widgets.settings_dialog import SettingsDialog
from src.ui.widgets.url_input_bar import UrlInputBar


class _CaptureWorker(QObject):
    progress = pyqtSignal(str, float, float, object)
    status_message = pyqtSignal(str, str)
    finished_track = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal(str)
    finished = pyqtSignal()

    def start(self) -> None:
        pass

    def request_cancel(self) -> None:
        pass

    def wait(self, _ms: int = 0) -> bool:
        return True


def test_app_config_video_defaults_validation_and_dirs(tmp_path: Path) -> None:
    cfg = AppConfig.from_dict(
        {
            "download_mode": "invalid",
            "video_format": "avi",
            "video_quality": "9999",
            "subtitle_langs": "  ",
            "video_download_dir": "",
        }
    )
    assert cfg.download_mode == "audio"
    assert cfg.video_format == "mp4"
    assert cfg.video_quality == "best"
    assert cfg.subtitle_langs == "vi,en"
    assert cfg.resolve_video_download_dir(tmp_path) == cfg.resolve_download_dir(tmp_path)

    custom_video_cfg = AppConfig(download_dir="music", video_download_dir="videos")
    assert custom_video_cfg.resolve_video_download_dir(tmp_path) == tmp_path / "videos"


def test_migration_v1_to_v2_preserves_rows_and_cache_checks_media_type(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with session(db_path) as conn:
        conn.executescript(_MIGRATION_V1)
        conn.execute("PRAGMA user_version = 1;")
        conn.execute(
            """
            INSERT INTO downloads (
                video_id, source_url, title, file_path, file_size_bytes,
                audio_format, bitrate_kbps, status, created_at, updated_at
            ) VALUES ('old1', 'https://youtu.be/old1', 'Old Song', ?, 123, 'mp3', 192, 'completed', '2026-01-01', '2026-01-01');
            """,
            (str(tmp_path / "old1.mp3"),),
        )
    (tmp_path / "old1.mp3").write_bytes(b"MP3")

    assert run_migrations(db_path) == SCHEMA_VERSION
    assert SCHEMA_VERSION >= 2
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)

    rec = repo.get_by_video_id("old1")
    assert rec is not None and rec.media_type == "audio"
    assert cache.lookup("old1", media_type="audio") is not None
    assert cache.lookup("old1", media_type="video") is None


def test_video_format_selector_and_postprocessors() -> None:
    assert "height<=720" in build_video_format_selector("mp4", "720")
    assert "ext=mp4" in build_video_format_selector("mp4", "best")
    assert "height<=1080" in build_video_format_selector("mkv", "1080")
    assert format_video_quality_label("mp4", "1080") == "MP4 · 1080p"
    assert format_video_quality_label("mkv", "best") == "MKV · Best"
    assert parse_subtitle_langs("vi, en ,ja") == ["vi", "en", "ja"]

    mp4_cfg = AppConfig(video_format="mp4", embed_subtitles=True, embed_video_thumbnail=True, embed_video_metadata=True)
    keys = [pp["key"] for pp in build_video_postprocessors(mp4_cfg)]
    assert keys == ["FFmpegEmbedSubtitle", "FFmpegMetadata", "EmbedThumbnail"]

    webm_cfg = AppConfig(video_format="webm", embed_subtitles=True, embed_video_thumbnail=True, embed_video_metadata=True)
    webm_keys = [pp["key"] for pp in build_video_postprocessors(webm_cfg)]
    assert webm_keys == ["FFmpegMetadata"]


def test_settings_dialog_and_url_bar_video_controls(qtbot) -> None:
    bar = UrlInputBar(theme="dark", mode="audio")
    qtbot.addWidget(bar)
    bar.set_video_summary("mkv", "720")
    assert bar.current_mode == "audio"

    with qtbot.waitSignal(bar.mode_changed, timeout=1000) as blocker:
        bar.mode_combo.setCurrentIndex(1)
    assert blocker.args == ["video"]
    assert "MKV · 720p" in bar.fetch_button.toolTip()

    cfg = AppConfig(
        download_mode="video",
        video_download_dir="D:\\Videos",
        video_format="mkv",
        video_quality="720",
        embed_subtitles=True,
        subtitle_langs="vi,en",
    )
    dialog = SettingsDialog(cfg)
    qtbot.addWidget(dialog)

    out = dialog.to_config()
    assert out.download_mode == "video"
    assert out.video_download_dir == "D:\\Videos"
    assert out.video_format == "mkv"
    assert out.video_quality == "720"
    assert out.embed_subtitles is True
    assert out.subtitle_langs == "vi,en"

    # Switching to WebM disables unsupported thumbnail & subtitle embedding.
    webm_idx = dialog.video_format_combo.findData("webm")
    dialog.video_format_combo.setCurrentIndex(webm_idx)
    assert dialog.embed_video_thumb_cb.isEnabled() is False
    assert dialog.embed_subs_cb.isEnabled() is False
    assert dialog.subtitle_langs_input.isEnabled() is False


def test_queue_manager_routes_video_to_video_output_dir(qtbot, tmp_path: Path) -> None:
    db = tmp_path / "app.db"
    run_migrations(db)
    repo = DownloadRepository(db)
    cache = CacheService(repo)
    music_dir = tmp_path / "music"
    video_dir = tmp_path / "videos"
    seen_dirs: dict[str, Path] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> _CaptureWorker:
        seen_dirs[track.video_id] = out_dir
        return _CaptureWorker()

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(max_concurrent_downloads=2),
        output_dir_provider=lambda: music_dir,
        video_output_dir_provider=lambda: video_dir,
        worker_factory=factory,
    )
    t_audio = TrackInfo(video_id="a1", source_url="https://youtu.be/a1", title="Audio", media_type="audio")
    t_video = TrackInfo(video_id="v1", source_url="https://youtu.be/v1", title="Video", media_type="video")
    queue.enqueue_tracks([t_audio, t_video], play_first=False)

    assert seen_dirs == {"a1": music_dir, "v1": video_dir}
