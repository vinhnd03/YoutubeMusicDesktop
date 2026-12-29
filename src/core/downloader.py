from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src.core.models import AppConfig, TrackInfo
from src.i18n import tr
from src.utils.paths import get_deno_path, get_ffmpeg_dir, get_resource_path
from src.utils.sanitize import build_safe_output_path, render_filename_stem, sanitize_filename

logger = logging.getLogger("yt_music.downloader")


class _DownloadCancelled(Exception):
    """Internal exception raised from yt-dlp progress hook on cancellation."""


@dataclass
class DownloadResult:
    track: TrackInfo
    final_path: Path
    staged_path: Optional[Path]
    file_size_bytes: int
    audio_format: str
    bitrate_kbps: int
    media_type: str = "audio"
    quality_label: str = ""


def parse_subtitle_langs(raw_langs: str) -> list[str]:
    langs = [item.strip() for item in (raw_langs or "").split(",") if item.strip()]
    return langs or ["vi", "en"]


def parse_sponsorblock_categories(raw_cats: str) -> list[str]:
    valid = {
        "sponsor",
        "intro",
        "outro",
        "selfpromo",
        "preview",
        "filler",
        "interaction",
        "music_offtopic",
    }
    cats = [item.strip().lower() for item in (raw_cats or "").split(",") if item.strip().lower() in valid]
    return cats or ["music_offtopic", "sponsor", "intro", "outro"]


def build_audio_format_selector(audio_format: str) -> str:
    fmt = (audio_format or "mp3").lower()
    if fmt == "m4a":
        return "bestaudio[ext=m4a]/bestaudio/best"
    if fmt == "opus":
        return "bestaudio[acodec=opus]/bestaudio/best"
    return "bestaudio/best"


def apply_common_network_opts(ydl_opts: dict[str, Any], config: AppConfig) -> None:
    if config.download_rate_limit_kbps > 0:
        ydl_opts["ratelimit"] = int(config.download_rate_limit_kbps) * 1024
    proxy = (config.proxy_url or "").strip()
    if proxy:
        ydl_opts["proxy"] = proxy


def build_video_format_selector(video_format: str, video_quality: str) -> str:
    """Build a yt-dlp format selector honoring container and max height."""
    fmt = (video_format or "mp4").lower()
    quality = str(video_quality or "1080").lower()
    if quality == "best":
        if fmt == "mp4":
            return "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"
        return "bv*+ba/b"

    if fmt == "mp4":
        return f"bv*[ext=mp4][height<={quality}]+ba[ext=m4a]/bv*[height<={quality}]+ba/b[height<={quality}]/b"
    return f"bv*[height<={quality}]+ba/b[height<={quality}]/b"


def format_video_quality_label(video_format: str, video_quality: str) -> str:
    fmt = (video_format or "mp4").upper()
    q = str(video_quality or "best").lower()
    if q == "best":
        return f"{fmt} · Best"
    return f"{fmt} · {q}p"


def build_video_postprocessors(config: AppConfig) -> list[dict[str, Any]]:
    """Build safe FFmpeg postprocessors for video downloads."""
    postprocessors: list[dict[str, Any]] = []
    if config.embed_subtitles and config.video_format in ("mp4", "mkv"):
        postprocessors.append({"key": "FFmpegEmbedSubtitle"})
    if config.embed_video_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
    if config.embed_video_thumbnail and config.video_format in ("mp4", "mkv"):
        postprocessors.append({"key": "EmbedThumbnail"})
    return postprocessors


def _pick_thumbnail_url(info: dict[str, Any]) -> Optional[str]:
    thumb = info.get("thumbnail")
    if isinstance(thumb, str) and thumb.startswith(("http://", "https://")):
        return thumb
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, list):
        for item in reversed(thumbnails):
            url = item.get("url") if isinstance(item, dict) else None
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
    return None


def estimate_audio_size_bytes(duration_sec: int, bitrate_kbps: int) -> Optional[int]:
    """Estimate CBR MP3 file size in bytes from duration and bitrate."""
    if duration_sec <= 0 or bitrate_kbps <= 0:
        return None
    return int(round(duration_sec * bitrate_kbps * 1000 / 8))


def _format_stream_size(fmt: dict[str, Any], duration_sec: int) -> Optional[int]:
    for key in ("filesize", "filesize_approx"):
        val = fmt.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    tbr = fmt.get("tbr")
    if isinstance(tbr, (int, float)) and tbr > 0 and duration_sec > 0:
        return int(round(tbr * 1000 / 8 * duration_sec))
    return None


def _resolution_badge(height: int) -> str:
    if height >= 2160:
        return "4K (2160p)"
    if height >= 1440:
        return "2K (1440p)"
    if height > 0:
        return f"{height}p"
    return ""


