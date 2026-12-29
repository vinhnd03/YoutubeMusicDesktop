from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src import APP_VERSION
from src.utils.paths import get_external_ytdlp_path, is_frozen

logger = logging.getLogger("yt_music.ytdlp_updater")

_LATEST_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
_USER_AGENT = f"YTMusicDesktop/{APP_VERSION}"
_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass
class YtdlpEngineInfo:
    version: str
    source: str  # "bundled" | "external" | "venv"
    executable_path: Optional[Path] = None


@dataclass
class YtdlpUpdateResult:
    ok: bool
    message: str
    old_version: str = ""
    new_version: str = ""
    restart_required: bool = False
    source: str = ""


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def parse_version_tuple(raw: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", str(raw or ""))]
    return tuple(nums) if nums else (0,)


def is_version_newer(candidate: str, current: str) -> bool:
    c_tuple = parse_version_tuple(candidate)
    cur_tuple = parse_version_tuple(current)
    max_len = max(len(c_tuple), len(cur_tuple))
    c_pad = c_tuple + (0,) * (max_len - len(c_tuple))
    cur_pad = cur_tuple + (0,) * (max_len - len(cur_tuple))
    return c_pad > cur_pad


def get_bundled_ytdlp_version() -> str:
    try:
        import yt_dlp.version

        return str(yt_dlp.version.__version__)
    except Exception:
        return "unknown"


def get_binary_ytdlp_version(binary_path: Path) -> Optional[str]:
    if not binary_path.is_file():
        return None
    try:
        proc = subprocess.run(
            [str(binary_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
            timeout=10,
        )
        if proc.returncode == 0:
            return proc.stdout.strip().splitlines()[0].strip()
    except (OSError, IndexError, subprocess.SubprocessError) as exc:
        logger.debug("Failed probing yt-dlp binary version: %s", exc)
    return None


def resolve_active_ytdlp_engine(app_data_dir: Path, prefer_external: bool = True) -> YtdlpEngineInfo:
    """Determine whether bundled Python yt_dlp or an updated standalone binary should run."""
    bundled_ver = get_bundled_ytdlp_version()
    ext_path = get_external_ytdlp_path(app_data_dir)
    if prefer_external and ext_path.is_file():
        ext_ver = get_binary_ytdlp_version(ext_path)
        if ext_ver and (bundled_ver == "unknown" or is_version_newer(ext_ver, bundled_ver)):
            return YtdlpEngineInfo(version=ext_ver, source="external", executable_path=ext_path)
    return YtdlpEngineInfo(
        version=bundled_ver,
        source="bundled" if is_frozen() else "venv",
        executable_path=None,
    )


def parse_sha256sums(sums_text: str, filename: str = "yt-dlp.exe") -> Optional[str]:
    target = filename.lower()
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1].lstrip("*").lower() == target:
            digest = parts[0].strip().lower()
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                return digest
    return None


def compute_sha256(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _download_to_path(url: str, destination: Path, timeout: int = 60) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, destination.open("wb") as out:
        for chunk in iter(lambda: resp.read(256 * 1024), b""):
            out.write(chunk)


def update_ytdlp_source() -> YtdlpUpdateResult:
    old_ver = get_bundled_ytdlp_version()
    cmd = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "yt-dlp-ejs"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return YtdlpUpdateResult(ok=False, message=str(exc), old_version=old_ver, source="venv")

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        return YtdlpUpdateResult(
            ok=False,
            message=err[-600:] if err else f"pip exited with code {proc.returncode}",
            old_version=old_ver,
            source="venv",
        )

    # Probe updated package version in a fresh subprocess so cached sys.modules doesn't mislead.
    new_ver = old_ver
    try:
        probe = subprocess.run(
            [sys.executable, "-c", "import yt_dlp.version; print(yt_dlp.version.__version__)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
            timeout=10,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            new_ver = probe.stdout.strip()
    except Exception:
        pass

    changed = new_ver != old_ver
    return YtdlpUpdateResult(
        ok=True,
        message=f"Updated yt-dlp: {old_ver} -> {new_ver}" if changed else f"yt-dlp is already up to date ({new_ver}).",
        old_version=old_ver,
        new_version=new_ver,
        restart_required=changed,
        source="venv",
    )


def update_ytdlp_binary(app_data_dir: Path) -> YtdlpUpdateResult:
    """Download and SHA-256 verify official yt-dlp.exe into <app_data_dir>/bin/."""
    target_path = get_external_ytdlp_path(app_data_dir)
    current = resolve_active_ytdlp_engine(app_data_dir, prefer_external=True)
    old_ver = current.version

    try:
        req = urllib.request.Request(
            _LATEST_RELEASE_API,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            release = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return YtdlpUpdateResult(
            ok=False,
            message=f"Could not check latest yt-dlp release: {exc}",
            old_version=old_ver,
            source="external",
        )

    tag = str(release.get("tag_name") or "").strip()
    if tag and old_ver != "unknown" and not is_version_newer(tag, old_ver):
        return YtdlpUpdateResult(
            ok=True,
            message=f"yt-dlp is already up to date ({old_ver}).",
            old_version=old_ver,
            new_version=old_ver,
            source=current.source,
        )

    assets = release.get("assets") or []
    asset_name = "yt-dlp.exe" if os.name == "nt" else "yt-dlp"
    bin_url = ""
    sums_url = ""
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower() == asset_name.lower():
            bin_url = url
        elif name.lower() == "sha2-256sums":
            sums_url = url

    if not bin_url or not sums_url:
        return YtdlpUpdateResult(
            ok=False,
            message="Official yt-dlp release assets or SHA2-256SUMS missing.",
            old_version=old_ver,
            source="external",
        )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_bin: Optional[Path] = None
    tmp_sums: Optional[Path] = None
    try:
        fd_s, sums_name = tempfile.mkstemp(prefix=".ytdlp_sums_", dir=str(target_path.parent))
        os.close(fd_s)
        tmp_sums = Path(sums_name)
        _download_to_path(sums_url, tmp_sums, timeout=30)
        expected_sha = parse_sha256sums(tmp_sums.read_text(encoding="utf-8", errors="replace"), asset_name)
        if not expected_sha:
            return YtdlpUpdateResult(
                ok=False,
                message=f"Could not find SHA-256 checksum for {asset_name}.",
                old_version=old_ver,
                source="external",
            )

        fd_b, bin_name = tempfile.mkstemp(prefix=".ytdlp_bin_", suffix=".tmp", dir=str(target_path.parent))
        os.close(fd_b)
        tmp_bin = Path(bin_name)
        _download_to_path(bin_url, tmp_bin, timeout=180)
        actual_sha = compute_sha256(tmp_bin)
        if actual_sha != expected_sha:
            return YtdlpUpdateResult(
                ok=False,
                message=f"SHA-256 mismatch (expected {expected_sha[:12]}..., got {actual_sha[:12]}...). Update aborted.",
                old_version=old_ver,
                source="external",
            )

        if os.name != "nt":
            os.chmod(tmp_bin, 0o755)
        os.replace(tmp_bin, target_path)
        tmp_bin = None
        new_ver = get_binary_ytdlp_version(target_path) or tag
        return YtdlpUpdateResult(
            ok=True,
            message=f"Updated yt-dlp binary: {old_ver} -> {new_ver}",
            old_version=old_ver,
            new_version=new_ver,
            restart_required=False,
            source="external",
        )
    except Exception as exc:
        return YtdlpUpdateResult(
            ok=False,
            message=f"Failed updating yt-dlp binary: {exc}",
            old_version=old_ver,
            source="external",
        )
    finally:
        for leftover in (tmp_bin, tmp_sums):
            if leftover is not None and leftover.exists():
                try:
                    leftover.unlink()
                except OSError:
                    pass


class YtdlpUpdateWorker(QThread):
    """Background worker updating yt-dlp via pip (source) or verified yt-dlp.exe (frozen)."""

    completed = pyqtSignal(object)  # YtdlpUpdateResult

    def __init__(self, app_data_dir: Path, parent: Optional[object] = None) -> None:
        super().__init__(parent)
        self._app_data_dir = Path(app_data_dir)

    def run(self) -> None:
        if is_frozen():
            result = update_ytdlp_binary(self._app_data_dir)
        else:
            result = update_ytdlp_source()
        self.completed.emit(result)
