from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from src.database.connection import connect


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class LastPlaybackSession:
    track_key: str
    file_path: str
    title: str
    artist: str = ""
    media_type: str = "audio"
    source_context: str = "queue"
    playlist_id: Optional[int] = None
    position_ms: int = 0
    source_url: str = ""
    thumbnail_url: Optional[str] = None
    duration_sec: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Optional["LastPlaybackSession"]:
        track_key = str(raw.get("track_key") or "").strip()
        file_path = str(raw.get("file_path") or "").strip()
        if not track_key or not file_path:
            return None
        raw_pl_id = raw.get("playlist_id")
        try:
            pl_id = int(raw_pl_id) if raw_pl_id is not None else None
        except (TypeError, ValueError):
            pl_id = None
        try:
            pos = max(0, int(raw.get("position_ms") or 0))
        except (TypeError, ValueError):
            pos = 0
        try:
            dur = max(0, int(raw.get("duration_sec") or 0))
        except (TypeError, ValueError):
            dur = 0
        return cls(
            track_key=track_key,
            file_path=file_path,
            title=str(raw.get("title") or Path(file_path).stem),
            artist=str(raw.get("artist") or ""),
            media_type="video" if str(raw.get("media_type")) == "video" else "audio",
            source_context=str(raw.get("source_context") or "queue"),
            playlist_id=pl_id,
            position_ms=pos,
            source_url=str(raw.get("source_url") or ""),
            thumbnail_url=raw.get("thumbnail_url"),
            duration_sec=dur,
        )


@dataclass
class LoudnessRecord:
    file_key: str
    file_mtime: float
    integrated_lufs: float
    true_peak_db: float


class StateRepository:
    """Thread-safe SQLite repository for playback positions, app session state, and loudness cache."""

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

    def save_position(self, track_key: str, file_path: str, position_ms: int, duration_ms: int = 0) -> None:
        if not track_key or not file_path:
            return
        clamped_pos = max(0, int(position_ms))
        clamped_dur = max(0, int(duration_ms))
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO playback_positions (track_key, file_path, position_ms, duration_ms, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(track_key) DO UPDATE SET
                    file_path = excluded.file_path,
                    position_ms = excluded.position_ms,
                    duration_ms = excluded.duration_ms,
                    updated_at = excluded.updated_at;
                """,
                (track_key, str(file_path), clamped_pos, clamped_dur, now),
            )

    def get_position(self, track_key: str) -> int:
        if not track_key:
            return 0
        with self._session() as conn:
            row = conn.execute(
                "SELECT position_ms FROM playback_positions WHERE track_key = ? LIMIT 1;",
                (track_key,),
            ).fetchone()
        return max(0, int(row["position_ms"])) if row is not None else 0

    def delete_position(self, track_key: str) -> None:
        if not track_key:
            return
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM playback_positions WHERE track_key = ?;", (track_key,))

    def save_last_session(self, session_data: Optional[LastPlaybackSession]) -> None:
        if session_data is None:
            self.clear_last_session()
            return
        payload = json.dumps(session_data.to_dict(), ensure_ascii=False)
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO app_state (key, value_json, updated_at)
                VALUES ('last_session', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at;
                """,
                (payload, now),
            )

    def get_last_session(self) -> Optional[LastPlaybackSession]:
        with self._session() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_state WHERE key = 'last_session' LIMIT 1;"
            ).fetchone()
        if row is None:
            return None
        try:
            raw = json.loads(str(row["value_json"]))
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        return LastPlaybackSession.from_dict(raw)

    def clear_last_session(self) -> None:
        with self._session(write=True) as conn:
            conn.execute("DELETE FROM app_state WHERE key = 'last_session';")

    def save_loudness(
        self,
        file_key: str,
        file_mtime: float,
        integrated_lufs: float,
        true_peak_db: float = -1.0,
    ) -> None:
        if not file_key:
            return
        now = _utc_now_iso()
        with self._session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO track_loudness (file_key, file_mtime, integrated_lufs, true_peak_db, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_key) DO UPDATE SET
                    file_mtime = excluded.file_mtime,
                    integrated_lufs = excluded.integrated_lufs,
                    true_peak_db = excluded.true_peak_db,
                    updated_at = excluded.updated_at;
                """,
                (file_key, float(file_mtime), float(integrated_lufs), float(true_peak_db), now),
            )

    def get_loudness(self, file_key: str, expected_mtime: Optional[float] = None) -> Optional[LoudnessRecord]:
        if not file_key:
            return None
        with self._session() as conn:
            row = conn.execute(
                "SELECT file_key, file_mtime, integrated_lufs, true_peak_db FROM track_loudness WHERE file_key = ? LIMIT 1;",
                (file_key,),
            ).fetchone()
        if row is None:
            return None
        rec = LoudnessRecord(
            file_key=str(row["file_key"]),
            file_mtime=float(row["file_mtime"]),
            integrated_lufs=float(row["integrated_lufs"]),
            true_peak_db=float(row["true_peak_db"]),
        )
        if expected_mtime is not None and abs(rec.file_mtime - float(expected_mtime)) > 1.0:
            return None
        return rec
