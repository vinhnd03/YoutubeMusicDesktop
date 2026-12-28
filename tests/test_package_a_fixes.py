from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock

from PyQt6.QtCore import QObject, pyqtSignal

from src.core import downloader
from src.core.cache_service import CacheService
from src.core.downloader import DownloadResult, _apply_js_runtimes, detect_js_runtimes
from src.core.models import AppConfig, DownloadStatus, TrackInfo
from src.core.queue_manager import QueueManager
from src.database.connection import session
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations


class _StubWorker(QObject):
    progress = pyqtSignal(str, float, float, object)
    status_message = pyqtSignal(str, str)
    finished_track = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, track: TrackInfo, output_dir: Path, wait_result: bool = True) -> None:
        super().__init__()
        self.track = track
        self.output_dir = output_dir
        self.wait_result = wait_result
        self.cancel_requested = False
        self.wait_calls: list[int] = []

    def start(self) -> None:
        pass

    def request_cancel(self) -> None:
        self.cancel_requested = True

    def wait(self, ms: int = 0) -> bool:
        self.wait_calls.append(ms)
        return self.wait_result


def test_detect_and_apply_js_runtimes(monkeypatch) -> None:
    monkeypatch.setattr(downloader, "get_deno_path", lambda: None)
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: r"C:\Program Files\nodejs\node.exe" if name == "node" else None,
    )
    runtimes = detect_js_runtimes()
    assert runtimes == {"node": {"path": r"C:\Program Files\nodejs\node.exe"}}

    opts: dict = {}
    _apply_js_runtimes(opts)
    assert opts["js_runtimes"] == runtimes

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    opts_empty: dict = {}
    _apply_js_runtimes(opts_empty)
    assert "js_runtimes" not in opts_empty


def test_ytdlp_worker_uses_same_volume_temp_dir_and_move(monkeypatch, tmp_path: Path) -> None:
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()
    captured_dirs: list[Path] = []
    captured_opts: list[dict] = []

    class _FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured_opts.append(opts)
            self._outtmpl = Path(opts["outtmpl"]).parent
            captured_dirs.append(self._outtmpl)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url: str, download: bool = True):
            assert download is True
            out_file = self._outtmpl / "vid1.mp3"
            out_file.write_bytes(b"FAKE_MP3")
            return {"id": "vid1", "title": "Test Song", "uploader": "Tester", "duration": 60}

    fake_yt_dlp = MagicMock()
    fake_yt_dlp.YoutubeDL = _FakeYDL
    monkeypatch.setitem(__import__("sys").modules, "yt_dlp", fake_yt_dlp)
    monkeypatch.setattr(downloader, "get_ffmpeg_dir", lambda _custom="": tmp_path)
    monkeypatch.setattr(downloader, "get_deno_path", lambda: None)
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\node.exe" if name == "node" else None)

    track = TrackInfo(video_id="vid1", source_url="https://youtu.be/vid1", title="Test Song")
    cfg = AppConfig(embed_thumbnail=False, write_metadata=False)
    worker = downloader.YtDlpWorker(track=track, config=cfg, output_dir=dl_dir)

    results: list[DownloadResult] = []
    errors: list[tuple[str, str]] = []
    worker.finished_track.connect(results.append)
    worker.failed.connect(lambda vid, msg: errors.append((vid, msg)))
    worker.run()

    assert errors == []
    assert len(results) == 1
    assert captured_dirs[0].parent == dl_dir.resolve()
    assert not captured_dirs[0].exists()
    assert results[0].final_path.is_file()
    assert results[0].final_path.read_bytes() == b"FAKE_MP3"
    assert captured_opts[0]["js_runtimes"] == {"node": {"path": r"C:\node.exe"}}


