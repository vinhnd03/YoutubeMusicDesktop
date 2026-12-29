from __future__ import annotations

import json
import logging
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src import APP_VERSION
from src.core.local_library import LocalMediaItem
from src.core.models import AppConfig
from src.database.playlist_repo import PlaylistRepository
from src.utils.paths import is_frozen

logger = logging.getLogger("yt_music.maintenance")

_DEFAULT_REPO = "vinhnd03/YoutubeMusicDesktop"
_RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "YTMusicDesktop"


@dataclass
class StorageUsage:
    downloads_bytes: int
    db_bytes: int
    logs_bytes: int


@dataclass
class AppUpdateCheckResult:
    ok: bool
    has_update: bool
    current_version: str
    latest_version: str = ""
    release_url: str = ""
    error: str = ""


def compute_dir_size(path: Path) -> int:
    """Return total byte size of regular files under path safely."""
    if path.is_file():
        try:
            return int(path.stat().st_size)
        except OSError:
            return 0
    if not path.is_dir():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        root_p = Path(root)
        for name in files:
            try:
                total += int((root_p / name).stat().st_size)
            except OSError:
                continue
    return total


def compute_storage_usage(app_data_dir: Path, config: AppConfig) -> StorageUsage:
    """Compute disk usage for downloads, SQLite database (with WAL/SHM), and logs."""
    dl_dir = config.resolve_download_dir(app_data_dir)
    v_dir = config.resolve_video_download_dir(app_data_dir)
    downloads_bytes = compute_dir_size(dl_dir)
    if v_dir.resolve() != dl_dir.resolve():
        downloads_bytes += compute_dir_size(v_dir)

    db_bytes = 0
    for name in ("app.db", "app.db-wal", "app.db-shm"):
        db_bytes += compute_dir_size(app_data_dir / name)

    logs_bytes = compute_dir_size(app_data_dir / "logs") + compute_dir_size(app_data_dir / "log")
    return StorageUsage(
        downloads_bytes=downloads_bytes,
        db_bytes=db_bytes,
        logs_bytes=logs_bytes,
    )


def format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(num_bytes)
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            return f"{val:.0f} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    cleaned = (raw or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in cleaned.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) or (0,)


def check_latest_app_release(
    current_version: str = APP_VERSION,
    repo: str = _DEFAULT_REPO,
    timeout: int = 10,
) -> AppUpdateCheckResult:
    """Query GitHub Releases API for a newer version of the desktop application."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"YTMusicDesktop/{current_version}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return AppUpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error=str(exc),
        )

    tag = str(payload.get("tag_name") or "").strip()
    html_url = str(payload.get("html_url") or f"https://github.com/{repo}/releases").strip()
    latest_ver = tag.lstrip("vV")
    if not latest_ver:
        return AppUpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="Empty release tag from GitHub API",
        )
    has_update = _parse_version_tuple(latest_ver) > _parse_version_tuple(current_version)
    return AppUpdateCheckResult(
        ok=True,
        has_update=has_update,
        current_version=current_version,
        latest_version=latest_ver,
        release_url=html_url,
    )


class AppReleaseCheckWorker(QThread):
    completed = pyqtSignal(object)  # AppUpdateCheckResult

    def __init__(self, current_version: str = APP_VERSION, parent: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._current_version = current_version

    def run(self) -> None:
        self.completed.emit(check_latest_app_release(self._current_version))


def export_backup_json(
    target_path: Path,
    config: AppConfig,
    playlist_repo: PlaylistRepository,
) -> Path:
    """Export AppConfig and all local playlists to a single UTF-8 JSON file atomically."""
    playlists_payload: list[dict[str, Any]] = []
    for pl in playlist_repo.list_playlists():
        items = playlist_repo.list_items(pl.id)
        playlists_payload.append(
            {
                "name": pl.name,
                "items": [
                    {
                        "file_path": item.file_path,
                        "title": item.title,
                        "artist": item.artist,
                        "duration_sec": item.duration_sec,
                    }
                    for item in items
                ],
            }
        )
    payload = {
        "backup_version": 1,
        "app_version": APP_VERSION,
        "config": config.to_dict(),
        "playlists": playlists_payload,
    }
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, dest)
    return dest


def import_backup_json(
    source_path: Path,
    playlist_repo: PlaylistRepository,
) -> tuple[Optional[AppConfig], int, int]:
    """Import AppConfig and playlists from a backup JSON file.

    Returns (restored_config_or_none, playlists_created, items_added).
    """
    raw = json.loads(Path(source_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Backup file must contain a JSON object.")
    cfg_data = raw.get("config")
    restored_config = AppConfig.from_dict(cfg_data) if isinstance(cfg_data, dict) else None

    playlists_created = 0
    items_added = 0
    raw_playlists = raw.get("playlists")
    if isinstance(raw_playlists, list):
        existing_by_name = {pl.name.casefold(): pl for pl in playlist_repo.list_playlists()}
        for entry in raw_playlists:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            pl = existing_by_name.get(name.casefold())
            if pl is None:
                try:
                    pl = playlist_repo.create_playlist(name)
                    existing_by_name[name.casefold()] = pl
                    playlists_created += 1
                except ValueError:
                    continue
            raw_items = entry.get("items")
            if isinstance(raw_items, list):
                media_items: list[LocalMediaItem] = []
                for it in raw_items:
                    if not isinstance(it, dict):
                        continue
                    fp = str(it.get("file_path") or "").strip()
                    if not fp:
                        continue
                    p = Path(fp)
                    media_items.append(
                        LocalMediaItem(
                            path=fp,
                            file_name=p.name,
                            title=str(it.get("title") or p.stem),
                            artist=str(it.get("artist") or ""),
                            duration_sec=int(it.get("duration_sec") or 0),
                            file_size_bytes=0,
                            extension=p.suffix.lower(),
                            media_type="audio",
                            modified_at=0.0,
                        )
                    )
                if media_items:
                    added, _skipped = playlist_repo.add_items(pl.id, media_items)
                    items_added += added
    return restored_config, playlists_created, items_added


def set_windows_startup(enabled: bool) -> bool:
    """Toggle launch-on-login entry in HKCU\\...\\Run (Windows only)."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if is_frozen():
                    cmd = f'"{Path(sys.executable).resolve()}" --minimized'
                else:
                    script = Path(__file__).resolve().parents[2] / "main.py"
                    cmd = f'"{Path(sys.executable).resolve()}" "{script}" --minimized'
                winreg.SetValueEx(key, _RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        logger.warning("Failed to update Windows startup registry: %s", exc)
        return False