def estimate_video_size_bytes(
    info: dict[str, Any],
    video_format: str = "mp4",
    video_quality: str = "1080",
) -> tuple[Optional[int], str]:
    """Estimate downloaded video size and resolution label from yt-dlp info dict."""
    duration_raw = info.get("duration")
    try:
        duration_sec = max(0, int(duration_raw)) if duration_raw is not None else 0
    except (TypeError, ValueError):
        duration_sec = 0

    formats = info.get("formats")
    if isinstance(formats, list) and formats:
        target_fmt = (video_format or "mp4").lower()
        q_raw = str(video_quality or "1080").lower()
        max_height = None if q_raw == "best" else int(q_raw) if q_raw.isdigit() else 1080

        video_candidates: list[dict[str, Any]] = []
        audio_candidates: list[dict[str, Any]] = []
        muxed_candidates: list[dict[str, Any]] = []

        for f in formats:
            if not isinstance(f, dict):
                continue
            vcodec = str(f.get("vcodec") or "none")
            acodec = str(f.get("acodec") or "none")
            has_v = vcodec != "none"
            has_a = acodec != "none"
            height = f.get("height")
            h_val = int(height) if isinstance(height, (int, float)) and height > 0 else 0
            if max_height is not None and has_v and h_val > max_height:
                continue
            if has_v and has_a:
                muxed_candidates.append(f)
            elif has_v:
                video_candidates.append(f)
            elif has_a:
                audio_candidates.append(f)

        def _video_sort_key(item: dict[str, Any]) -> tuple[int, int, float]:
            ext_match = 1 if str(item.get("ext") or "").lower() == target_fmt else 0
            h_val = int(item.get("height") or 0) if isinstance(item.get("height"), (int, float)) else 0
            tbr_val = float(item.get("tbr") or 0.0) if isinstance(item.get("tbr"), (int, float)) else 0.0
            return (ext_match, h_val, tbr_val)

        def _audio_sort_key(item: dict[str, Any]) -> tuple[int, float]:
            ext_match = 1 if (target_fmt == "mp4" and str(item.get("ext") or "").lower() == "m4a") else 0
            abr_val = float(item.get("abr") or item.get("tbr") or 0.0)
            return (ext_match, abr_val)

        if video_candidates and audio_candidates:
            best_v = max(video_candidates, key=_video_sort_key)
            best_a = max(audio_candidates, key=_audio_sort_key)
            v_size = _format_stream_size(best_v, duration_sec)
            a_size = _format_stream_size(best_a, duration_sec)
            h_val = int(best_v.get("height") or 0) if isinstance(best_v.get("height"), (int, float)) else 0
            total = (v_size + a_size) if (v_size and a_size) else (v_size or a_size)
            return total, _resolution_badge(h_val)

        if muxed_candidates:
            best_m = max(muxed_candidates, key=_video_sort_key)
            h_val = int(best_m.get("height") or 0) if isinstance(best_m.get("height"), (int, float)) else 0
            return _format_stream_size(best_m, duration_sec), _resolution_badge(h_val)

    for key in ("filesize", "filesize_approx"):
        val = info.get(key)
        if isinstance(val, (int, float)) and val > 0:
            h_val = int(info.get("height") or 0) if isinstance(info.get("height"), (int, float)) else 0
            return int(val), _resolution_badge(h_val)

    h_val = int(info.get("height") or 0) if isinstance(info.get("height"), (int, float)) else 0
    return None, _resolution_badge(h_val)


def _normalize_track_entry(
    entry: dict[str, Any],
    playlist_id: Optional[str] = None,
    idx: Optional[int] = None,
    media_type: str = "audio",
    config: Optional[AppConfig] = None,
    playlist_title: str = "",
) -> Optional[TrackInfo]:
    video_id = str(entry.get("id") or "").strip()
    if not video_id:
        return None
    raw_url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
    if not raw_url.startswith(("http://", "https://")):
        raw_url = f"https://www.youtube.com/watch?v={video_id}"
    title = str(entry.get("title") or video_id).strip()
    artist = str(entry.get("artist") or entry.get("uploader") or entry.get("channel") or "").strip()
    duration = entry.get("duration")
    try:
        duration_sec = max(0, int(duration)) if duration is not None else 0
    except (TypeError, ValueError):
        duration_sec = 0

    raw_desc = str(entry.get("description") or "").strip()
    description = raw_desc[:1500].rstrip() + ("…" if len(raw_desc) > 1500 else "")

    raw_views = entry.get("view_count")
    try:
        view_count = max(0, int(raw_views)) if raw_views is not None else None
    except (TypeError, ValueError):
        view_count = None

    upload_date = str(entry.get("upload_date") or "").strip()
    bitrate = config.bitrate_kbps if config is not None else 192
    vid_fmt = config.video_format if config is not None else "mp4"
    vid_quality = config.video_quality if config is not None else "1080"

    est_audio = estimate_audio_size_bytes(duration_sec, bitrate)
    est_video, res_label = estimate_video_size_bytes(entry, vid_fmt, vid_quality)

    return TrackInfo(
        video_id=video_id,
        source_url=raw_url,
        title=title,
        artist=artist,
        duration_sec=duration_sec,
        thumbnail_url=_pick_thumbnail_url(entry),
        playlist_id=playlist_id,
        playlist_index=idx,
        media_type=media_type,
        description=description,
        view_count=view_count,
        upload_date=upload_date,
        playlist_title=playlist_title,
        estimated_audio_bytes=est_audio,
        estimated_video_bytes=est_video,
        resolution_label=res_label,
    )


