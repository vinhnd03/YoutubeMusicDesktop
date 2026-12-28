from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.core.models import TrackInfo
from src.database.connection import session
from src.database.download_repo import DownloadRepository
from src.database.migrations import SCHEMA_VERSION, run_migrations


def _sample_track(vid: str = "abc123", title: str = "Bài hát thử nghiệm") -> TrackInfo:
    return TrackInfo(
        video_id=vid,
        source_url=f"https://www.youtube.com/watch?v={vid}",
        title=title,
        artist="Kênh Nhạc Việt",
        duration_sec=210,
        thumbnail_url="https://example.com/thumb.jpg",
    )


def test_migrations_set_user_version_and_constraints(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    assert run_migrations(db_path) == SCHEMA_VERSION
    assert run_migrations(db_path) == SCHEMA_VERSION

    with pytest.raises(sqlite3.IntegrityError):
        with session(db_path) as conn:
            conn.execute(
                """
                INSERT INTO downloads (video_id, source_url, title, file_path, status, created_at, updated_at)
                VALUES ('bad', 'u', 't', 'p', 'invalid_status', '2026-01-01', '2026-01-01');
                """
            )


def test_crud_upsert_search_play_and_delete(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)

    track = _sample_track()
    first = repo.upsert_completed(track, tmp_path / "a.mp3", 1024, "mp3", 192)
    assert first.download_count == 1
    assert first.play_count == 0

    second = repo.upsert_completed(track, tmp_path / "a.mp3", 2048, "mp3", 320)
    assert second.download_count == 2
    assert second.bitrate_kbps == 320

    repo.record_play(track.video_id)
    after_play = repo.get_by_video_id(track.video_id)
    assert after_play is not None and after_play.play_count == 1 and after_play.last_played_at is not None

    assert len(repo.search("thử nghiệm")) == 1
    assert len(repo.search("không có")) == 0

    assert repo.delete_by_video_id(track.video_id) is True
    assert repo.get_by_video_id(track.video_id) is None
