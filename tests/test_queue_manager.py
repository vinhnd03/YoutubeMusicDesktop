from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.cache_service import CacheService
from src.core.downloader import DownloadResult
from src.core.models import AppConfig, DownloadStatus, TrackInfo
from src.core.queue_manager import QueueManager
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations


class FakeWorker(QObject):
    progress = pyqtSignal(str, float, float, object)
    status_message = pyqtSignal(str, str)
    finished_track = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, track: TrackInfo, output_dir: Path) -> None:
        super().__init__()
        self.track = track
        self.output_dir = output_dir
        self.started = False
        self.cancel_requested = False

    def start(self) -> None:
        self.started = True

    def request_cancel(self) -> None:
        self.cancel_requested = True

    def wait(self, _ms: int = 0) -> bool:
        return True

    def complete(self, staged: bool = False) -> None:
        final_path = self.output_dir / f"{self.track.video_id}.mp3"
        staged_path = None
        if staged:
            staged_path = self.output_dir / f".{self.track.video_id}.staged.mp3"
            staged_path.write_bytes(b"NEW_DATA")
        else:
            final_path.write_bytes(b"MP3_DATA")

        self.finished_track.emit(
            DownloadResult(
                track=self.track,
                final_path=final_path,
                staged_path=staged_path,
                file_size_bytes=8,
                audio_format="mp3",
                bitrate_kbps=192,
            )
        )
        self.finished.emit()


def test_prefetch_queue_plays_track1_while_downloading_track2(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    workers: dict[str, FakeWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> FakeWorker:
        w = FakeWorker(track, out_dir)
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
    queue.track_ready_to_play.connect(lambda t, _p: played.append(t.video_id))

    t1 = TrackInfo(video_id="t1", source_url="https://youtu.be/t1", title="One")
    t2 = TrackInfo(video_id="t2", source_url="https://youtu.be/t2", title="Two")
    queue.enqueue_tracks([t1, t2], play_first=True)

    # Track 1 starts immediately; Track 2 waits in queue.
    assert "t1" in workers and workers["t1"].started
    assert "t2" not in workers

    # Track 1 finishes -> auto-plays immediately AND Track 2 begins prefetching.
    workers["t1"].complete()
    qtbot.wait(20)
    assert played == ["t1"]
    assert "t2" in workers and workers["t2"].started

    # Track 2 finishes -> does NOT interrupt Track 1 playback.
    workers["t2"].complete()
    qtbot.wait(20)
    assert played == ["t1"]
    assert len(queue.get_ready_tracks()) == 2


def test_cache_hit_bypasses_worker_and_staged_overwrite_releases_file(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    existing = dl_dir / "cached1.mp3"
    existing.write_bytes(b"OLD_DATA")
    t_cached = TrackInfo(video_id="cached1", source_url="https://youtu.be/cached1", title="Cached")
    repo.upsert_completed(t_cached, existing, len(b"OLD_DATA"), "mp3", 128)

    released: list[Path] = []
    workers: dict[str, FakeWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> FakeWorker:
        w = FakeWorker(track, out_dir)
        workers[track.video_id] = w
        return w

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(bitrate_kbps=320),
        output_dir_provider=lambda: dl_dir,
        release_file_callback=lambda p: (released.append(p) or True),
        worker_factory=factory,
    )

    played: list[str] = []
    queue.track_ready_to_play.connect(lambda t, _p: played.append(t.video_id))

    # Cache hit skips worker completely.
    queue.enqueue_tracks([t_cached], play_first=True)
    assert played == ["cached1"]
    assert workers == {}
    assert queue.tasks[0].status == DownloadStatus.CACHED

    # Force redownload uses staged replacement and calls release_file_callback first.
    queue.enqueue_tracks([t_cached], play_first=False, force_redownload=True)
    assert "cached1" in workers
    workers["cached1"].complete(staged=True)
    qtbot.wait(20)
    assert released == [existing]
    assert existing.read_bytes() == b"NEW_DATA"


def test_cancel_all_stops_active_and_clears_pending(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cache = CacheService(repo)
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    workers: dict[str, FakeWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, out_dir: Path, _force: bool) -> FakeWorker:
        w = FakeWorker(track, out_dir)
        workers[track.video_id] = w
        return w

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(max_concurrent_downloads=1),
        output_dir_provider=lambda: dl_dir,
        worker_factory=factory,
    )

    tracks = [
        TrackInfo(video_id=f"q{i}", source_url=f"https://youtu.be/q{i}", title=f"Song {i}")
        for i in range(1, 4)
    ]
    queue.enqueue_tracks(tracks, play_first=False)

    assert "q1" in workers and workers["q1"].started
    assert "q2" not in workers

    stopped = queue.cancel_all()
    assert stopped == 3
    assert workers["q1"].cancel_requested is True
    assert all(t.status == DownloadStatus.CANCELLED for t in queue.tasks)

    # Emit cancellation + finished on active worker; pending tasks must NOT start.
    workers["q1"].cancelled.emit("q1")
    workers["q1"].finished.emit()
    qtbot.wait(20)
    assert list(workers.keys()) == ["q1"]