def detect_js_runtimes() -> dict[str, dict[str, str]]:
    """Detect bundled or installed JS runtimes (deno/node) for yt-dlp YouTube JS challenges."""
    runtimes: dict[str, dict[str, str]] = {}
    deno_path = get_deno_path()
    if deno_path is not None:
        runtimes["deno"] = {"path": str(deno_path)}
    node_path = shutil.which("node")
    if node_path:
        runtimes["node"] = {"path": node_path}
    return runtimes


def _apply_js_runtimes(ydl_opts: dict[str, Any]) -> None:
    runtimes = detect_js_runtimes()
    if runtimes:
        ydl_opts["js_runtimes"] = runtimes
        ydl_opts["remote_components"] = ["ejs:github"]
        logger.debug("Using yt-dlp JS runtimes: %s", ", ".join(runtimes.keys()))


def _apply_browser_cookies(ydl_opts: dict[str, Any], config: AppConfig) -> None:
    cookies_file = (config.cookies_file or "").strip()
    if cookies_file:
        cookie_path = Path(cookies_file).expanduser()
        if not cookie_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy file cookie: {cookie_path}")
        ydl_opts["cookiefile"] = str(cookie_path)
        logger.debug("Using yt-dlp cookies file: %s", cookie_path)
        return

    browser = (config.cookies_from_browser or "").strip().lower()
    if browser:
        ydl_opts["cookiesfrombrowser"] = (browser,)


def crop_and_encode_thumbnail(raw_image_bytes: bytes, square: bool = True, max_size: int = 800) -> bytes:
    """Convert raw thumbnail image bytes to JPEG, optionally center-cropped 1:1."""
    from PIL import Image

    with Image.open(io.BytesIO(raw_image_bytes)) as img:
        rgb = img.convert("RGB")
        if square:
            width, height = rgb.size
            side = min(width, height)
            left = (width - side) // 2
            top = (height - side) // 2
            rgb = rgb.crop((left, top, left + side, top + side))
        if rgb.width > max_size or rgb.height > max_size:
            rgb.thumbnail((max_size, max_size), Image.Resampling.BILINEAR)
        out = io.BytesIO()
        rgb.save(out, format="JPEG", quality=88, optimize=False)
        return out.getvalue()


def _load_thumbnail_bytes(temp_dir: Path, thumbnail_url: Optional[str]) -> Optional[bytes]:
    for ext in ("*.jpg", "*.jpeg", "*.webp", "*.png"):
        matches = list(temp_dir.glob(ext))
        if matches:
            return matches[0].read_bytes()

    if thumbnail_url:
        try:
            req = urllib.request.Request(thumbnail_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.read()
        except OSError as exc:
            logger.debug("Thumbnail download skipped: %s", exc)

    fallback = get_resource_path("default_cover.png")
    if fallback.is_file():
        return fallback.read_bytes()
    return None


def write_id3_tags(
    mp3_path: Path,
    title: str,
    artist: str,
    cover_jpeg: Optional[bytes] = None,
) -> None:
    """Write ID3v2.3 tags (best Windows Explorer/WMP Unicode & cover compatibility)."""
    from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TIT2, TPE1

    try:
        tags = ID3(str(mp3_path))
    except ID3NoHeaderError:
        tags = ID3()

    tags.delall("TIT2")
    tags.delall("TPE1")
    tags.add(TIT2(encoding=3, text=title))
    if artist:
        tags.add(TPE1(encoding=3, text=artist))

    if cover_jpeg:
        tags.delall("APIC")
        tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,  # Front cover
                desc="Cover",
                data=cover_jpeg,
            )
        )

    tags.save(str(mp3_path), v2_version=3)


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


class _YtdlpMessageCollector:
    """Capture yt-dlp warnings and errors without spamming stderr."""

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.errors: list[str] = []

    def debug(self, _msg: str) -> None:
        pass

    def info(self, _msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        cleaned = _ANSI_ESCAPE_RE.sub("", str(msg)).strip()
        if cleaned:
            self.warnings.append(cleaned)

    def error(self, msg: str) -> None:
        cleaned = _ANSI_ESCAPE_RE.sub("", str(msg)).strip()
        if cleaned:
            self.errors.append(cleaned)


def _summarize_ytdlp_error(raw: str) -> str:
    text = _ANSI_ESCAPE_RE.sub("", raw).strip()
    text = re.sub(r"^ERROR:\s*", "", text, flags=re.IGNORECASE)
    # Trim verbose wiki hints appended by yt-dlp so dialogs stay readable.
    text = re.split(r"\s+See\s+https?://", text, maxsplit=1)[0].strip()
    return text or "Lỗi không xác định từ yt-dlp."


def _iter_exception_messages(exc: BaseException) -> list[str]:
    messages: list[str] = []
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current).strip()
        if text:
            messages.append(text)
        current = current.__cause__ or current.__context__
    return messages


