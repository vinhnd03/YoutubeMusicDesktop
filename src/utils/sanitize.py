from __future__ import annotations

import re
from pathlib import Path

_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def sanitize_filename(name: str, fallback: str = "audio", max_length: int = 120) -> str:
    """Convert an arbitrary title into a Windows-safe filename stem."""
    cleaned = _ILLEGAL_CHARS_RE.sub("_", name or "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = cleaned.rstrip(". ").lstrip(" ")

    if not cleaned:
        cleaned = fallback

    stem_upper = cleaned.split(".")[0].upper()
    if stem_upper in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(". ")

    return cleaned or fallback


def build_safe_output_path(
    base_dir: Path | str,
    stem: str,
    ext: str = ".mp3",
    max_path: int = 240,
) -> Path:
    """Build a Windows-safe output path guaranteed not to exceed max_path."""
    directory = Path(base_dir).resolve()
    normalized_ext = ext if ext.startswith(".") else f".{ext}"
    safe_stem = sanitize_filename(stem)

    # Reserve room for directory separator and extension.
    available = max_path - len(str(directory)) - len(normalized_ext) - 1
    if available < 12:
        raise ValueError(f"Output directory path is too long for Windows: {directory}")

    if len(safe_stem) > available:
        safe_stem = safe_stem[:available].rstrip(". ") or "audio"

    candidate = (directory / f"{safe_stem}{normalized_ext}").resolve()
    if candidate.parent != directory:
        raise ValueError("Resolved output path escapes the configured download directory.")
    return candidate


def render_filename_stem(template: str, track: object) -> str:
    """Safely render a filename stem from a yt-dlp-style template and TrackInfo-like object."""
    title = str(getattr(track, "title", "") or "audio").strip()
    artist = str(getattr(track, "artist", "") or "").strip()
    video_id = str(getattr(track, "video_id", "") or "").strip()
    playlist_title = str(getattr(track, "playlist_title", "") or "").strip()
    raw_index = getattr(track, "playlist_index", None)
    idx_int = int(raw_index) if isinstance(raw_index, (int, float)) and raw_index > 0 else 0

    raw_tpl = (template or "").strip()
    if not raw_tpl:
        raw_tpl = "%(title)s - %(artist)s.%(ext)s"
    # Strip trailing extension placeholder if present.
    stem_tpl = re.sub(r"\.%\(ext\)s$", "", raw_tpl, flags=re.IGNORECASE).strip()

    replacements = {
        "title": title,
        "artist": artist,
        "uploader": artist,
        "id": video_id,
        "playlist_title": playlist_title,
    }

    rendered = stem_tpl
    if idx_int > 0:
        rendered = rendered.replace("%(playlist_index)02d", f"{idx_int:02d}")
        rendered = rendered.replace("%(playlist_index)03d", f"{idx_int:03d}")
        rendered = rendered.replace("%(playlist_index)d", str(idx_int))
        rendered = rendered.replace("%(playlist_index)s", str(idx_int))
    else:
        rendered = re.sub(r"%\(playlist_index\)0?\d*[ds]\s*[-_–—]?\s*", "", rendered)

    for key, value in replacements.items():
        rendered = rendered.replace(f"%({key})s", value)

    # Remove any leftover unknown placeholders and collapse dangling separators.
    rendered = re.sub(r"%\([^)]+\)[a-zA-Z0-9]*", "", rendered)
    rendered = re.sub(r"\s*-\s*$", "", rendered)
    rendered = re.sub(r"^\s*-\s*", "", rendered)
    rendered = _WHITESPACE_RE.sub(" ", rendered).strip()
    return sanitize_filename(rendered or title or video_id or "audio")
