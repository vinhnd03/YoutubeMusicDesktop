from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src import APP_VERSION
from src.core.models import AppConfig, TrackInfo
from src.utils.paths import get_deno_path, get_external_ytdlp_path, get_lyrics_cache_dir

logger = logging.getLogger("yt_music.lyrics")

_USER_AGENT = f"YTMusicDesktop/{APP_VERSION} (https://github.com/yt-dlp/yt-dlp)"

_LRC_LINE_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")
_VTT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})"
)
_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_INLINE_TAG_RE = re.compile(r"<[^>]+>")
_NOISE_TITLE_RE = re.compile(
    r"(\[[^\]]*(?:official|mv|music\s*video|lyrics?|audio|hd|4k|live|ver\.?|remix)[^\]]*\]"
    r"|\([^)]*(?:official|mv|music\s*video|lyrics?|audio|hd|4k|visualizer|remaster)[^)]*\)"
    r"|【[^】]*】)",
    re.IGNORECASE,
)


@dataclass
class LyricLine:
    timestamp_ms: int
    text: str


@dataclass
class LyricsDocument:
    lines: list[LyricLine]
    synced: bool
    source: str  # "local" | "cache" | "youtube" | "lrclib" | "manual"

    def to_cache_dict(self) -> dict[str, object]:
        return {
            "synced": self.synced,
            "source": self.source,
            "lines": [asdict(line) for line in self.lines],
        }

    @classmethod
    def from_cache_dict(cls, raw: dict[str, object]) -> Optional["LyricsDocument"]:
        raw_lines = raw.get("lines")
        if not isinstance(raw_lines, list):
            return None
        lines: list[LyricLine] = []
        for entry in raw_lines:
            if not isinstance(entry, dict):
                continue
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            try:
                ts = max(0, int(entry.get("timestamp_ms") or 0))
            except (TypeError, ValueError):
                ts = 0
            lines.append(LyricLine(timestamp_ms=ts, text=text))
        if not lines:
            return None
        return cls(
            lines=lines,
            synced=bool(raw.get("synced")),
            source=str(raw.get("source") or "cache"),
        )


