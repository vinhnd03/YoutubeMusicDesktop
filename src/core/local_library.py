from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src.core.models import LOCAL_MEDIA_EXTENSIONS, TrackInfo

logger = logging.getLogger("yt_music.local_library")

_MEDIA_TYPE_BY_EXT = {
    ".mp3": "audio",
    ".wav": "audio",
    ".flac": "audio",
    ".m4a": "audio",
    ".ogg": "audio",
    ".aac": "audio",
    ".mp4": "video",
    ".webp": "image",
}


def normalize_local_path(file_path: Path | str) -> str:
    """Normalize a local filesystem path for case-insensitive duplicate checks on Windows."""
    return os.path.normcase(str(Path(file_path).resolve()))


def make_local_track_id(file_path: Path | str) -> str:
    """Build a stable synthetic track ID for local files without touching SQLite."""
    return f"local:{normalize_local_path(file_path)}"


@dataclass
class LocalMediaItem:
    path: str
    file_name: str
    title: str
    artist: str
    duration_sec: int
    file_size_bytes: int
    extension: str
    media_type: str
    modified_at: float

    @property
    def track_id(self) -> str:
        return make_local_track_id(self.path)

    def to_track_info(self) -> TrackInfo:
        resolved = Path(self.path).resolve()
        return TrackInfo(
            video_id=self.track_id,
            source_url=resolved.as_uri(),
            title=self.title,
            artist=self.artist,
            duration_sec=self.duration_sec,
            media_type=self.media_type,
        )


def _extract_audio_metadata(path: Path) -> tuple[str, str, int]:
    """Read title, artist, and duration via mutagen with graceful fallback."""
    title = path.stem
    artist = ""
    duration_sec = 0
    ext = path.suffix.lower()

    if ext == ".webp":
        return title, artist, duration_sec

    try:
        from mutagen import File as MutagenFile

        media = MutagenFile(str(path), easy=True)
        if media is not None:
            if getattr(media, "info", None) is not None and getattr(media.info, "length", None):
                duration_sec = max(0, int(round(float(media.info.length))))
            if getattr(media, "tags", None) is not None:
                raw_title = media.tags.get("title")
                raw_artist = media.tags.get("artist")
                if raw_title:
                    val = raw_title[0] if isinstance(raw_title, list) else str(raw_title)
                    if str(val).strip():
                        title = str(val).strip()
                if raw_artist:
                    val = raw_artist[0] if isinstance(raw_artist, list) else str(raw_artist)
                    if str(val).strip():
                        artist = str(val).strip()
    except Exception as exc:
        logger.debug("Could not read metadata for %s: %s", path.name, exc)

    return title, artist, duration_sec


def build_local_media_item(file_path: Path | str) -> Optional[LocalMediaItem]:
    """Build a LocalMediaItem for a single existing file, reading audio tags when available."""
    entry = Path(file_path)
    try:
        if not entry.is_file():
            return None
        stat = entry.stat()
        resolved = entry.resolve()
    except OSError as exc:
        logger.debug("Skipping inaccessible file %s: %s", entry, exc)
        return None

    ext = resolved.suffix.lower()
    title, artist, duration_sec = _extract_audio_metadata(resolved)
    return LocalMediaItem(
        path=str(resolved),
        file_name=resolved.name,
        title=title,
        artist=artist,
        duration_sec=duration_sec,
        file_size_bytes=int(stat.st_size),
        extension=ext,
        media_type=_MEDIA_TYPE_BY_EXT.get(ext, "audio"),
        modified_at=float(stat.st_mtime),
    )


def scan_local_folder(
    folder_path: Path | str,
    extensions: Iterable[str] = LOCAL_MEDIA_EXTENSIONS,
    recursive: bool = False,
) -> list[LocalMediaItem]:
    """Scan folder_path (top-level or recursive) for supported media files."""
    folder = Path(folder_path)
    if not folder.is_dir():
        raise FileNotFoundError(f"Thư mục không tồn tại: {folder}")

    allowed = {ext.lower() for ext in extensions}
    items: list[LocalMediaItem] = []

    if recursive:
        seen_paths: set[str] = set()
        for root, _dirs, files in os.walk(folder, followlinks=False):
            root_path = Path(root)
            for fname in files:
                entry = root_path / fname
                try:
                    if entry.suffix.lower() not in allowed or not entry.is_file():
                        continue
                    norm = normalize_local_path(entry)
                    if norm in seen_paths:
                        continue
                    seen_paths.add(norm)
                except OSError as exc:
                    logger.debug("Skipping inaccessible entry %s: %s", entry, exc)
                    continue
                item = build_local_media_item(entry)
                if item is not None:
                    items.append(item)
    else:
        for entry in folder.iterdir():
            try:
                if not entry.is_file():
                    continue
                if entry.suffix.lower() not in allowed:
                    continue
            except OSError as exc:
                logger.debug("Skipping inaccessible entry %s: %s", entry, exc)
                continue

            item = build_local_media_item(entry)
            if item is not None:
                items.append(item)

    items.sort(key=lambda item: item.title.casefold())
    return items


class LocalScanWorker(QThread):
    """Background worker that scans a local folder without freezing the UI."""

    scan_completed = pyqtSignal(str, list)  # folder_path, list[LocalMediaItem]
    scan_failed = pyqtSignal(str)

    def __init__(
        self,
        folder_path: Path | str,
        extensions: Iterable[str] = LOCAL_MEDIA_EXTENSIONS,
        recursive: bool = False,
        parent: Optional[object] = None,
    ) -> None:
        super().__init__(parent)
        self._folder_path = str(folder_path)
        self._extensions = tuple(extensions)
        self._recursive = bool(recursive)

    def run(self) -> None:
        try:
            items = scan_local_folder(
                self._folder_path,
                extensions=self._extensions,
                recursive=self._recursive,
            )
        except Exception as exc:
            self.scan_failed.emit(f"Không thể đọc thư mục:\n{exc}")
            return
        self.scan_completed.emit(self._folder_path, items)
