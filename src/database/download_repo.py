from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from src.core.models import DownloadRecord, TrackInfo
from src.database.connection import connect

_SQLITE_IN_CHUNK_SIZE = 500


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_record(row: sqlite3.Row) -> DownloadRecord:
    keys = row.keys()
    return DownloadRecord(
        id=int(row["id"]),
        video_id=str(row["video_id"]),
        source_url=str(row["source_url"]),
        title=str(row["title"]),
        artist=str(row["artist"]),
        duration_sec=int(row["duration_sec"]),
        file_path=str(row["file_path"]),
        file_size_bytes=int(row["file_size_bytes"]),
        audio_format=str(row["audio_format"]),
        bitrate_kbps=int(row["bitrate_kbps"]),
        thumbnail_url=row["thumbnail_url"],
        playlist_id=row["playlist_id"],
        playlist_index=row["playlist_index"],
        status=str(row["status"]),
        error_message=row["error_message"],
        download_count=int(row["download_count"]),
        play_count=int(row["play_count"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        last_played_at=row["last_played_at"],
        media_type=str(row["media_type"]) if "media_type" in keys else "audio",
        quality_label=str(row["quality_label"]) if "quality_label" in keys else "",
    )


class DownloadRepository:
    """Parameterized CRUD access for the downloads SQLite table with per-thread connection reuse."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[sqlite3.Connection] = []

    def _get_connection(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect(self.db_path)
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    @contextmanager
    def _session(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = self._get_connection()
        try:
            yield conn
            if write:
                conn.commit()
        except Exception:
            if write:
                conn.rollback()
            raise

    def close(self) -> None:
        """Close all cached SQLite connections owned by this repository."""
        with self._lock:
            conns = self._connections
            self._connections = []
        self._local = threading.local()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def get_by_video_id(self, video_id: str) -> Optional[DownloadRecord]:
        with self._session() as conn:
            row = conn.execute(
                "SELECT * FROM downloads WHERE video_id = ? LIMIT 1;",
                (video_id,),
            ).fetchone()
        return _row_to_record(row) if row else None

    def upsert_completed(
        self,
        track: TrackInfo,
        file_path: Path,
        file_size_bytes: int,
        audio_format: str,
        bitrate_kbps: int,
        media_type: str = "audio",
        quality_label: str = "",
    ) -> DownloadRecord:
        now = _utc_now_iso()
        resolved_label = quality_label or (f"{bitrate_kbps} kbps" if media_type == "audio" else "")
        with self._session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO downloads (
                    video_id, source_url, title, artist, duration_sec,
                    file_path, file_size_bytes, audio_format, bitrate_kbps,
                    media_type, quality_label,
                    thumbnail_url, playlist_id, playlist_index,
                    status, error_message, download_count, play_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', NULL, 1, 0, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    source_url = excluded.source_url,
                    title = excluded.title,
                    artist = excluded.artist,
                    duration_sec = excluded.duration_sec,
                    file_path = excluded.file_path,
                    file_size_bytes = excluded.file_size_bytes,
                    audio_format = excluded.audio_format,
                    bitrate_kbps = excluded.bitrate_kbps,
                    media_type = excluded.media_type,
                    quality_label = excluded.quality_label,
                    thumbnail_url = excluded.thumbnail_url,
                    playlist_id = COALESCE(excluded.playlist_id, downloads.playlist_id),
                    playlist_index = COALESCE(excluded.playlist_index, downloads.playlist_index),
                    status = 'completed',
                    error_message = NULL,
                    download_count = downloads.download_count + 1,
                    updated_at = excluded.updated_at;
                """,
                (
                    track.video_id,
                    track.source_url,
                    track.title,
                    track.artist,
                    int(track.duration_sec or 0),
                    str(file_path),
                    int(file_size_bytes),
                    audio_format,
                    int(bitrate_kbps),
                    media_type,
                    resolved_label,
                    track.thumbnail_url,
                    track.playlist_id,
                    track.playlist_index,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM downloads WHERE video_id = ? LIMIT 1;",
                (track.video_id,),
            ).fetchone()
        return _row_to_record(row)

    def mark_status(
        self,
        video_id: str,
        status: str,
        error_message: Optional[str] = None,
    ) -> None:
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                UPDATE downloads
                SET status = ?, error_message = ?, updated_at = ?
                WHERE video_id = ?;
                """,
                (status, error_message, now, video_id),
            )

    def mark_status_many(
        self,
        items: list[tuple[str, str, Optional[str]]],
    ) -> None:
        """Batch-update (video_id, status, error_message) in a single transaction."""
        if not items:
            return
        now = _utc_now_iso()
        params = [(status, err, now, vid) for vid, status, err in items]
        with self._session(write=True) as conn:
            conn.executemany(
                """
                UPDATE downloads
                SET status = ?, error_message = ?, updated_at = ?
                WHERE video_id = ?;
                """,
                params,
            )

    def record_play(self, video_id: str) -> None:
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                UPDATE downloads
                SET play_count = play_count + 1, last_played_at = ?, updated_at = ?
                WHERE video_id = ?;
                """,
                (now, now, video_id),
            )

    def list_all(self, limit: int = 500) -> list[DownloadRecord]:
        with self._session() as conn:
            rows = conn.execute(
                "SELECT * FROM downloads ORDER BY created_at DESC, id DESC LIMIT ?;",
                (limit,),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def search(self, query: str, limit: int = 500) -> list[DownloadRecord]:
        pattern = f"%{query.strip()}%"
        if not query.strip():
            return self.list_all(limit=limit)
        with self._session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM downloads
                WHERE title LIKE ? OR artist LIKE ? OR video_id LIKE ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?;
                """,
                (pattern, pattern, pattern, limit),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def delete_by_video_id(self, video_id: str) -> bool:
        with self._session(write=True) as conn:
            cursor = conn.execute(
                "DELETE FROM downloads WHERE video_id = ?;",
                (video_id,),
            )
            return cursor.rowcount > 0

    def get_by_video_ids(self, video_ids: list[str]) -> list[DownloadRecord]:
        unique_ids = list(dict.fromkeys(vid for vid in video_ids if vid))
        if not unique_ids:
            return []
        by_id: dict[str, DownloadRecord] = {}
        with self._session() as conn:
            for i in range(0, len(unique_ids), _SQLITE_IN_CHUNK_SIZE):
                chunk = unique_ids[i : i + _SQLITE_IN_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM downloads WHERE video_id IN ({placeholders});",
                    tuple(chunk),
                ).fetchall()
                for row in rows:
                    by_id[str(row["video_id"])] = _row_to_record(row)
        return [by_id[vid] for vid in unique_ids if vid in by_id]

    def delete_many(self, video_ids: list[str]) -> int:
        unique_ids = list(dict.fromkeys(vid for vid in video_ids if vid))
        if not unique_ids:
            return 0
        deleted = 0
        with self._session(write=True) as conn:
            for i in range(0, len(unique_ids), _SQLITE_IN_CHUNK_SIZE):
                chunk = unique_ids[i : i + _SQLITE_IN_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cursor = conn.execute(
                    f"DELETE FROM downloads WHERE video_id IN ({placeholders});",
                    tuple(chunk),
                )
                deleted += int(cursor.rowcount)
        return deleted

    def update_metadata(self, video_id: str, title: str, artist: str) -> Optional[DownloadRecord]:
        """Update editable title/artist fields for a downloaded track record."""
        cleaned_title = title.strip()
        if not video_id or not cleaned_title:
            return None
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                UPDATE downloads
                SET title = ?, artist = ?, updated_at = ?
                WHERE video_id = ?;
                """,
                (cleaned_title, artist.strip(), now, video_id),
            )
            row = conn.execute(
                "SELECT * FROM downloads WHERE video_id = ? LIMIT 1;",
                (video_id,),
            ).fetchone()
        return _row_to_record(row) if row is not None else None