def clean_track_title(title: str) -> str:
    """Strip common YouTube decorators like [Official MV], (Lyrics), or Japanese brackets."""
    cleaned = _NOISE_TITLE_RE.sub(" ", title or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -–—|")
    return cleaned or (title or "").strip()


def _to_ms(hours: Optional[str], minutes: str, seconds: str, millis: str) -> int:
    h = int(hours or 0)
    m = int(minutes)
    s = int(seconds)
    ms_str = millis.ljust(3, "0")[:3]
    ms = int(ms_str)
    return ((h * 3600) + (m * 60) + s) * 1000 + ms


def parse_lrc(content: str) -> LyricsDocument:
    lines: list[LyricLine] = []
    for raw_line in content.splitlines():
        matches = list(_LRC_LINE_RE.finditer(raw_line))
        if not matches:
            continue
        text = _LRC_LINE_RE.sub("", raw_line).strip()
        if not text:
            continue
        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac = (match.group(3) or "0").ljust(3, "0")[:3]
            ts = (minutes * 60 + seconds) * 1000 + int(frac)
            lines.append(LyricLine(timestamp_ms=ts, text=text))
    lines.sort(key=lambda item: item.timestamp_ms)
    if lines:
        return LyricsDocument(lines=lines, synced=True, source="local")
    return parse_plain_lyrics(content)


def _strip_cue_text(raw: str) -> str:
    cleaned = _INLINE_TAG_RE.sub("", raw)
    cleaned = cleaned.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", cleaned).strip()


def _dedup_rolling_lines(lines: list[LyricLine]) -> list[LyricLine]:
    """Deduplicate overlapping YouTube auto-caption rolling lines."""
    deduped: list[LyricLine] = []
    for item in lines:
        text = item.text.strip()
        if not text:
            continue
        if deduped and deduped[-1].text.casefold() == text.casefold():
            continue
        # When YouTube emits partial prefix followed by extended full line within 2s, replace previous.
        if (
            deduped
            and item.timestamp_ms - deduped[-1].timestamp_ms <= 2500
            and text.casefold().startswith(deduped[-1].text.casefold())
        ):
            deduped[-1] = LyricLine(timestamp_ms=deduped[-1].timestamp_ms, text=text)
            continue
        deduped.append(LyricLine(timestamp_ms=item.timestamp_ms, text=text))
    return deduped


def parse_vtt(content: str) -> LyricsDocument:
    lines: list[LyricLine] = []
    blocks = re.split(r"\r?\n\r?\n+", content.lstrip("\ufeff"))
    for block in blocks:
        rows = [r.strip() for r in block.splitlines() if r.strip()]
        if not rows or rows[0].upper().startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        time_idx = next((i for i, r in enumerate(rows) if _VTT_TIME_RE.search(r)), None)
        if time_idx is None:
            continue
        m = _VTT_TIME_RE.search(rows[time_idx])
        if m is None:
            continue
        ts = _to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        text_lines = [_strip_cue_text(r) for r in rows[time_idx + 1 :]]
        text_lines = [t for t in text_lines if t]
        if text_lines:
            # Take last non-empty row in multi-row rolling captions or join if distinct.
            joined = text_lines[-1] if len(text_lines) == 2 and text_lines[1].startswith(text_lines[0]) else " ".join(text_lines)
            lines.append(LyricLine(timestamp_ms=ts, text=joined))
    deduped = _dedup_rolling_lines(lines)
    if deduped:
        return LyricsDocument(lines=deduped, synced=True, source="local")
    return parse_plain_lyrics(content)


def parse_srt(content: str) -> LyricsDocument:
    lines: list[LyricLine] = []
    blocks = re.split(r"\r?\n\r?\n+", content.lstrip("\ufeff"))
    for block in blocks:
        rows = [r.strip() for r in block.splitlines() if r.strip()]
        time_idx = next((i for i, r in enumerate(rows) if _SRT_TIME_RE.search(r)), None)
        if time_idx is None:
            continue
        m = _SRT_TIME_RE.search(rows[time_idx])
        if m is None:
            continue
        ts = _to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        text_lines = [_strip_cue_text(r) for r in rows[time_idx + 1 :]]
        text = " ".join(t for t in text_lines if t)
        if text:
            lines.append(LyricLine(timestamp_ms=ts, text=text))
    deduped = _dedup_rolling_lines(lines)
    if deduped:
        return LyricsDocument(lines=deduped, synced=True, source="local")
    return parse_plain_lyrics(content)


def parse_plain_lyrics(content: str) -> LyricsDocument:
    lines = [
        LyricLine(timestamp_ms=0, text=line.strip())
        for line in content.splitlines()
        if line.strip()
    ]
    return LyricsDocument(lines=lines, synced=False, source="local")


def parse_lyrics_file(file_path: Path | str, source: str = "local") -> Optional[LyricsDocument]:
    path = Path(file_path)
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8", errors="replace")
    ext = path.suffix.lower()
    if ext == ".lrc":
        doc = parse_lrc(raw)
    elif ext == ".vtt":
        doc = parse_vtt(raw)
    elif ext == ".srt":
        doc = parse_srt(raw)
    else:
        doc = parse_plain_lyrics(raw)
    if not doc.lines:
        return None
    doc.source = source
    return doc


def find_sidecar_lyrics(media_path: Path | str) -> Optional[Path]:
    """Look for a matching .lrc, .vtt, or .srt file next to the media file."""
    path = Path(media_path)
    stem = path.with_suffix("")
    for ext in (".lrc", ".vtt", ".srt"):
        candidate = stem.with_suffix(ext)
        if candidate.is_file():
            return candidate
    # Check language-tagged sidecars like song.en.vtt or song.vi.vtt
    for ext in (".vtt", ".srt", ".lrc"):
        matches = sorted(path.parent.glob(f"{path.stem}.*{ext}"))
        if matches:
            return matches[0]
    return None


def active_lyric_index(doc: LyricsDocument, position_ms: int, offset_ms: int = 0) -> int:
    """Return index of the active lyric line for position_ms, or -1 if unsynced/empty."""
    if not doc.synced or not doc.lines:
        return -1
    target = int(position_ms) + int(offset_ms)
    idx = -1
    for i, line in enumerate(doc.lines):
        if line.timestamp_ms <= target:
            idx = i
        else:
            break
    return idx


def _cache_key(track: TrackInfo) -> str:
    seed = track.video_id if track.video_id and not track.video_id.startswith("local:") else f"{track.title}|{track.artist}|{track.duration_sec}"
    return hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:20]


def _http_get_json(url: str, timeout: int = 8) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def fetch_lrclib_lyrics(track: TrackInfo, timeout: int = 8) -> Optional[LyricsDocument]:
    """Fetch synchronized or plain lyrics from the free LRCLIB public API."""
    cleaned_title = clean_track_title(track.title)
    artist = (track.artist or "").strip()
    if not cleaned_title:
        return None

    # 1) Exact match via /api/get
    if artist:
        params = {"track_name": cleaned_title, "artist_name": artist}
        if track.duration_sec > 0:
            params["duration"] = str(int(track.duration_sec))
        url = f"https://lrclib.net/api/get?{urllib.parse.urlencode(params)}"
        try:
            payload = _http_get_json(url, timeout=timeout)
            if isinstance(payload, dict):
                doc = _lrclib_payload_to_doc(payload)
                if doc is not None:
                    return doc
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            logger.debug("LRCLIB /api/get miss for %s: %s", cleaned_title, exc)

    # 2) Fallback fuzzy search via /api/search
    query = f"{cleaned_title} {artist}".strip()
    search_url = f"https://lrclib.net/api/search?{urllib.parse.urlencode({'q': query})}"
    try:
        results = _http_get_json(search_url, timeout=timeout)
        if isinstance(results, list):
            for entry in results:
                if not isinstance(entry, dict):
                    continue
                doc = _lrclib_payload_to_doc(entry)
                if doc is not None:
                    return doc
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        logger.debug("LRCLIB /api/search failed for %s: %s", query, exc)
    return None