@dataclass
class ClassifiedError:
    kind: str
    message: str
    needs_cookie_guide: bool = False


def classify_ytdlp_error(
    errors: list[str],
    warnings: Optional[list[str]] = None,
    fallback: str = "",
) -> ClassifiedError:
    """Map captured yt-dlp errors/warnings to a localized actionable ClassifiedError."""
    all_warnings = warnings or []
    combined_raw = "\n".join([*errors, *all_warnings])
    combined = combined_raw.lower().replace("\u2019", "'")

    has_429 = "http error 429" in combined or "too many requests" in combined
    has_bot_check = "sign in to confirm you're not a bot" in combined or "not a bot" in combined

    if "không tìm thấy file cookie" in combined or "cookie file not found" in combined:
        return ClassifiedError("cookie_file_missing", tr("err.cookie_file_missing"), needs_cookie_guide=True)
    if "failed to decrypt" in combined or "dpapi" in combined or "app-bound" in combined:
        return ClassifiedError("cookie_dpapi", tr("err.cookie_dpapi"), needs_cookie_guide=True)
    if "cookie" in combined and any(k in combined for k in ("could not find", "no such file")):
        return ClassifiedError("cookie_browser_missing", tr("err.cookie_browser_missing"), needs_cookie_guide=True)
    if (
        ("cookie" in combined and any(k in combined for k in ("could not copy", "permission denied", "database", "permission")))
        or "cookiesfrombrowser" in combined
        or "failed to load cookies" in combined
    ):
        return ClassifiedError("cookie_locked", tr("err.cookie_locked"), needs_cookie_guide=True)
    if has_bot_check and has_429:
        return ClassifiedError("bot_and_429", tr("err.bot_and_429"), needs_cookie_guide=True)
    if has_bot_check:
        return ClassifiedError("bot_check", tr("err.bot_check"), needs_cookie_guide=True)
    if has_429:
        return ClassifiedError("http_429", tr("err.http_429"), needs_cookie_guide=True)
    if any(
        k in combined
        for k in (
            "remote component challenge solver",
            "signature solving failed",
            "n challenge solving failed",
        )
    ):
        return ClassifiedError("js_challenge", tr("err.js_challenge"), needs_cookie_guide=False)
    if "private video" in combined:
        return ClassifiedError("private_video", tr("err.private_video"), needs_cookie_guide=True)
    if "members-only" in combined or "join this channel" in combined:
        return ClassifiedError("members_only", tr("err.members_only"), needs_cookie_guide=True)
    if any(k in combined for k in ("video unavailable", "has been removed", "has been terminated")):
        return ClassifiedError("video_unavailable", tr("err.video_unavailable"), needs_cookie_guide=False)

    if errors:
        return ClassifiedError(
            "generic",
            tr("err.scan_failed", detail=_summarize_ytdlp_error(errors[-1])),
            needs_cookie_guide=False,
        )
    return ClassifiedError("generic", fallback or tr("err.not_found"), needs_cookie_guide=False)


def classify_metadata_error(
    errors: list[str],
    warnings: Optional[list[str]] = None,
    fallback: str = "",
) -> str:
    """Backward-compatible helper returning only the localized error message string."""
    return classify_ytdlp_error(errors, warnings, fallback=fallback).message


