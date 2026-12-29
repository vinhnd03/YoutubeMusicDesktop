from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from src.core.downloader import crop_and_encode_thumbnail
from src.utils.paths import get_ffmpeg_path

logger = logging.getLogger("yt_music.metadata_editor")

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov"}
AUDIO_ID3_EXTENSIONS = {".mp3"}
AUDIO_EASY_EXTENSIONS = {".flac", ".ogg", ".m4a", ".opus", ".aac"}


@dataclass
class EditableMetadata:
    title: str = ""
    artist: str = ""
    album: str = ""
    year: str = ""
    genre: str = ""
    cover_bytes: Optional[bytes] = None


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _first_text(value: object) -> str:
    if not value:
        return ""
    if isinstance(value, (list, tuple)):
        return str(value[0]).strip() if value else ""
    return str(value).strip()


def read_editable_metadata(file_path: Path | str, fallback_title: str = "", fallback_artist: str = "") -> EditableMetadata:
    """Read editable tags and embedded front cover (when present) from an audio or video file."""
    path = Path(file_path)
    meta = EditableMetadata(title=fallback_title or path.stem, artist=fallback_artist)
    if not path.is_file():
        return meta

    ext = path.suffix.lower()
    if ext in AUDIO_ID3_EXTENSIONS:
        try:
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                return meta
            tit2 = tags.get("TIT2")
            tpe1 = tags.get("TPE1")
            talb = tags.get("TALB")
            tdrc = tags.get("TDRC") or tags.get("TYER")
            tcon = tags.get("TCON")
            if tit2 and str(tit2).strip():
                meta.title = str(tit2).strip()
            if tpe1:
                meta.artist = str(tpe1).strip()
            if talb:
                meta.album = str(talb).strip()
            if tdrc:
                meta.year = str(tdrc).strip()[:10]
            if tcon:
                meta.genre = str(tcon).strip()
            apics = tags.getall("APIC")
            if apics:
                meta.cover_bytes = bytes(apics[0].data)
        except Exception as exc:
            logger.debug("Failed reading ID3 tags from %s: %s", path.name, exc)
        return meta

    try:
        from mutagen import File as MutagenFile

        media = MutagenFile(str(path), easy=True)
        if media is not None and getattr(media, "tags", None) is not None:
            meta.title = _first_text(media.tags.get("title")) or meta.title
            meta.artist = _first_text(media.tags.get("artist")) or meta.artist
            meta.album = _first_text(media.tags.get("album"))
            meta.year = _first_text(media.tags.get("date"))[:10]
            meta.genre = _first_text(media.tags.get("genre"))
    except Exception as exc:
        logger.debug("Failed reading easy tags from %s: %s", path.name, exc)
    return meta


def _write_mp3_tags(path: Path, meta: EditableMetadata, replace_cover: bool) -> None:
    from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TALB, TCON, TDRC, TIT2, TPE1

    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        tags = ID3()

    for frame_id in ("TIT2", "TPE1", "TALB", "TDRC", "TYER", "TCON"):
        tags.delall(frame_id)

    tags.add(TIT2(encoding=3, text=meta.title.strip()))
    if meta.artist.strip():
        tags.add(TPE1(encoding=3, text=meta.artist.strip()))
    if meta.album.strip():
        tags.add(TALB(encoding=3, text=meta.album.strip()))
    if meta.year.strip():
        tags.add(TDRC(encoding=3, text=meta.year.strip()[:10]))
    if meta.genre.strip():
        tags.add(TCON(encoding=3, text=meta.genre.strip()))

    if replace_cover:
        tags.delall("APIC")
        if meta.cover_bytes:
            cover_jpeg = crop_and_encode_thumbnail(meta.cover_bytes, square=True, max_size=800)
            tags.add(
                APIC(
                    encoding=3,
                    mime="image/jpeg",
                    type=3,
                    desc="Cover",
                    data=cover_jpeg,
                )
            )

    tags.save(str(path), v2_version=3)


def _write_easy_audio_tags(path: Path, meta: EditableMetadata) -> None:
    from mutagen import File as MutagenFile

    media = MutagenFile(str(path), easy=True)
    if media is None:
        raise ValueError(f"Unsupported audio container for tag editing: {path.suffix}")
    if getattr(media, "tags", None) is None:
        media.add_tags()
    assert media.tags is not None

    mapping = {
        "title": meta.title.strip(),
        "artist": meta.artist.strip(),
        "album": meta.album.strip(),
        "date": meta.year.strip()[:10],
        "genre": meta.genre.strip(),
    }
    for key, value in mapping.items():
        if value:
            media.tags[key] = [value]
        elif key in media.tags:
            del media.tags[key]
    media.save()


def _remux_video_metadata(path: Path, meta: EditableMetadata, ffmpeg_custom_path: str = "") -> None:
    ffmpeg_path = get_ffmpeg_path(ffmpeg_custom_path)
    if ffmpeg_path is None:
        raise RuntimeError("FFmpeg is required to write metadata into video files.")

    fd, tmp_name = tempfile.mkstemp(prefix=".meta_", suffix=path.suffix, dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        cmd = [
            str(ffmpeg_path),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-c",
            "copy",
            "-map",
            "0",
            "-metadata",
            f"title={meta.title.strip()}",
            "-metadata",
            f"artist={meta.artist.strip()}",
            "-metadata",
            f"album={meta.album.strip()}",
            "-metadata",
            f"date={meta.year.strip()[:10]}",
            "-metadata",
            f"genre={meta.genre.strip()}",
            str(tmp_path),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "FFmpeg remux failed.")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def write_editable_metadata(
    file_path: Path | str,
    meta: EditableMetadata,
    replace_cover: bool = False,
    remux_video: bool = False,
    ffmpeg_custom_path: str = "",
) -> bool:
    """Persist metadata tags to disk when supported.

    Returns True when tags were written to the file on disk, or False when skipped
    (e.g., video file with remux_video=False).
    """
    path = Path(file_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    ext = path.suffix.lower()
    if ext in AUDIO_ID3_EXTENSIONS:
        _write_mp3_tags(path, meta, replace_cover=replace_cover)
        return True
    if ext in AUDIO_EASY_EXTENSIONS:
        _write_easy_audio_tags(path, meta)
        return True
    if ext in VIDEO_EXTENSIONS:
        if not remux_video:
            return False
        _remux_video_metadata(path, meta, ffmpeg_custom_path=ffmpeg_custom_path)
        return True

    # Attempt atomic backup copy? Unsupported extension -> skip disk write cleanly.
    logger.debug("Skipping disk tag write for unsupported extension: %s", ext)
    return False


def load_cover_file_bytes(image_path: Path | str) -> bytes:
    """Read an image file selected by the user for cover art replacement."""
    target = Path(image_path)
    if not target.is_file():
        raise FileNotFoundError(f"Cover image not found: {target}")
    data = target.read_bytes()
    # Validate decodable image immediately before modifying audio tags.
    crop_and_encode_thumbnail(data, square=True, max_size=800)
    return data


def copy_with_metadata_backup(path: Path) -> Path:
    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup)
    return backup
