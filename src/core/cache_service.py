from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from src.core.models import DownloadRecord, TrackInfo
from src.database.download_repo import DownloadRepository

logger = logging.getLogger("yt_music.cache")


@dataclass
class CacheHit:
    record: DownloadRecord
    path: Path


class CacheService:
    """Smart Cache checking SQLite video_id and physical file integrity."""

    def __init__(self, repo: DownloadRepository) -> None:
        self.repo = repo

    def _validate_record(self, record: DownloadRecord, media_type: Optional[str]) -> tuple[Optional[CacheHit], Optional[str]]:
        if record.status != "completed":
            return None, None
        if media_type is not None and record.media_type != media_type:
            return None, None

        path = Path(record.file_path)
        if not path.is_file():
            logger.info("Cache stale for %s: file missing (%s)", record.video_id, path)
            return None, "File not found on disk"

        try:
            size = path.stat().st_size
        except OSError:
            return None, "File unreadable on disk"

        if size <= 0:
            logger.info("Cache stale for %s: zero-byte file (%s)", record.video_id, path)
            return None, "File is empty (0 bytes)"

        return CacheHit(record=record, path=path), None

    def lookup(self, video_id: str, media_type: Optional[str] = None) -> Optional[CacheHit]:
        record = self.repo.get_by_video_id(video_id, media_type=media_type)
        if record is None:
            return None
        hit, stale_reason = self._validate_record(record, media_type)
        if stale_reason is not None:
            self.repo.mark_status(video_id, "missing", stale_reason, media_type=record.media_type)
        return hit

    def lookup_many(self, tracks: list[TrackInfo]) -> dict[str, CacheHit]:
        """Batch-check cache entries for multiple tracks keyed by (video_id, media_type)."""
        if not tracks:
            return {}
        pairs = [(t.video_id, t.media_type) for t in tracks]
        records_by_pair = self.repo.get_by_pairs(pairs)

        hits: dict[str, CacheHit] = {}
        stale_updates: list[tuple[str, str, Optional[str], str]] = []
        seen_stale: set[tuple[str, str]] = set()

        for track in tracks:
            key = (track.video_id, track.media_type)
            record = records_by_pair.get(key)
            if record is None:
                continue
            hit, stale_reason = self._validate_record(record, track.media_type)
            if hit is not None:
                hits[track.video_id] = hit
            elif stale_reason is not None and key not in seen_stale:
                seen_stale.add(key)
                stale_updates.append((track.video_id, "missing", stale_reason, record.media_type))

        if stale_updates:
            self.repo.mark_status_many(stale_updates)
        return hits
