from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal

from src.core.cache_service import CacheService
from src.core.models import AppConfig, DownloadStatus, DownloadTask, TrackInfo
from src.core.queue_manager import QueueManager
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.queue_panel import QueuePanel


class _StubWorker(QObject):
    progress = pyqtSignal(str, float, float, object)
    status_message = pyqtSignal(str, str)
    finished_track = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, track: TrackInfo) -> None:
        super().__init__()
        self.track = track
        self.cancel_requested = False

    def start(self) -> None:
        pass

    def request_cancel(self) -> None:
        self.cancel_requested = True

    def wait(self, _ms: int = 0) -> bool:
        return True


def test_repo_bulk_get_and_delete(tmp_path: Path) -> None:
    db = tmp_path / "app.db"
    run_migrations(db)
    repo = DownloadRepository(db)

    for i in range(1, 5):
        t = TrackInfo(video_id=f"b{i}", source_url=f"https://youtu.be/b{i}", title=f"Song {i}")
        repo.upsert_completed(t, tmp_path / f"b{i}.mp3", 100 * i, "mp3", 192)

    got = repo.get_by_video_ids(["b3", "b1", "missing"])
    assert [r.video_id for r in got] == ["b3", "b1"]

    deleted = repo.delete_many(["b1", "b2", "missing"])
    assert deleted == 2
    remaining = [r.video_id for r in repo.list_all()]
    assert set(remaining) == {"b3", "b4"}


def test_queue_manager_bulk_operations(qtbot, tmp_path: Path) -> None:
    db = tmp_path / "app.db"
    run_migrations(db)
    repo = DownloadRepository(db)
    cache = CacheService(repo)
    workers: dict[str, _StubWorker] = {}

    def factory(track: TrackInfo, _cfg: AppConfig, _out: Path, _force: bool) -> _StubWorker:
        w = _StubWorker(track)
        workers[track.video_id] = w
        return w

    queue = QueueManager(
        cache=cache,
        repo=repo,
        config_provider=lambda: AppConfig(max_concurrent_downloads=1),
        output_dir_provider=lambda: tmp_path,
        worker_factory=factory,
    )

    tracks = [TrackInfo(video_id=f"m{i}", source_url=f"https://youtu.be/m{i}", title=f"M{i}") for i in range(1, 5)]
    queue.enqueue_tracks(tracks, play_first=False)

    # Promote m3 and m4 ahead of m2 (preserving relative order m3, m4).
    assert queue.promote_many(["m3", "m4"]) == 2
    assert list(queue._pending) == ["m3", "m4", "m2"]

    # Cancel m1 (active) and m3 (pending).
    assert queue.cancel_many(["m1", "m3"]) == 2
    assert workers["m1"].cancel_requested is True
    assert queue._tasks["m3"].status == DownloadStatus.CANCELLED

    # Retry m3 -> back to PENDING.
    assert queue.retry_many(["m3"]) == 1
    assert queue._tasks["m3"].status == DownloadStatus.PENDING

    # Remove m2 and m4 completely.
    assert queue.remove_many(["m2", "m4"]) == 2
    remaining_ids = {t.track.video_id for t in queue.tasks}
    assert remaining_ids == {"m1", "m3"}


def test_queue_panel_and_history_table_bulk_selection(qtbot, tmp_path: Path) -> None:
    # QueuePanel checkbox select-all + bulk remove signal
    qp = QueuePanel(theme="dark")
    qtbot.addWidget(qp)
    tasks = [
        DownloadTask(
            track=TrackInfo(video_id=f"q{i}", source_url=f"https://youtu.be/q{i}", title=f"Q{i}"),
            status=DownloadStatus.PENDING,
        )
        for i in range(1, 4)
    ]
    qp.set_tasks(tasks)
    assert qp.bulk_cancel_button.isEnabled() is False

    qp.select_all_cb.setChecked(True)
    assert qp.get_target_video_ids() == ["q1", "q2", "q3"]
    assert qp.bulk_cancel_button.isEnabled() is True

    # Uncheck q2 individually; state persists across refresh.
    qp.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert qp.get_target_video_ids() == ["q1", "q3"]
    qp.set_tasks(tasks)
    assert qp.get_target_video_ids() == ["q1", "q3"]

    with qtbot.waitSignal(qp.bulk_remove_requested, timeout=1000) as blocker:
        qp.bulk_remove_button.click()
    assert blocker.args == [["q1", "q3"]]

    # HistoryTable checkbox select-all + bulk delete signal
    db = tmp_path / "app.db"
    run_migrations(db)
    repo = DownloadRepository(db)
    for i in range(1, 3):
        repo.upsert_completed(
            TrackInfo(video_id=f"h{i}", source_url=f"https://youtu.be/h{i}", title=f"H{i}"),
            tmp_path / f"h{i}.mp3",
            500,
            "mp3",
            192,
        )

    ht = HistoryTable(theme="dark")
    qtbot.addWidget(ht)
    ht.set_records(repo.list_all())
    assert ht.bulk_delete_button.isEnabled() is False

    ht.select_all_cb.setChecked(True)
    assert len(ht.get_target_video_ids()) == 2
    assert ht.bulk_delete_button.isEnabled() is True

    with qtbot.waitSignal(ht.bulk_delete_requested, timeout=1000) as h_blocker:
        ht.bulk_delete_button.click()
    assert set(h_blocker.args[0]) == {"h1", "h2"}
