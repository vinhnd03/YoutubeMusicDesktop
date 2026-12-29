from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from src.core.models import AppConfig, TrackInfo
from src.utils.paths import get_deno_path

logger = logging.getLogger("yt_music.ytdlp_subprocess")

_PROGRESS_PREFIX = "YTMUSIC_PROG|"
_PROGRESS_TEMPLATE = (
    f"download:{_PROGRESS_PREFIX}"
    "%(progress._percent_str)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
    "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _append_runtime_and_cookie_args(cmd: list[str], config: AppConfig) -> None:
    deno = get_deno_path()
    if deno is not None:
        cmd += ["--js-runtimes", f"deno:{deno}"]
        cmd += ["--remote-components", "ejs:github"]
    cookies_file = (config.cookies_file or "").strip()
    if cookies_file:
        cookie_path = Path(cookies_file).expanduser()
        if not cookie_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy file cookie: {cookie_path}")
        cmd += ["--cookies", str(cookie_path)]
    elif (config.cookies_from_browser or "").strip():
        cmd += ["--cookies-from-browser", config.cookies_from_browser.strip().lower()]
    if config.download_rate_limit_kbps > 0:
        cmd += ["--limit-rate", f"{int(config.download_rate_limit_kbps)}K"]
    proxy = (config.proxy_url or "").strip()
    if proxy:
        cmd += ["--proxy", proxy]


def run_metadata_subprocess(
    binary_path: Path,
    url: str,
    config: AppConfig,
    timeout: int = 60,
    flat_playlist: bool = True,
) -> tuple[Optional[dict[str, Any]], list[str], list[str]]:
    """Run standalone yt-dlp binary to dump single/playlist JSON metadata."""
    cmd = [
        str(binary_path),
        "--dump-single-json",
        "--skip-download",
        "--flat-playlist" if flat_playlist else "--no-playlist",
        "--ignore-errors",
        "--socket-timeout",
        "15",
    ]
    _append_runtime_and_cookie_args(cmd, config)
    cmd.append(url)

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_no_window_flags(),
        timeout=timeout,
    )
    errors: list[str] = []
    warnings: list[str] = []
    for line in (proc.stderr or "").splitlines():
        cleaned = _ANSI_RE.sub("", line).strip()
        if not cleaned:
            continue
        if cleaned.upper().startswith("ERROR:"):
            errors.append(cleaned)
        elif cleaned.upper().startswith("WARNING:"):
            warnings.append(cleaned)

    stdout = (proc.stdout or "").strip()
    info: Optional[dict[str, Any]] = None
    if stdout:
        for candidate in reversed(stdout.splitlines()):
            candidate = candidate.strip()
            if candidate.startswith("{"):
                try:
                    parsed = json.loads(candidate)
                    if isinstance(parsed, dict):
                        info = parsed
                        break
                except json.JSONDecodeError:
                    continue
    return info, errors, warnings


def parse_progress_line(line: str) -> Optional[tuple[float, float, Optional[int]]]:
    if not line.startswith(_PROGRESS_PREFIX):
        return None
    parts = line[len(_PROGRESS_PREFIX) :].split("|")
    if len(parts) < 6:
        return None
    raw_pct, raw_dl, raw_total, raw_est, raw_speed, raw_eta = parts[:6]
    percent = 0.0
    try:
        dl = float(raw_dl) if raw_dl not in ("", "NA", "None") else 0.0
        total = float(raw_total) if raw_total not in ("", "NA", "None") else (
            float(raw_est) if raw_est not in ("", "NA", "None") else 0.0
        )
        if total > 0:
            percent = max(0.0, min(99.0, dl / total * 100.0))
        else:
            pct_clean = raw_pct.strip().rstrip("%")
            if pct_clean and pct_clean not in ("NA", "None"):
                percent = max(0.0, min(99.0, float(pct_clean)))
    except ValueError:
        percent = 0.0

    try:
        speed = float(raw_speed) if raw_speed not in ("", "NA", "None") else 0.0
    except ValueError:
        speed = 0.0

    eta: Optional[int]
    try:
        eta = int(float(raw_eta)) if raw_eta not in ("", "NA", "None") else None
    except ValueError:
        eta = None
    return percent, speed, eta


