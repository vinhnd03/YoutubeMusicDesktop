from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src.core.local_library import normalize_local_path
from src.database.state_repo import StateRepository
from src.utils.paths import get_ffmpeg_path

logger = logging.getLogger("yt_music.loudness")

_INTEGRATED_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", re.IGNORECASE)
_TRUE_PEAK_RE = re.compile(r"\bPeak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", re.IGNORECASE)


def parse_ebur128_summary(stderr_text: str) -> Optional[tuple[float, float]]:
    """Extract (integrated_lufs, true_peak_db) from FFmpeg ebur128 stderr output."""
    if not stderr_text:
        return None
    i_matches = _INTEGRATED_RE.findall(stderr_text)
    if not i_matches:
        return None
    try:
        integrated = float(i_matches[-1])
    except ValueError:
        return None
    # Guard against silence sentinel (-70.0 or lower).
    if integrated <= -65.0 or integrated > 10.0:
        return None
    p_matches = _TRUE_PEAK_RE.findall(stderr_text)
    true_peak = -1.0
    if p_matches:
        try:
            true_peak = float(p_matches[-1])
        except ValueError:
            pass
    return integrated, true_peak


def compute_gain_factor(
    measured_lufs: float,
    target_lufs: float = -14.0,
    min_gain: float = 0.25,
    max_gain: float = 2.0,
) -> float:
    """Compute a clamped linear volume multiplier aligning measured_lufs to target_lufs."""
    diff_db = float(target_lufs) - float(measured_lufs)
    diff_db = max(-24.0, min(12.0, diff_db))
    factor = 10.0 ** (diff_db / 20.0)
    return max(min_gain, min(max_gain, factor))


def measure_file_loudness(file_path: Path | str, ffmpeg_custom_path: str = "") -> Optional[tuple[float, float]]:
    """Run FFmpeg ebur128 analysis on a media file without popping a console window."""
    ffmpeg_path = get_ffmpeg_path(ffmpeg_custom_path)
    target = Path(file_path)
    if ffmpeg_path is None or not target.is_file():
        return None

    cmd = [
        str(ffmpeg_path),
        "-hide_banner",
        "-nostats",
        "-i",
        str(target),
        "-af",
        "ebur128=framelog=quiet",
        "-f",
        "null",
        "-",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=90,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Loudness scan failed for %s: %s", target.name, exc)
        return None
    if proc.returncode != 0:
        return None
    return parse_ebur128_summary(proc.stderr)


class LoudnessScanWorker(QThread):
    """Background worker measuring EBU R128 loudness and persisting to SQLite cache."""

    measured = pyqtSignal(str, float, float)  # normalized_path, integrated_lufs, true_peak_db

    def __init__(
        self,
        file_path: Path | str,
        state_repo: StateRepository,
        ffmpeg_custom_path: str = "",
        parent: Optional[object] = None,
    ) -> None:
        super().__init__(parent)
        self._file_path = Path(file_path)
        self._state_repo = state_repo
        self._ffmpeg_custom_path = ffmpeg_custom_path

    def run(self) -> None:
        if not self._file_path.is_file():
            return
        try:
            mtime = float(self._file_path.stat().st_mtime)
        except OSError:
            return
        file_key = normalize_local_path(self._file_path)
        cached = self._state_repo.get_loudness(file_key, expected_mtime=mtime)
        if cached is not None:
            self.measured.emit(file_key, cached.integrated_lufs, cached.true_peak_db)
            return

        result = measure_file_loudness(self._file_path, self._ffmpeg_custom_path)
        if result is None:
            return
        integrated, true_peak = result
        self._state_repo.save_loudness(file_key, mtime, integrated, true_peak)
        self.measured.emit(file_key, integrated, true_peak)
