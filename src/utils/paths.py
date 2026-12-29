from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional

APP_NAME = "YTMusicDesktop"


def is_frozen() -> bool:
    """Return True when running from a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_root() -> Path:
    """Return the root directory containing bundled read-only resources."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and meipass:
        return Path(meipass)
    return get_project_root()


def get_project_root() -> Path:
    """Return the project root directory (source mode) or executable dir (frozen)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_app_data_dir(portable: bool = True) -> Path:
    """Return directory for writable user data (config.json, app.db, logs)."""
    if portable:
        base = get_project_root()
    else:
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) / APP_NAME if appdata else Path.home() / f".{APP_NAME.lower()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_resource_path(relative_path: str) -> Path:
    """Resolve a read-only resource under src/resources/ or bundled resources/."""
    rel = Path(relative_path)
    if is_frozen():
        bundled = get_bundle_root() / "resources" / rel
        if bundled.exists():
            return bundled
    return get_bundle_root() / "src" / "resources" / rel


def get_style_path(theme: str) -> Path:
    """Resolve QSS stylesheet path for 'dark' or 'light' theme."""
    safe_theme = "light" if theme == "light" else "dark"
    filename = f"{safe_theme}.qss"
    if is_frozen():
        bundled = get_bundle_root() / "styles" / filename
        if bundled.exists():
            return bundled
    return get_bundle_root() / "src" / "ui" / "styles" / filename


def _ffmpeg_name() -> str:
    return "ffmpeg.exe" if os.name == "nt" else "ffmpeg"


def _ffprobe_name() -> str:
    return "ffprobe.exe" if os.name == "nt" else "ffprobe"


def _resolve_custom_ffmpeg_dir(custom_path: str) -> Optional[Path]:
    if not custom_path:
        return None
    candidate = Path(custom_path).expanduser()
    exe_name = _ffmpeg_name()
    if candidate.is_file() and candidate.name.lower() == exe_name.lower():
        return candidate.parent
    if candidate.is_dir() and (candidate / exe_name).is_file():
        return candidate
    return None


def get_ffmpeg_dir(custom_path: str = "") -> Optional[Path]:
    """Locate the directory containing ffmpeg executable in priority order."""
    custom_dir = _resolve_custom_ffmpeg_dir(custom_path)
    if custom_dir is not None:
        return custom_dir

    exe_name = _ffmpeg_name()
    candidates: list[Path] = []
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "tool")
        candidates.append(Path(sys.executable).resolve().parent / "tool")
    else:
        candidates.append(get_project_root() / "tool")

    for directory in candidates:
        if (directory / exe_name).is_file():
            return directory

    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        return Path(which_ffmpeg).resolve().parent
    return None


def get_ffmpeg_path(custom_path: str = "") -> Optional[Path]:
    """Return full path to ffmpeg executable, or None if unavailable."""
    directory = get_ffmpeg_dir(custom_path)
    if directory is None:
        return None
    candidate = directory / _ffmpeg_name()
    return candidate if candidate.is_file() else None


def get_ffprobe_path(custom_path: str = "") -> Optional[Path]:
    """Return full path to ffprobe executable, or None if unavailable."""
    directory = get_ffmpeg_dir(custom_path)
    if directory is None:
        return None
    candidate = directory / _ffprobe_name()
    return candidate if candidate.is_file() else None


def _deno_name() -> str:
    return "deno.exe" if os.name == "nt" else "deno"


def get_deno_path() -> Optional[Path]:
    """Locate bundled or system Deno executable for yt-dlp JS challenges."""
    exe_name = _deno_name()
    candidates: list[Path] = []
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "tool" / exe_name)
        candidates.append(Path(sys.executable).resolve().parent / "tool" / exe_name)
    else:
        candidates.append(get_project_root() / "tool" / exe_name)

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    which_deno = shutil.which("deno")
    if which_deno:
        return Path(which_deno).resolve()
    return None


def get_external_ytdlp_path(app_data_dir: Path) -> Path:
    """Return writable path for user-updated standalone yt-dlp executable."""
    exe_name = "yt-dlp.exe" if os.name == "nt" else "yt-dlp"
    return Path(app_data_dir) / "bin" / exe_name


def get_lyrics_cache_dir(app_data_dir: Path) -> Path:
    """Return writable cache directory for fetched lyrics files."""
    cache_dir = Path(app_data_dir) / "lyrics_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def get_yt_auth_profile_dir(app_data_dir: Path) -> Path:
    """Return dedicated Chromium user-data-dir used for 1-click YouTube cookie export."""
    return Path(app_data_dir) / "yt_auth_profile"


def get_cookies_txt_path(app_data_dir: Path) -> Path:
    """Return default writable path for exported Netscape cookies.txt."""
    return Path(app_data_dir) / "cookies.txt"