def run_download_subprocess(
    binary_path: Path,
    track: TrackInfo,
    config: AppConfig,
    temp_dir: Path,
    ffmpeg_dir: Path,
    format_selector: str,
    cancel_event: threading.Event,
    on_progress: Callable[[float, float, Optional[int]], None],
    on_status: Callable[[str], None],
) -> tuple[bool, list[str], list[str], bool]:
    """Run standalone yt-dlp binary download with progress parsing and cooperative cancel.

    Returns (ok, errors, warnings, was_cancelled).
    """
    is_video = track.media_type == "video"
    cmd = [
        str(binary_path),
        "-f",
        format_selector,
        "--ffmpeg-location",
        str(ffmpeg_dir),
        "--no-playlist",
        "--newline",
        "--progress-template",
        _PROGRESS_TEMPLATE,
        "--concurrent-fragments",
        "4",
        "--retries",
        "3",
        "--fragment-retries",
        "3",
        "--socket-timeout",
        "15",
        "-o",
        str(temp_dir / "%(id)s.%(ext)s"),
    ]
    if config.sponsorblock_enabled:
        cats = (config.sponsorblock_categories or "music_offtopic,sponsor,intro,outro").strip()
        cmd += ["--sponsorblock-remove", cats]

    if is_video:
        fmt = config.video_format
        cmd += ["--merge-output-format", fmt]
        if config.embed_video_thumbnail and fmt in ("mp4", "mkv"):
            cmd += ["--write-thumbnail", "--embed-thumbnail"]
        if config.embed_video_metadata:
            cmd += ["--embed-metadata"]
        if config.embed_subtitles and fmt in ("mp4", "mkv"):
            cmd += ["--write-subs", "--embed-subs", "--sub-langs", config.subtitle_langs or "vi,en", "--sub-format", "srt/best"]
    else:
        afmt = (config.audio_format or "mp3").lower()
        cmd += ["-x", "--audio-format", afmt]
        if afmt != "flac":
            cmd += ["--audio-quality", f"{config.bitrate_kbps}K"]
        if config.embed_thumbnail:
            cmd.append("--write-thumbnail")
            if afmt in ("m4a", "flac", "opus"):
                cmd.append("--embed-thumbnail")
        if afmt != "mp3" and config.write_metadata:
            cmd.append("--embed-metadata")
        if config.download_loudnorm_enabled:
            target_lufs = max(-24.0, min(-8.0, float(config.loudness_target_lufs)))
            cmd += ["--postprocessor-args", f"ExtractAudio:-af loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11"]

    _append_runtime_and_cookie_args(cmd, config)
    cmd.append(track.source_url)

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_no_window_flags(),
        bufsize=1,
    )
    errors: list[str] = []
    warnings: list[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            cleaned = _ANSI_RE.sub("", line).strip()
            if not cleaned:
                continue
            if cleaned.upper().startswith("ERROR:"):
                errors.append(cleaned)
            elif cleaned.upper().startswith("WARNING:"):
                warnings.append(cleaned)

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    err_thread.join(timeout=1.0)
                    return False, errors, warnings, True
                line = _ANSI_RE.sub("", raw_line).strip()
                parsed = parse_progress_line(line)
                if parsed is not None:
                    on_progress(*parsed)
                elif "[ExtractAudio]" in line or "[Merger]" in line or "[EmbedThumbnail]" in line:
                    on_progress(99.0, 0.0, 0)
                    on_status("Merging video, subtitles & metadata..." if is_video else "Converting MP3 & embedding cover art...")
        proc.wait()
        err_thread.join(timeout=2.0)
    finally:
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    if cancel_event.is_set():
        return False, errors, warnings, True
    return proc.returncode == 0, errors, warnings, False
