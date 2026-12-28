from __future__ import annotations

from pathlib import Path

from src.core.cache_service import CacheService
from src.core.models import TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations


def _setup(tmp_path: Path) -> tuple[DownloadRepository, CacheService]:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    return repo, CacheService(repo)


def test_cache_miss_when_not_in_db(tmp_path: Path) -> None:
    _, cache = _setup(tmp_path)
    assert cache.lookup("missing_id") is None


def test_cache_hit_when_file_exists_and_nonempty(tmp_path: Path) -> None:
    repo, cache = _setup(tmp_path)
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"ID3DATA")

    track = TrackInfo(video_id="vid1", source_url="https://youtu.be/vid1", title="Song")
    repo.upsert_completed(track, audio, audio.stat().st_size, "mp3", 192)

    hit = cache.lookup("vid1")
    assert hit is not None
    assert hit.path == audio


def test_cache_marks_missing_when_deleted_externally(tmp_path: Path) -> None:
    repo, cache = _setup(tmp_path)
    audio = tmp_path / "deleted.mp3"
    track = TrackInfo(video_id="vid2", source_url="https://youtu.be/vid2", title="Gone")
    repo.upsert_completed(track, audio, 1234, "mp3", 192)

    assert cache.lookup("vid2") is None
    rec = repo.get_by_video_id("vid2")
    assert rec is not None and rec.status == "missing"


def test_cache_marks_missing_when_zero_bytes(tmp_path: Path) -> None:
    repo, cache = _setup(tmp_path)
    audio = tmp_path / "empty.mp3"
    audio.write_bytes(b"")
    track = TrackInfo(video_id="vid3", source_url="https://youtu.be/vid3", title="Empty")
    repo.upsert_completed(track, audio, 0, "mp3", 192)

    assert cache.lookup("vid3") is None
    rec = repo.get_by_video_id("vid3")
    assert rec is not None and rec.status == "missing"
