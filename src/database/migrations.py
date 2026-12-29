from __future__ import annotations

import sqlite3
from pathlib import Path

from src.database.connection import session

SCHEMA_VERSION = 5

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS downloads (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id        TEXT    NOT NULL UNIQUE,
    source_url      TEXT    NOT NULL,
    title           TEXT    NOT NULL,
    artist          TEXT    NOT NULL DEFAULT '',
    duration_sec    INTEGER NOT NULL DEFAULT 0,
    file_path       TEXT    NOT NULL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    audio_format    TEXT    NOT NULL DEFAULT 'mp3',
    bitrate_kbps    INTEGER NOT NULL DEFAULT 192,
    thumbnail_url   TEXT,
    playlist_id     TEXT,
    playlist_index  INTEGER,
    status          TEXT    NOT NULL DEFAULT 'completed'
                            CHECK (status IN ('pending', 'downloading', 'completed', 'failed', 'missing')),
    error_message   TEXT,
    download_count  INTEGER NOT NULL DEFAULT 1,
    play_count      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    last_played_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_downloads_status
    ON downloads (status);

CREATE INDEX IF NOT EXISTS idx_downloads_created_at
    ON downloads (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_downloads_playlist
    ON downloads (playlist_id, playlist_index);
"""


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    return {str(row["name"]) for row in rows}


def _apply_migration_v2(conn: sqlite3.Connection) -> None:
    cols = _table_columns(conn, "downloads")
    if "media_type" not in cols:
        conn.execute("ALTER TABLE downloads ADD COLUMN media_type TEXT NOT NULL DEFAULT 'audio';")
    if "quality_label" not in cols:
        conn.execute("ALTER TABLE downloads ADD COLUMN quality_label TEXT NOT NULL DEFAULT '';")
    conn.execute("PRAGMA user_version = 2;")


_MIGRATION_V3 = """
CREATE TABLE IF NOT EXISTS playlists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id     INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    file_path       TEXT    NOT NULL,
    normalized_path TEXT    NOT NULL,
    title           TEXT    NOT NULL DEFAULT '',
    artist          TEXT    NOT NULL DEFAULT '',
    duration_sec    INTEGER NOT NULL DEFAULT 0,
    position        INTEGER NOT NULL,
    added_at        TEXT    NOT NULL,
    UNIQUE(playlist_id, normalized_path)
);

CREATE INDEX IF NOT EXISTS idx_playlist_items_order
    ON playlist_items (playlist_id, position);
"""


_MIGRATION_V4 = """
CREATE TABLE IF NOT EXISTS playback_positions (
    track_key    TEXT PRIMARY KEY,
    file_path    TEXT NOT NULL,
    position_ms  INTEGER NOT NULL DEFAULT 0,
    duration_ms  INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key         TEXT PRIMARY KEY,
    value_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS track_loudness (
    file_key         TEXT PRIMARY KEY,
    file_mtime       REAL NOT NULL,
    integrated_lufs  REAL NOT NULL,
    true_peak_db     REAL NOT NULL DEFAULT -1.0,
    updated_at       TEXT NOT NULL
);
"""


def _apply_migration_v3(conn: sqlite3.Connection) -> None:
    conn.executescript(_MIGRATION_V3)
    conn.execute("PRAGMA user_version = 3;")


def _apply_migration_v4(conn: sqlite3.Connection) -> None:
    conn.executescript(_MIGRATION_V4)
    conn.execute("PRAGMA user_version = 4;")


_MIGRATION_V5_REBUILD_DOWNLOADS = """
CREATE TABLE downloads_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id        TEXT    NOT NULL,
    source_url      TEXT    NOT NULL,
    title           TEXT    NOT NULL,
    artist          TEXT    NOT NULL DEFAULT '',
    duration_sec    INTEGER NOT NULL DEFAULT 0,
    file_path       TEXT    NOT NULL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    audio_format    TEXT    NOT NULL DEFAULT 'mp3',
    bitrate_kbps    INTEGER NOT NULL DEFAULT 192,
    thumbnail_url   TEXT,
    playlist_id     TEXT,
    playlist_index  INTEGER,
    status          TEXT    NOT NULL DEFAULT 'completed'
                            CHECK (status IN ('pending', 'downloading', 'completed', 'failed', 'missing')),
    error_message   TEXT,
    download_count  INTEGER NOT NULL DEFAULT 1,
    play_count      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    last_played_at  TEXT,
    media_type      TEXT    NOT NULL DEFAULT 'audio',
    quality_label   TEXT    NOT NULL DEFAULT '',
    UNIQUE(video_id, media_type)
);

INSERT INTO downloads_new (
    id, video_id, source_url, title, artist, duration_sec,
    file_path, file_size_bytes, audio_format, bitrate_kbps,
    thumbnail_url, playlist_id, playlist_index, status, error_message,
    download_count, play_count, created_at, updated_at, last_played_at,
    media_type, quality_label
)
SELECT
    id, video_id, source_url, title, artist, duration_sec,
    file_path, file_size_bytes, audio_format, bitrate_kbps,
    thumbnail_url, playlist_id, playlist_index, status, error_message,
    download_count, play_count, created_at, updated_at, last_played_at,
    COALESCE(NULLIF(media_type, ''), 'audio'),
    COALESCE(quality_label, '')
FROM downloads;

DROP TABLE downloads;
ALTER TABLE downloads_new RENAME TO downloads;

CREATE INDEX IF NOT EXISTS idx_downloads_status
    ON downloads (status);

CREATE INDEX IF NOT EXISTS idx_downloads_created_at
    ON downloads (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_downloads_playlist
    ON downloads (playlist_id, playlist_index);

CREATE INDEX IF NOT EXISTS idx_downloads_video_media
    ON downloads (video_id, media_type);
"""


def _apply_migration_v5(conn: sqlite3.Connection) -> None:
    conn.executescript(_MIGRATION_V5_REBUILD_DOWNLOADS)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")


def run_migrations(db_path: Path) -> int:
    """Apply pending schema migrations tracked via PRAGMA user_version."""
    with session(db_path) as conn:
        # WAL mode persists in the DB file header; set once here to avoid per-query write locks.
        conn.execute("PRAGMA journal_mode = WAL;")
        current = int(conn.execute("PRAGMA user_version;").fetchone()[0])
        if current < 1:
            conn.executescript(_MIGRATION_V1)
            conn.execute("PRAGMA user_version = 1;")
            current = 1
        if current < 2:
            _apply_migration_v2(conn)
            current = 2
        if current < 3:
            _apply_migration_v3(conn)
            current = 3
        if current < 4:
            _apply_migration_v4(conn)
            current = 4
        if current < 5:
            _apply_migration_v5(conn)
            current = 5
    return current
