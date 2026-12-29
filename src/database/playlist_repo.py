from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from src.core.local_library import LocalMediaItem, normalize_local_path
from src.core.models import PlaylistItemRecord, PlaylistRecord
from src.database.connection import connect


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_playlist(row: sqlite3.Row) -> PlaylistRecord:
    keys = row.keys()
    return PlaylistRecord(
        id=int(row["id"]),
        name=str(row["name"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        item_count=int(row["item_count"]) if "item_count" in keys else 0,
    )


def _row_to_item(row: sqlite3.Row) -> PlaylistItemRecord:
    return PlaylistItemRecord(
        id=int(row["id"]),
        playlist_id=int(row["playlist_id"]),
        file_path=str(row["file_path"]),
        normalized_path=str(row["normalized_path"]),
        title=str(row["title"]),
        artist=str(row["artist"]),
        duration_sec=int(row["duration_sec"]),
        position=int(row["position"]),
        added_at=str(row["added_at"]),
    )


class PlaylistRepository:
    """Parameterized CRUD access for local playlists and ordered playlist items."""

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
        with self._lock:
            conns = self._connections
            self._connections = []
        self._local = threading.local()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def list_playlists(self) -> list[PlaylistRecord]:
        with self._session() as conn:
            rows = conn.execute(
                """
                SELECT p.id, p.name, p.created_at, p.updated_at,
                       COUNT(pi.id) AS item_count
                FROM playlists p
                LEFT JOIN playlist_items pi ON pi.playlist_id = p.id
                GROUP BY p.id
                ORDER BY p.name COLLATE NOCASE ASC, p.id ASC;
                """
            ).fetchall()
        return [_row_to_playlist(row) for row in rows]

    def get_playlist(self, playlist_id: int) -> Optional[PlaylistRecord]:
        with self._session() as conn:
            row = conn.execute(
                """
                SELECT p.id, p.name, p.created_at, p.updated_at,
                       COUNT(pi.id) AS item_count
                FROM playlists p
                LEFT JOIN playlist_items pi ON pi.playlist_id = p.id
                WHERE p.id = ?
                GROUP BY p.id
                LIMIT 1;
                """,
                (int(playlist_id),),
            ).fetchone()
        return _row_to_playlist(row) if row else None

    def create_playlist(self, name: str) -> PlaylistRecord:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Tên playlist không được để trống.")
        now = _utc_now_iso()
        try:
            with self._session(write=True) as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO playlists (name, created_at, updated_at)
                    VALUES (?, ?, ?);
                    """,
                    (cleaned, now, now),
                )
                playlist_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Playlist '{cleaned}' đã tồn tại.") from exc
        return PlaylistRecord(
            id=playlist_id,
            name=cleaned,
            created_at=now,
            updated_at=now,
            item_count=0,
        )

    def rename_playlist(self, playlist_id: int, new_name: str) -> PlaylistRecord:
        cleaned = new_name.strip()
        if not cleaned:
            raise ValueError("Tên playlist không được để trống.")
        now = _utc_now_iso()
        try:
            with self._session(write=True) as conn:
                cursor = conn.execute(
                    """
                    UPDATE playlists
                    SET name = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (cleaned, now, int(playlist_id)),
                )
                if cursor.rowcount == 0:
                    raise ValueError("Playlist không còn tồn tại.")
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Playlist '{cleaned}' đã tồn tại.") from exc
        record = self.get_playlist(playlist_id)
        if record is None:
            raise ValueError("Playlist không còn tồn tại.")
        return record

    def delete_playlist(self, playlist_id: int) -> bool:
        with self._session(write=True) as conn:
            cursor = conn.execute(
                "DELETE FROM playlists WHERE id = ?;",
                (int(playlist_id),),
            )
            return cursor.rowcount > 0

    def list_items(self, playlist_id: int) -> list[PlaylistItemRecord]:
        with self._session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM playlist_items
                WHERE playlist_id = ?
                ORDER BY position ASC, id ASC;
                """,
                (int(playlist_id),),
            ).fetchall()
        return [_row_to_item(row) for row in rows]

    def add_items(self, playlist_id: int, items: list[LocalMediaItem]) -> tuple[int, int]:
        """Insert audio items preserving order and skipping duplicate paths.

        Returns (added_count, skipped_duplicates).
        """
        if not items:
            return 0, 0
        now = _utc_now_iso()
        added = 0
        skipped = 0
        with self._session(write=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM playlists WHERE id = ? LIMIT 1;",
                (int(playlist_id),),
            ).fetchone()
            if exists is None:
                raise ValueError("Playlist không còn tồn tại.")

            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) FROM playlist_items WHERE playlist_id = ?;",
                (int(playlist_id),),
            ).fetchone()
            next_pos = int(row[0]) + 1

            for item in items:
                resolved = str(Path(item.path).resolve())
                norm = normalize_local_path(resolved)
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO playlist_items (
                        playlist_id, file_path, normalized_path,
                        title, artist, duration_sec, position, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        int(playlist_id),
                        resolved,
                        norm,
                        item.title or Path(resolved).stem,
                        item.artist or "",
                        max(0, int(item.duration_sec or 0)),
                        next_pos,
                        now,
                    ),
                )
                if cursor.rowcount > 0:
                    added += 1
                    next_pos += 1
                else:
                    skipped += 1

            if added > 0:
                conn.execute(
                    "UPDATE playlists SET updated_at = ? WHERE id = ?;",
                    (now, int(playlist_id)),
                )
        return added, skipped

    def remove_items(self, playlist_id: int, item_ids: list[int]) -> int:
        unique_ids = list(dict.fromkeys(int(i) for i in item_ids))
        if not unique_ids:
            return 0
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in unique_ids)
        with self._session(write=True) as conn:
            cursor = conn.execute(
                f"""
                DELETE FROM playlist_items
                WHERE playlist_id = ? AND id IN ({placeholders});
                """,
                [int(playlist_id), *unique_ids],
            )
            removed = cursor.rowcount
            if removed > 0:
                self._compact_positions(conn, int(playlist_id))
                conn.execute(
                    "UPDATE playlists SET updated_at = ? WHERE id = ?;",
                    (now, int(playlist_id)),
                )
            return removed

    def reorder_items(self, playlist_id: int, ordered_item_ids: list[int]) -> None:
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            rows = conn.execute(
                """
                SELECT id FROM playlist_items
                WHERE playlist_id = ?
                ORDER BY position ASC, id ASC;
                """,
                (int(playlist_id),),
            ).fetchall()
            existing = [int(row["id"]) for row in rows]
            existing_set = set(existing)

            final_order: list[int] = []
            seen: set[int] = set()
            for raw_id in ordered_item_ids:
                item_id = int(raw_id)
                if item_id in existing_set and item_id not in seen:
                    final_order.append(item_id)
                    seen.add(item_id)
            for item_id in existing:
                if item_id not in seen:
                    final_order.append(item_id)

            conn.executemany(
                "UPDATE playlist_items SET position = ? WHERE playlist_id = ? AND id = ?;",
                [(pos, int(playlist_id), item_id) for pos, item_id in enumerate(final_order)],
            )
            conn.execute(
                "UPDATE playlists SET updated_at = ? WHERE id = ?;",
                (now, int(playlist_id)),
            )

    @staticmethod
    def _compact_positions(conn: sqlite3.Connection, playlist_id: int) -> None:
        rows = conn.execute(
            """
            SELECT id FROM playlist_items
            WHERE playlist_id = ?
            ORDER BY position ASC, id ASC;
            """,
            (playlist_id,),
        ).fetchall()
        conn.executemany(
            "UPDATE playlist_items SET position = ? WHERE playlist_id = ? AND id = ?;",
            [(pos, playlist_id, int(row["id"])) for pos, row in enumerate(rows)],
        )

    def update_item_metadata_by_path(self, normalized_path: str, title: str, artist: str) -> int:
        """Sync edited title/artist metadata across every playlist entry referencing the file."""
        cleaned_title = title.strip()
        if not normalized_path or not cleaned_title:
            return 0
        with self._session(write=True) as conn:
            cursor = conn.execute(
                """
                UPDATE playlist_items
                SET title = ?, artist = ?
                WHERE normalized_path = ?;
                """,
                (cleaned_title, artist.strip(), normalized_path),
            )
            return int(cursor.rowcount)