def _lrclib_payload_to_doc(payload: dict[str, object]) -> Optional[LyricsDocument]:
    synced = payload.get("syncedLyrics")
    if isinstance(synced, str) and synced.strip():
        doc = parse_lrc(synced)
        if doc.lines:
            doc.source = "lrclib"
            return doc
    plain = payload.get("plainLyrics")
    if isinstance(plain, str) and plain.strip():
        doc = parse_plain_lyrics(plain)
        if doc.lines:
            doc.source = "lrclib"
            return doc
    return None


def fetch_youtube_subtitles(
    track: TrackInfo,
    config: AppConfig,
    app_data_dir: Path,
) -> Optional[LyricsDocument]:
    """Fetch manual or automatic .vtt/.srt subtitles from YouTube via yt-dlp without downloading video."""
    url = (track.source_url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None

    langs = [item.strip() for item in (config.subtitle_langs or "vi,en").split(",") if item.strip()]
    if "en" not in langs:
        langs.append("en")
    if "vi" not in langs:
        langs.append("vi")

    with tempfile.TemporaryDirectory(prefix="ytmusic_subs_") as tmp:
        tmp_dir = Path(tmp)
        ext_bin = get_external_ytdlp_path(app_data_dir)
        if ext_bin.is_file() and config.ytdlp_prefer_external_binary:
            cmd = [
                str(ext_bin),
                "--skip-download",
                "--no-playlist",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                ",".join(langs),
                "--sub-format",
                "vtt/srt/best",
                "-o",
                str(tmp_dir / "%(id)s.%(ext)s"),
            ]
            deno = get_deno_path()
            if deno is not None:
                cmd += ["--js-runtimes", f"deno:{deno}"]
            if config.cookies_file.strip() and Path(config.cookies_file.strip()).is_file():
                cmd += ["--cookies", config.cookies_file.strip()]
            cmd.append(url)
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                    timeout=25,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("Subprocess subtitle fetch failed: %s", exc)
        else:
            try:
                import yt_dlp

                opts: dict[str, object] = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "noplaylist": True,
                    "writesubtitles": True,
                    "writeautomaticsub": True,
                    "subtitleslangs": langs,
                    "subtitlesformat": "vtt/srt/best",
                    "outtmpl": str(tmp_dir / "%(id)s.%(ext)s"),
                    "socket_timeout": 12,
                }
                if config.cookies_file.strip() and Path(config.cookies_file.strip()).is_file():
                    opts["cookiefile"] = config.cookies_file.strip()
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
            except Exception as exc:
                logger.debug("yt-dlp subtitle fetch failed: %s", exc)

        for ext in ("*.vtt", "*.srt"):
            files = sorted(tmp_dir.glob(ext))
            if files:
                doc = parse_lyrics_file(files[0], source="youtube")
                if doc is not None:
                    return doc
    return None


class LyricsWorker(QThread):
    """Background worker resolving lyrics: sidecar -> cache -> YouTube subs -> LRCLIB."""

    lyrics_ready = pyqtSignal(str, object)  # video_id, LyricsDocument | None

    def __init__(
        self,
        track: TrackInfo,
        media_path: Optional[Path],
        config: AppConfig,
        app_data_dir: Path,
        force_refresh: bool = False,
        parent: Optional[object] = None,
    ) -> None:
        super().__init__(parent)
        self._track = track
        self._media_path = Path(media_path) if media_path is not None else None
        self._config = config
        self._app_data_dir = Path(app_data_dir)
        self._force_refresh = force_refresh
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        if self._cancel_event.is_set():
            return
        cache_dir = get_lyrics_cache_dir(self._app_data_dir)
        cache_file = cache_dir / f"{_cache_key(self._track)}.json"

        # 1) Sidecar file next to media
        if self._media_path is not None and not self._force_refresh:
            sidecar = find_sidecar_lyrics(self._media_path)
            if sidecar is not None:
                doc = parse_lyrics_file(sidecar, source="local")
                if doc is not None:
                    if not self._cancel_event.is_set():
                        self.lyrics_ready.emit(self._track.video_id, doc)
                    return

        # 2) Disk cache
        if cache_file.is_file() and not self._force_refresh:
            try:
                raw = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    doc = LyricsDocument.from_cache_dict(raw)
                    if doc is not None:
                        doc.source = "cache"
                        if not self._cancel_event.is_set():
                            self.lyrics_ready.emit(self._track.video_id, doc)
                        return
            except (OSError, json.JSONDecodeError):
                pass

        if self._cancel_event.is_set():
            return

        # 3) YouTube subtitles (for YouTube URLs)
        doc = fetch_youtube_subtitles(self._track, self._config, self._app_data_dir)

        if self._cancel_event.is_set():
            return

        # 4) LRCLIB API fallback
        if doc is None:
            doc = fetch_lrclib_lyrics(self._track)

        if self._cancel_event.is_set():
            return

        if doc is not None:
            try:
                cache_file.write_text(
                    json.dumps(doc.to_cache_dict(), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass

        self.lyrics_ready.emit(self._track.video_id, doc)