class MetadataWorker(QThread):
    """Fetch single video or flat playlist metadata off the UI thread."""

    metadata_ready = pyqtSignal(list)  # list[TrackInfo]
    error_occurred = pyqtSignal(str)
    error_classified = pyqtSignal(object)  # ClassifiedError

    def __init__(
        self,
        url: str,
        config: AppConfig,
        app_data_dir: Optional[Path] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self.url = url.strip()
        self.config = config
        self.app_data_dir = Path(app_data_dir) if app_data_dir is not None else None

    def _emit_error(self, classified: ClassifiedError) -> None:
        self.error_classified.emit(classified)
        self.error_occurred.emit(classified.message)

    def run(self) -> None:
        if not self.url.startswith(("http://", "https://")):
            self._emit_error(ClassifiedError("invalid_url", tr("err.invalid_url")))
            return

        collector = _YtdlpMessageCollector()
        info: Optional[dict[str, Any]] = None
        ext_engine = None
        if self.app_data_dir is not None and self.config.ytdlp_prefer_external_binary:
            from src.core.ytdlp_updater import resolve_active_ytdlp_engine

            candidate = resolve_active_ytdlp_engine(self.app_data_dir, prefer_external=True)
            if candidate.executable_path is not None:
                ext_engine = candidate

        try:
            if ext_engine is not None and ext_engine.executable_path is not None:
                from src.core.ytdlp_subprocess import run_metadata_subprocess

                info, sub_err, sub_warn = run_metadata_subprocess(
                    ext_engine.executable_path,
                    self.url,
                    self.config,
                )
                collector.errors.extend(sub_err)
                collector.warnings.extend(sub_warn)
            else:
                import yt_dlp

                ydl_opts: dict[str, Any] = {
                    "quiet": True,
                    "no_warnings": False,
                    "skip_download": True,
                    "extract_flat": "in_playlist",
                    "lazy_playlist": True,
                    "socket_timeout": 15,
                    "ignoreerrors": True,
                    "logger": collector,
                }
                _apply_js_runtimes(ydl_opts)
                _apply_browser_cookies(ydl_opts, self.config)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(self.url, download=False)
        except Exception as exc:
            logger.exception("Metadata fetch failed for %s", self.url)
            exc_messages = _iter_exception_messages(exc)
            self._emit_error(
                classify_ytdlp_error(
                    [*collector.errors, *exc_messages],
                    collector.warnings,
                    fallback=tr("err.scan_failed", detail=_summarize_ytdlp_error(str(exc))),
                )
            )
            return

        if not info:
            if collector.errors or collector.warnings:
                logger.error(
                    "Metadata fetch returned empty for %s | errors=%s | warnings=%s",
                    self.url,
                    collector.errors,
                    collector.warnings,
                )
            self._emit_error(classify_ytdlp_error(collector.errors, collector.warnings))
            return

        tracks: list[TrackInfo] = []
        entries = info.get("entries")
        if entries is not None:
            playlist_id = str(info.get("id") or "") or None
            playlist_title = str(info.get("title") or "").strip()
            for idx, entry in enumerate(entries, start=1):
                if not isinstance(entry, dict):
                    continue
                track = _normalize_track_entry(
                    entry,
                    playlist_id=playlist_id,
                    idx=idx,
                    config=self.config,
                    playlist_title=playlist_title,
                )
                if track is not None:
                    tracks.append(track)
        else:
            track = _normalize_track_entry(info, config=self.config)
            if track is not None:
                tracks.append(track)

        if not tracks:
            if collector.errors or collector.warnings:
                logger.error(
                    "Metadata fetch produced no valid tracks for %s | errors=%s | warnings=%s",
                    self.url,
                    collector.errors,
                    collector.warnings,
                )
            self._emit_error(
                classify_ytdlp_error(
                    collector.errors,
                    collector.warnings,
                    fallback=tr("err.no_valid_tracks"),
                )
            )
            return

        if collector.errors or collector.warnings:
            logger.warning(
                "Metadata fetch succeeded with skipped items/warnings for %s | errors=%d | warnings=%d",
                self.url,
                len(collector.errors),
                len(collector.warnings),
            )

        self.metadata_ready.emit(tracks)


class YtDlpWorker(QThread):
    """Download audio, convert to MP3 via FFmpeg, crop cover art, and tag ID3v2.3."""

    progress = pyqtSignal(str, float, float, object)  # video_id, percent, speed_bps, eta_sec
    status_message = pyqtSignal(str, str)  # video_id, text
    finished_track = pyqtSignal(object)  # DownloadResult
    failed = pyqtSignal(str, str)  # video_id, message
    cancelled = pyqtSignal(str)  # video_id

    def __init__(
        self,
        track: TrackInfo,
        config: AppConfig,
        output_dir: Path,
        force_redownload: bool = False,
        app_data_dir: Optional[Path] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self.track = track
        self.config = config
        self.output_dir = Path(output_dir)
        self.force_redownload = force_redownload
        self.app_data_dir = Path(app_data_dir) if app_data_dir is not None else None
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise _DownloadCancelled()

    def _progress_hook(self, status: dict[str, Any]) -> None:
        self._check_cancelled()
        state = status.get("status")
        if state == "downloading":
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            downloaded = status.get("downloaded_bytes") or 0
            percent = (downloaded / total * 100.0) if total > 0 else 0.0
            speed = float(status.get("speed") or 0.0)
            eta = status.get("eta")
            self.progress.emit(self.track.video_id, min(99.0, percent), speed, eta)
        elif state == "finished":
            self.progress.emit(self.track.video_id, 99.0, 0.0, 0)
            msg = (
                "Đang ghép video, phụ đề & metadata..."
                if self.track.media_type == "video"
                else "Đang chuyển đổi MP3 & gắn ảnh bìa..."
            )
            self.status_message.emit(self.track.video_id, msg)

    def _build_stem(self, track: TrackInfo) -> str:
        return render_filename_stem(self.config.filename_template, track)

    def _resolve_target_output_dir(self, track: TrackInfo) -> Path:
        base = self.output_dir
        if self.config.playlist_create_subfolder and track.playlist_title:
            safe_pl = sanitize_filename(track.playlist_title, fallback="playlist", max_length=64)
            target = (base / safe_pl).resolve()
            if target.parent == base.resolve():
                target.mkdir(parents=True, exist_ok=True)
                return target
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _build_audio_opts(self, temp_dir: Path, ffmpeg_dir: Path) -> dict[str, Any]:
        fmt = (self.config.audio_format or "mp3").lower()
        extract_pp: dict[str, Any] = {
            "key": "FFmpegExtractAudio",
            "preferredcodec": fmt,
        }
        if fmt != "flac":
            extract_pp["preferredquality"] = str(self.config.bitrate_kbps)
        postprocessors: list[dict[str, Any]] = [extract_pp]
        if self.config.sponsorblock_enabled:
            cats = parse_sponsorblock_categories(self.config.sponsorblock_categories)
            postprocessors.insert(0, {"key": "ModifyChapters", "remove_sponsor_segments": cats})
            postprocessors.insert(0, {"key": "SponsorBlock", "categories": cats, "when": "after_filter"})
        if fmt != "mp3":
            if self.config.write_metadata:
                postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
            if self.config.embed_thumbnail and fmt in ("m4a", "flac", "opus"):
                postprocessors.append({"key": "EmbedThumbnail"})

        opts: dict[str, Any] = {
            "format": build_audio_format_selector(fmt),
            "outtmpl": str(temp_dir / "%(id)s.%(ext)s"),
            "ffmpeg_location": str(ffmpeg_dir),
            "writethumbnail": self.config.embed_thumbnail,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "concurrent_fragment_downloads": 4,
            "http_chunk_size": 10 * 1024 * 1024,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 15,
            "progress_hooks": [self._progress_hook],
            "postprocessors": postprocessors,
        }
        if self.config.download_loudnorm_enabled:
            target_lufs = max(-24.0, min(-8.0, float(self.config.loudness_target_lufs)))
            opts["postprocessor_args"] = {
                "extractaudio": ["-af", f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11"]
            }
        apply_common_network_opts(opts, self.config)
        return opts

    def _build_video_opts(self, temp_dir: Path, ffmpeg_dir: Path) -> dict[str, Any]:
        fmt = self.config.video_format
        can_embed_thumb = self.config.embed_video_thumbnail and fmt in ("mp4", "mkv")
        can_embed_subs = self.config.embed_subtitles and fmt in ("mp4", "mkv")
        postprocessors = build_video_postprocessors(self.config)
        if self.config.sponsorblock_enabled:
            cats = parse_sponsorblock_categories(self.config.sponsorblock_categories)
            postprocessors.insert(0, {"key": "ModifyChapters", "remove_sponsor_segments": cats})
            postprocessors.insert(0, {"key": "SponsorBlock", "categories": cats, "when": "after_filter"})
        opts: dict[str, Any] = {
            "format": build_video_format_selector(fmt, self.config.video_quality),
            "merge_output_format": fmt,
            "outtmpl": str(temp_dir / "%(id)s.%(ext)s"),
            "ffmpeg_location": str(ffmpeg_dir),
            "writethumbnail": can_embed_thumb,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "concurrent_fragment_downloads": 4,
            "http_chunk_size": 10 * 1024 * 1024,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 15,
            "progress_hooks": [self._progress_hook],
            "postprocessors": postprocessors,
        }
        if can_embed_subs:
            opts["writesubtitles"] = True
            opts["subtitleslangs"] = parse_subtitle_langs(self.config.subtitle_langs)
            opts["subtitlesformat"] = "srt/best"
        apply_common_network_opts(opts, self.config)
        return opts

    def run(self) -> None:
        ffmpeg_dir = get_ffmpeg_dir(self.config.ffmpeg_custom_path)
        if ffmpeg_dir is None:
            self.failed.emit(self.track.video_id, tr("err.ffmpeg_missing"))
            return

        is_video = self.track.media_type == "video"
        target_ext = self.config.video_format if is_video else self.config.audio_format
        self.output_dir.mkdir(parents=True, exist_ok=True)
        try:
            # Place temp files inside output_dir so finalizing uses a same-volume rename instead of cross-drive copy.
            with tempfile.TemporaryDirectory(prefix=".ytmusic_", dir=self.output_dir) as tmp:
                temp_dir = Path(tmp)
                self.status_message.emit(
                    self.track.video_id,
                    tr("dl.status_video" if is_video else "dl.status_audio"),
                )

                ext_engine = None
                if self.app_data_dir is not None and self.config.ytdlp_prefer_external_binary:
                    from src.core.ytdlp_updater import resolve_active_ytdlp_engine

                    candidate = resolve_active_ytdlp_engine(self.app_data_dir, prefer_external=True)
                    if candidate.executable_path is not None:
                        ext_engine = candidate

                info: Optional[dict[str, Any]] = None
                if ext_engine is not None and ext_engine.executable_path is not None:
                    from src.core.ytdlp_subprocess import run_download_subprocess

                    fmt_sel = (
                        build_video_format_selector(self.config.video_format, self.config.video_quality)
                        if is_video
                        else build_audio_format_selector(self.config.audio_format)
                    )
                    ok, sub_err, sub_warn, was_cancelled = run_download_subprocess(
                        binary_path=ext_engine.executable_path,
                        track=self.track,
                        config=self.config,
                        temp_dir=temp_dir,
                        ffmpeg_dir=ffmpeg_dir,
                        format_selector=fmt_sel,
                        cancel_event=self._cancel_event,
                        on_progress=lambda pct, spd, eta: self.progress.emit(self.track.video_id, pct, spd, eta),
                        on_status=lambda msg: self.status_message.emit(self.track.video_id, msg),
                    )
                    if was_cancelled:
                        raise _DownloadCancelled()
                    if not ok:
                        classified = classify_ytdlp_error(sub_err, sub_warn)
                        self.failed.emit(self.track.video_id, classified.message)
                        return
                else:
                    import yt_dlp

                    ydl_opts = (
                        self._build_video_opts(temp_dir, ffmpeg_dir)
                        if is_video
                        else self._build_audio_opts(temp_dir, ffmpeg_dir)
                    )
                    _apply_js_runtimes(ydl_opts)
                    _apply_browser_cookies(ydl_opts, self.config)

                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(self.track.source_url, download=True)

                self._check_cancelled()
                enriched = _normalize_track_entry(
                    info or {},
                    playlist_id=self.track.playlist_id,
                    idx=self.track.playlist_index,
                    media_type=self.track.media_type,
                    playlist_title=self.track.playlist_title,
                )
                track = enriched if enriched is not None else self.track

                candidates = list(temp_dir.glob(f"*.{target_ext}"))
                if not candidates:
                    raise RuntimeError(
                        f"Không tạo được file .{target_ext.upper()} sau khi xử lý bằng FFmpeg."
                    )
                temp_output = candidates[0]

                if not is_video and target_ext.lower() == "mp3":
                    cover_jpeg: Optional[bytes] = None
                    if self.config.embed_thumbnail:
                        raw_cover = _load_thumbnail_bytes(temp_dir, track.thumbnail_url)
                        if raw_cover:
                            try:
                                cover_jpeg = crop_and_encode_thumbnail(
                                    raw_cover,
                                    square=self.config.crop_thumbnail_square,
                                )
                            except Exception as exc:
                                logger.warning("Thumbnail processing failed for %s: %s", track.video_id, exc)

                    if self.config.write_metadata or cover_jpeg:
                        write_id3_tags(
                            temp_output,
                            title=track.title,
                            artist=track.artist,
                            cover_jpeg=cover_jpeg if self.config.embed_thumbnail else None,
                        )
                elif not is_video and self.config.write_metadata:
                    try:
                        from mutagen import File as MutagenFile

                        media = MutagenFile(str(temp_output), easy=True)
                        if media is not None and getattr(media, "tags", None) is not None:
                            media.tags["title"] = [track.title]
                            if track.artist:
                                media.tags["artist"] = [track.artist]
                            media.save()
                    except Exception as exc:
                        logger.debug("Non-MP3 tag write skipped for %s: %s", temp_output.name, exc)

                self._check_cancelled()
                resolved_target_dir = self._resolve_target_output_dir(track)
                final_path = build_safe_output_path(
                    resolved_target_dir,
                    self._build_stem(track),
                    ext=f".{target_ext}",
                )
                file_size = temp_output.stat().st_size

                # Avoid touching an existing (potentially locked) destination from the worker thread.
                staged_path: Optional[Path] = None
                if final_path.exists():
                    staged_path = final_path.with_name(f".{track.video_id}.staged.{target_ext}")
                    shutil.move(str(temp_output), str(staged_path))
                else:
                    shutil.move(str(temp_output), str(final_path))

                if is_video:
                    quality_label = format_video_quality_label(self.config.video_format, self.config.video_quality)
                elif target_ext.lower() == "flac":
                    quality_label = "FLAC · Lossless"
                else:
                    quality_label = f"{self.config.audio_format.upper()} · {self.config.bitrate_kbps} kbps"
                self.progress.emit(track.video_id, 100.0, 0.0, 0)
                self.finished_track.emit(
                    DownloadResult(
                        track=track,
                        final_path=final_path,
                        staged_path=staged_path,
                        file_size_bytes=file_size,
                        audio_format=target_ext,
                        bitrate_kbps=0 if (is_video or target_ext.lower() == "flac") else self.config.bitrate_kbps,
                        media_type="video" if is_video else "audio",
                        quality_label=quality_label,
                    )
                )
        except _DownloadCancelled:
            logger.info("Download cancelled for %s", self.track.video_id)
            self.cancelled.emit(self.track.video_id)
        except Exception as exc:
            logger.exception("Download failed for %s", self.track.video_id)
            classified = classify_ytdlp_error(_iter_exception_messages(exc), fallback=str(exc))
            self.failed.emit(self.track.video_id, classified.message)


class TrackDetailWorker(QThread):
    """On-demand worker fetching full metadata for a single playlist track."""

    detail_ready = pyqtSignal(str, object)  # video_id, TrackInfo
    detail_failed = pyqtSignal(str, str)  # video_id, error_message

    def __init__(
        self,
        track: TrackInfo,
        config: AppConfig,
        app_data_dir: Optional[Path] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self._track = track
        self._config = config
        self._app_data_dir = Path(app_data_dir) if app_data_dir is not None else None

    def run(self) -> None:
        collector = _YtdlpMessageCollector()
        info: Optional[dict[str, Any]] = None
        ext_engine = None
        if self._app_data_dir is not None and self._config.ytdlp_prefer_external_binary:
            from src.core.ytdlp_updater import resolve_active_ytdlp_engine

            candidate = resolve_active_ytdlp_engine(self._app_data_dir, prefer_external=True)
            if candidate.executable_path is not None:
                ext_engine = candidate

        try:
            if ext_engine is not None and ext_engine.executable_path is not None:
                from src.core.ytdlp_subprocess import run_metadata_subprocess

                info, sub_err, sub_warn = run_metadata_subprocess(
                    ext_engine.executable_path,
                    self._track.source_url,
                    self._config,
                    flat_playlist=False,
                )
                collector.errors.extend(sub_err)
                collector.warnings.extend(sub_warn)
            else:
                import yt_dlp

                ydl_opts: dict[str, Any] = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "noplaylist": True,
                    "extract_flat": False,
                    "socket_timeout": 15,
                    "logger": collector,
                }
                _apply_js_runtimes(ydl_opts)
                _apply_browser_cookies(ydl_opts, self._config)
                apply_common_network_opts(ydl_opts, self._config)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(self._track.source_url, download=False)
            if not isinstance(info, dict):
                self.detail_failed.emit(self._track.video_id, tr("err.not_found"))
                return
            enriched = _normalize_track_entry(
                info,
                playlist_id=self._track.playlist_id,
                idx=self._track.playlist_index,
                media_type=self._track.media_type,
                config=self._config,
                playlist_title=self._track.playlist_title,
            )
            if enriched is None:
                self.detail_failed.emit(self._track.video_id, tr("err.not_found"))
                return
            self.detail_ready.emit(self._track.video_id, enriched)
        except Exception as exc:
            classified = classify_ytdlp_error([*collector.errors, *_iter_exception_messages(exc)], fallback=str(exc))
            self.detail_failed.emit(self._track.video_id, classified.message)


class SearchWorker(QThread):
    """Search YouTube via yt-dlp ytsearchN: without downloading."""

    results_ready = pyqtSignal(str, list)  # query, list[TrackInfo]
    error_occurred = pyqtSignal(str)

    def __init__(
        self,
        query: str,
        config: AppConfig,
        limit: int = 10,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self._query = query.strip()
        self._config = config
        self._limit = max(1, min(25, int(limit)))

    def run(self) -> None:
        if not self._query:
            self.error_occurred.emit(tr("err.invalid_url"))
            return
        collector = _YtdlpMessageCollector()
        try:
            import yt_dlp

            ydl_opts: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "extract_flat": True,
                "socket_timeout": 15,
                "logger": collector,
            }
            _apply_js_runtimes(ydl_opts)
            _apply_browser_cookies(ydl_opts, self._config)
            apply_common_network_opts(ydl_opts, self._config)
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"ytsearch{self._limit}:{self._query}", download=False)
            entries = info.get("entries") if isinstance(info, dict) else None
            tracks: list[TrackInfo] = []
            if entries:
                for idx, entry in enumerate(entries, start=1):
                    if not isinstance(entry, dict):
                        continue
                    tr_obj = _normalize_track_entry(
                        entry,
                        idx=idx,
                        media_type=self._config.download_mode,
                        config=self._config,
                        playlist_title=f"Search: {self._query}",
                    )
                    if tr_obj is not None:
                        tracks.append(tr_obj)
            if not tracks:
                self.error_occurred.emit(tr("err.no_valid_tracks"))
                return
            self.results_ready.emit(self._query, tracks)
        except Exception as exc:
            classified = classify_ytdlp_error([*collector.errors, *_iter_exception_messages(exc)], fallback=str(exc))
            self.error_occurred.emit(classified.message)


class StreamUrlWorker(QThread):
    """Resolve a direct playable audio stream URL from yt-dlp for instant preview."""

    stream_ready = pyqtSignal(object, str)  # TrackInfo, direct_stream_url
    error_occurred = pyqtSignal(str)

    def __init__(
        self,
        track: TrackInfo,
        config: AppConfig,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        self._track = track
        self._config = config

    def run(self) -> None:
        collector = _YtdlpMessageCollector()
        try:
            import yt_dlp

            ydl_opts: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "socket_timeout": 15,
                "logger": collector,
            }
            _apply_js_runtimes(ydl_opts)
            _apply_browser_cookies(ydl_opts, self._config)
            apply_common_network_opts(ydl_opts, self._config)
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(self._track.source_url, download=False)
            if not isinstance(info, dict):
                self.error_occurred.emit(tr("err.not_found"))
                return
            stream_url = str(info.get("url") or "").strip()
            if not stream_url.startswith(("http://", "https://")):
                self.error_occurred.emit(tr("err.not_found"))
                return
            self.stream_ready.emit(self._track, stream_url)
        except Exception as exc:
            classified = classify_ytdlp_error([*collector.errors, *_iter_exception_messages(exc)], fallback=str(exc))
            self.error_occurred.emit(classified.message)
