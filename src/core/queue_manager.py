from __future__ import annotations

import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.cache_service import CacheService
from src.core.downloader import DownloadResult, YtDlpWorker
from src.core.models import AppConfig, DownloadStatus, DownloadTask, TrackInfo
from src.database.download_repo import DownloadRepository

logger = logging.getLogger("yt_music.queue")

WorkerFactory = Callable[[TrackInfo, AppConfig, Path, bool], YtDlpWorker]


class QueueManager(QObject):
    """FIFO Prefetch Queue orchestrating Smart Caching and background downloads."""

    queue_changed = pyqtSignal(list)  # list[DownloadTask]
    track_ready_to_play = pyqtSignal(object, str)  # TrackInfo, file_path
    task_progress = pyqtSignal(str, float, float, object)  # video_id, percent, speed, eta
    task_status_message = pyqtSignal(str, str)  # video_id, message
    history_updated = pyqtSignal()
    error_occurred = pyqtSignal(str)
    batch_completed = pyqtSignal(int, int)  # succeeded_count, failed_count
    playlist_download_completed = pyqtSignal(str, str, list)  # playlist_id, playlist_title, list[file_paths]

    def __init__(
        self,
        cache: CacheService,
        repo: DownloadRepository,
        config_provider: Callable[[], AppConfig],
        output_dir_provider: Callable[[], Path],
        video_output_dir_provider: Optional[Callable[[], Path]] = None,
        release_file_callback: Optional[Callable[[Path], bool]] = None,
        worker_factory: Optional[WorkerFactory] = None,
        app_data_dir: Optional[Path] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.cache = cache
        self.repo = repo
        self._get_config = config_provider
        self._get_output_dir = output_dir_provider
        self._get_video_output_dir = video_output_dir_provider or output_dir_provider
        self._release_file = release_file_callback
        self._worker_factory = worker_factory or self._default_worker_factory
        self._app_data_dir = Path(app_data_dir) if app_data_dir is not None else None

        self._tasks: dict[str, DownloadTask] = {}
        self._order: list[str] = []
        self._pending: deque[str] = deque()
        self._active_workers: dict[str, YtDlpWorker] = {}
        self._cancelled_ids: set[str] = set()
        self._orphan_workers: list[YtDlpWorker] = []
        self._is_shutting_down = False
        self._batch_ok = 0
        self._batch_fail = 0
        self._playlist_files: dict[str, tuple[str, list[str]]] = {}

    def _default_worker_factory(
        self,
        track: TrackInfo,
        config: AppConfig,
        output_dir: Path,
        force_redownload: bool,
    ) -> YtDlpWorker:
        return YtDlpWorker(
            track=track,
            config=config,
            output_dir=output_dir,
            force_redownload=force_redownload,
            app_data_dir=self._app_data_dir,
        )

    @property
    def tasks(self) -> list[DownloadTask]:
        return [self._tasks[vid] for vid in self._order if vid in self._tasks]

    def get_ready_tracks(self, media_type: Optional[str] = None) -> list[tuple[TrackInfo, str]]:
        ready: list[tuple[TrackInfo, str]] = []
        for task in self.tasks:
            if task.status not in (DownloadStatus.COMPLETED, DownloadStatus.CACHED) or not task.file_path:
                continue
            if media_type is not None and task.track.media_type != media_type:
                continue
            ready.append((task.track, task.file_path))
        return ready

    def enqueue_tracks(
        self,
        tracks: list[TrackInfo],
        play_first: bool = True,
        force_redownload: bool = False,
    ) -> None:
        """Enqueue one or more tracks, fulfilling cache hits immediately in a batch."""
        first_auto_play_assigned = not play_first
        cache_hits = {} if force_redownload else self.cache.lookup_many(tracks)

        for track in tracks:
            vid = track.video_id
            auto_play = not first_auto_play_assigned
            if auto_play:
                first_auto_play_assigned = True

            if not force_redownload:
                hit = cache_hits.get(vid)
                if hit is not None:
                    self._cancelled_ids.discard(vid)
                    self._register_cached_task(track, hit.path, auto_play=auto_play)
                    continue

            if vid in self._active_workers:
                if auto_play and vid in self._tasks and vid not in self._cancelled_ids:
                    self._tasks[vid].auto_play_when_ready = True
                continue

            if vid in self._pending:
                if force_redownload and vid in self._tasks:
                    self._tasks[vid].force_redownload = True
                if auto_play:
                    self.promote_to_front(vid, auto_play=True)
                continue

            self._cancelled_ids.discard(vid)
            task = DownloadTask(
                track=track,
                status=DownloadStatus.PENDING,
                force_redownload=force_redownload,
                auto_play_when_ready=auto_play,
            )
            self._upsert_task(task)
            if auto_play:
                self._pending.appendleft(vid)
            else:
                self._pending.append(vid)

        self._emit_queue()
        self._pump()

    def _register_cached_task(self, track: TrackInfo, path: Path, auto_play: bool) -> None:
        task = DownloadTask(
            track=track,
            status=DownloadStatus.CACHED,
            progress_percent=100.0,
            file_path=str(path),
            auto_play_when_ready=auto_play,
        )
        self._upsert_task(task)
        if auto_play:
            self.repo.record_play(track.video_id, media_type=track.media_type)
            self.history_updated.emit()
            self.track_ready_to_play.emit(track, str(path))

    def _upsert_task(self, task: DownloadTask) -> None:
        vid = task.track.video_id
        self._tasks[vid] = task
        if vid not in self._order:
            self._order.append(vid)

    def promote_to_front(self, video_id: str, auto_play: bool = False) -> None:
        if video_id not in self._pending:
            return
        self._pending.remove(video_id)
        self._pending.appendleft(video_id)
        if auto_play and video_id in self._tasks:
            self._tasks[video_id].auto_play_when_ready = True
        self._emit_queue()

    def cancel(self, video_id: str) -> None:
        if video_id in self._pending:
            self._pending.remove(video_id)
            if video_id in self._tasks:
                self._tasks[video_id].status = DownloadStatus.CANCELLED
            self._emit_queue()
            return

        worker = self._active_workers.get(video_id)
        if worker is not None:
            self._cancelled_ids.add(video_id)
            task = self._tasks.get(video_id)
            if task is not None:
                task.status = DownloadStatus.CANCELLED
                task.speed_bps = 0.0
            worker.request_cancel()
            self._emit_queue()

    def cancel_all(self) -> int:
        """Stop all active downloads and cancel every pending item in the queue."""
        stopped = len(self._pending) + len(self._active_workers)
        while self._pending:
            vid = self._pending.popleft()
            task = self._tasks.get(vid)
            if task is not None:
                task.status = DownloadStatus.CANCELLED
                task.speed_bps = 0.0

        for vid, worker in list(self._active_workers.items()):
            self._cancelled_ids.add(vid)
            worker.request_cancel()
            task = self._tasks.get(vid)
            if task is not None:
                task.status = DownloadStatus.CANCELLED
                task.speed_bps = 0.0

        self._emit_queue()
        return stopped

    def retry(self, video_id: str, auto_play: bool = False) -> None:
        task = self._tasks.get(video_id)
        if task is None:
            return
        if video_id in self._active_workers or video_id in self._pending:
            return
        self._cancelled_ids.discard(video_id)
        task.status = DownloadStatus.PENDING
        task.progress_percent = 0.0
        task.speed_bps = 0.0
        task.eta_sec = None
        task.error_message = None
        task.auto_play_when_ready = auto_play
        self._pending.appendleft(video_id)
        self._emit_queue()
        self._pump()

    def clear_finished(self) -> None:
        removable = [
            vid
            for vid in self._order
            if vid not in self._active_workers
            and vid not in self._pending
            and self._tasks[vid].status
            in (DownloadStatus.COMPLETED, DownloadStatus.CACHED, DownloadStatus.CANCELLED, DownloadStatus.FAILED)
        ]
        for vid in removable:
            self._order.remove(vid)
            self._tasks.pop(vid, None)
        self._emit_queue()

    def remove_from_queue(self, video_id: str) -> None:
        if video_id in self._active_workers:
            self.cancel(video_id)
            return
        if video_id in self._pending:
            self._pending.remove(video_id)
        if video_id in self._tasks:
            self._order.remove(video_id)
            self._tasks.pop(video_id, None)
        self._emit_queue()

    def promote_many(self, video_ids: list[str]) -> int:
        """Move selected pending items to the front while preserving their relative order."""
        target_set = set(video_ids)
        selected = [vid for vid in self._order if vid in target_set and vid in self._pending]
        if not selected:
            return 0
        for vid in reversed(selected):
            self._pending.remove(vid)
            self._pending.appendleft(vid)
        self._emit_queue()
        return len(selected)

    def cancel_many(self, video_ids: list[str]) -> int:
        """Cancel all selected pending or active downloads in one batch."""
        affected = 0
        for vid in dict.fromkeys(video_ids):
            if vid in self._pending:
                self._pending.remove(vid)
                task = self._tasks.get(vid)
                if task is not None:
                    task.status = DownloadStatus.CANCELLED
                    task.speed_bps = 0.0
                affected += 1
            elif vid in self._active_workers:
                self._cancelled_ids.add(vid)
                self._active_workers[vid].request_cancel()
                task = self._tasks.get(vid)
                if task is not None:
                    task.status = DownloadStatus.CANCELLED
                    task.speed_bps = 0.0
                affected += 1
        if affected:
            self._emit_queue()
        return affected

    def retry_many(self, video_ids: list[str]) -> int:
        """Re-enqueue failed or cancelled items in one batch."""
        requeued = 0
        for vid in dict.fromkeys(video_ids):
            task = self._tasks.get(vid)
            if task is None or vid in self._active_workers or vid in self._pending:
                continue
            if task.status not in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
                continue
            self._cancelled_ids.discard(vid)
            task.status = DownloadStatus.PENDING
            task.progress_percent = 0.0
            task.speed_bps = 0.0
            task.eta_sec = None
            task.error_message = None
            task.auto_play_when_ready = False
            self._pending.append(vid)
            requeued += 1
        if requeued:
            self._emit_queue()
            self._pump()
        return requeued

    def remove_many(self, video_ids: list[str]) -> int:
        """Remove selected items from queue (cancelling any active ones first)."""
        removed = 0
        for vid in dict.fromkeys(video_ids):
            worker = self._active_workers.get(vid)
            if worker is not None:
                self._cancelled_ids.add(vid)
                worker.request_cancel()
            if vid in self._pending:
                self._pending.remove(vid)
            if vid in self._tasks:
                self._tasks.pop(vid, None)
                if vid in self._order:
                    self._order.remove(vid)
                removed += 1
        if removed:
            self._emit_queue()
        return removed

    def shutdown(self, timeout_ms: int = 3000) -> None:
        """Stop all pending/active workers cleanly before exiting the application."""
        self._is_shutting_down = True
        self._pending.clear()
        workers = list(self._active_workers.values())
        for worker in workers:
            worker.request_cancel()

        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        for worker in workers:
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if not worker.wait(remaining_ms):
                logger.warning("Download worker did not exit within shutdown timeout; detaching.")
                # Keep a reference so Python does not destroy a still-running QThread during teardown.
                self._orphan_workers.append(worker)
        self._active_workers.clear()

    def _pump(self) -> None:
        if self._is_shutting_down:
            return
        config = self._get_config()
        limit = max(1, config.max_concurrent_downloads)
        output_dir = self._get_output_dir()
        video_output_dir = self._get_video_output_dir()

        while len(self._active_workers) < limit and self._pending:
            vid = self._pending.popleft()
            task = self._tasks.get(vid)
            if task is None:
                continue
            task.status = DownloadStatus.DOWNLOADING
            task.progress_percent = 0.0
            task.error_message = None

            target_dir = video_output_dir if task.track.media_type == "video" else output_dir
            worker = self._worker_factory(task.track, config, target_dir, task.force_redownload)
            self._active_workers[vid] = worker

            worker.progress.connect(self._on_worker_progress)
            worker.status_message.connect(self.task_status_message.emit)
            worker.finished_track.connect(self._on_worker_finished)
            worker.failed.connect(self._on_worker_failed)
            worker.cancelled.connect(self._on_worker_cancelled)
            worker.finished.connect(lambda v=vid, w=worker: self._cleanup_worker(v, w))
            worker.start()

        self._emit_queue()

    def _on_worker_progress(self, video_id: str, percent: float, speed_bps: float, eta_sec: object) -> None:
        task = self._tasks.get(video_id)
        if task is not None:
            task.progress_percent = percent
            task.speed_bps = speed_bps
            task.eta_sec = eta_sec if isinstance(eta_sec, int) else None
        self.task_progress.emit(video_id, percent, speed_bps, eta_sec)

    def _on_worker_finished(self, result: DownloadResult) -> None:
        vid = result.track.video_id
        task = self._tasks.get(vid)
        final_path = result.final_path

        if self._is_shutting_down or vid in self._cancelled_ids or (
            task is not None and task.status == DownloadStatus.CANCELLED
        ):
            if result.staged_path is not None and result.staged_path.exists():
                try:
                    result.staged_path.unlink()
                except OSError:
                    pass
            logger.info("Ignoring finished result for cancelled track %s", vid)
            return

        try:
            if result.staged_path is not None and result.staged_path.is_file():
                # Release OS handle on main thread before overwriting on Windows.
                if self._release_file is not None:
                    self._release_file(final_path)
                os.replace(result.staged_path, final_path)
        except OSError as exc:
            logger.exception("Failed to replace file %s", final_path)
            if result.staged_path and result.staged_path.exists():
                try:
                    result.staged_path.unlink()
                except OSError:
                    pass
            self._on_worker_failed(vid, f"Không thể ghi đè file (có thể đang bị chương trình khác khóa): {exc}")
            return

        self.repo.upsert_completed(
            track=result.track,
            file_path=final_path,
            file_size_bytes=result.file_size_bytes,
            audio_format=result.audio_format,
            bitrate_kbps=result.bitrate_kbps,
            media_type=result.media_type,
            quality_label=result.quality_label,
        )

        if task is not None:
            task.track = result.track
            task.status = DownloadStatus.COMPLETED
            task.progress_percent = 100.0
            task.speed_bps = 0.0
            task.eta_sec = 0
            task.file_path = str(final_path)
            should_play = task.auto_play_when_ready
        else:
            should_play = False

        self._batch_ok += 1
        if result.media_type == "audio" and result.track.playlist_id:
            pl_id = result.track.playlist_id
            pl_title, paths = self._playlist_files.get(pl_id, (result.track.playlist_title or pl_id, []))
            if result.track.playlist_title:
                pl_title = result.track.playlist_title
            if str(final_path) not in paths:
                paths.append(str(final_path))
            self._playlist_files[pl_id] = (pl_title, paths)

        self.history_updated.emit()
        self._emit_queue()

        if should_play and not self._is_shutting_down:
            self.repo.record_play(vid, media_type=result.media_type)
            self.history_updated.emit()
            self.track_ready_to_play.emit(result.track, str(final_path))

    def _on_worker_failed(self, video_id: str, message: str) -> None:
        if self._is_shutting_down or video_id in self._cancelled_ids:
            self._on_worker_cancelled(video_id)
            return
        task = self._tasks.get(video_id)
        mtype = task.track.media_type if task is not None else None
        if task is not None:
            task.status = DownloadStatus.FAILED
            task.error_message = message
            task.speed_bps = 0.0
        self._batch_fail += 1
        self.repo.mark_status(video_id, "failed", message, media_type=mtype)
        self.error_occurred.emit(f"Tải thất bại ({video_id}): {message}")
        self._emit_queue()

    def _on_worker_cancelled(self, video_id: str) -> None:
        task = self._tasks.get(video_id)
        if task is not None:
            task.status = DownloadStatus.CANCELLED
            task.speed_bps = 0.0
        self._emit_queue()

    def _cleanup_worker(self, video_id: str, worker: YtDlpWorker) -> None:
        if self._active_workers.get(video_id) is worker:
            self._active_workers.pop(video_id, None)
            self._cancelled_ids.discard(video_id)
        worker.deleteLater()
        self._pump()
        if not self._active_workers and not self._pending and not self._is_shutting_down:
            if self._batch_ok > 0 or self._batch_fail > 0:
                ok, fail = self._batch_ok, self._batch_fail
                self._batch_ok = 0
                self._batch_fail = 0
                self.batch_completed.emit(ok, fail)
            if self._playlist_files:
                flushed = list(self._playlist_files.items())
                self._playlist_files.clear()
                for pl_id, (pl_title, paths) in flushed:
                    if paths:
                        self.playlist_download_completed.emit(pl_id, pl_title, paths)

    def _emit_queue(self) -> None:
        self.queue_changed.emit(self.tasks)