def test_cancel_ignores_late_finish_and_failure(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    workers: dict[str, _StubWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> _StubWorker:
        w = _StubWorker(track, out_dir)
        workers[track.video_id] = w
        return w

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(max_concurrent_downloads=1),
        output_dir_provider=lambda: dl_dir,
        worker_factory=factory,
    )
    played: list[str] = []
    errors: list[str] = []
    queue.track_ready_to_play.connect(lambda t, _p: played.append(t.video_id))
    queue.error_occurred.connect(errors.append)

    track = TrackInfo(video_id="c1", source_url="https://youtu.be/c1", title="Cancel Me")
    queue.enqueue_tracks([track], play_first=True)
    queue.cancel("c1")
    assert queue.tasks[0].status == DownloadStatus.CANCELLED
    assert workers["c1"].cancel_requested is True

    final_file = dl_dir / "c1.mp3"
    final_file.write_bytes(b"OLD")
    staged_file = dl_dir / ".c1.staged.mp3"
    staged_file.write_bytes(b"NEW")

    workers["c1"].finished_track.emit(
        DownloadResult(
            track=track,
            final_path=final_file,
            staged_path=staged_file,
            file_size_bytes=3,
            audio_format="mp3",
            bitrate_kbps=192,
        )
    )
    workers["c1"].failed.emit("c1", "late error")
    workers["c1"].finished.emit()
    qtbot.wait(20)

    assert not staged_file.exists()
    assert final_file.read_bytes() == b"OLD"
    assert repo.get_by_video_id("c1") is None
    assert played == []
    assert errors == []
    assert queue.tasks[0].status == DownloadStatus.CANCELLED
    repo.close()


def test_get_ready_tracks_filters_by_media_type(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    audio_file = dl_dir / "a1.mp3"
    video_file = dl_dir / "v1.mp4"
    audio_file.write_bytes(b"MP3")
    video_file.write_bytes(b"MP4")

    t_audio = TrackInfo(video_id="a1", source_url="https://youtu.be/a1", title="Audio", media_type="audio")
    t_video = TrackInfo(video_id="v1", source_url="https://youtu.be/v1", title="Video", media_type="video")
    repo.upsert_completed(t_audio, audio_file, 3, "mp3", 192, media_type="audio")
    repo.upsert_completed(t_video, video_file, 3, "mp4", 0, media_type="video")

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(),
        output_dir_provider=lambda: dl_dir,
    )
    queue.enqueue_tracks([t_audio, t_video], play_first=False)

    assert [t.video_id for t, _ in queue.get_ready_tracks()] == ["a1", "v1"]
    assert [t.video_id for t, _ in queue.get_ready_tracks(media_type="audio")] == ["a1"]
    assert [t.video_id for t, _ in queue.get_ready_tracks(media_type="video")] == ["v1"]
    repo.close()


def test_shutdown_cancels_all_before_waiting_and_detaches_stuck_worker(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    workers: dict[str, _StubWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> _StubWorker:
        w = _StubWorker(track, out_dir, wait_result=False)
        workers[track.video_id] = w
        return w

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(max_concurrent_downloads=2),
        output_dir_provider=lambda: dl_dir,
        worker_factory=factory,
    )
    queue.enqueue_tracks(
        [
            TrackInfo(video_id="s1", source_url="https://youtu.be/s1", title="One"),
            TrackInfo(video_id="s2", source_url="https://youtu.be/s2", title="Two"),
        ],
        play_first=False,
    )
    queue.shutdown(timeout_ms=500)

    assert workers["s1"].cancel_requested is True
    assert workers["s2"].cancel_requested is True
    assert len(queue._orphan_workers) == 2
    repo.close()


def test_repo_connection_reuse_wal_visibility_and_batch_cache_lookup(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)

    conn1 = repo._get_connection()
    conn2 = repo._get_connection()
    assert conn1 is conn2

    ok_file = tmp_path / "ok.mp3"
    ok_file.write_bytes(b"DATA")
    empty_file = tmp_path / "empty.mp3"
    empty_file.write_bytes(b"")
    missing_file = tmp_path / "gone.mp3"

    t_ok = TrackInfo(video_id="ok", source_url="https://youtu.be/ok", title="OK")
    t_empty = TrackInfo(video_id="empty", source_url="https://youtu.be/empty", title="Empty")
    t_gone = TrackInfo(video_id="gone", source_url="https://youtu.be/gone", title="Gone")
    t_new = TrackInfo(video_id="new", source_url="https://youtu.be/new", title="New")

    repo.upsert_completed(t_ok, ok_file, 4, "mp3", 192)
    repo.upsert_completed(t_empty, empty_file, 0, "mp3", 192)
    repo.upsert_completed(t_gone, missing_file, 10, "mp3", 192)

    # Verify external commit is immediately visible on cached connection.
    with session(db_path) as ext:
        ext.execute(
            "UPDATE downloads SET title = 'OK Updated' WHERE video_id = 'ok';"
        )
    assert repo.get_by_video_id("ok").title == "OK Updated"

    hits = cache.lookup_many([t_ok, t_empty, t_gone, t_new])
    assert list(hits.keys()) == ["ok"]
    assert repo.get_by_video_id("empty").status == "missing"
    assert repo.get_by_video_id("gone").status == "missing"

    repo.close()
    assert db_path.exists()
    # After close, a fresh connection is created on demand if reused.
    conn3 = repo._get_connection()
    assert conn3 is not conn1
    repo.close()
