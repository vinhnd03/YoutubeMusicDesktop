from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

VALID_BITRATES = (128, 192, 256, 320)
VALID_THEMES = ("dark", "light")
VALID_LANGUAGES = ("vi", "en")
VALID_MEDIA_MODES = ("audio", "video")
VALID_VIDEO_FORMATS = ("mp4", "mkv", "webm")
VALID_VIDEO_QUALITIES = ("best", "2160", "1440", "1080", "720", "480", "360")
VALID_REPEAT_MODES = ("off", "all", "one")
LOCAL_MEDIA_EXTENSIONS = (".mp3", ".mp4", ".webp")
LOCAL_AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac")


class DownloadStatus(str, Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    CACHED = "cached"
    FAILED = "failed"
    CANCELLED = "cancelled"
    MISSING = "missing"


@dataclass
class AppConfig:
    schema_version: int = 2
    download_mode: str = "audio"
    download_dir: str = "downloads"
    audio_format: str = "mp3"
    bitrate_kbps: int = 192
    embed_thumbnail: bool = True
    crop_thumbnail_square: bool = True
    write_metadata: bool = True
    video_download_dir: str = ""
    video_format: str = "mp4"
    video_quality: str = "1080"
    embed_subtitles: bool = False
    subtitle_langs: str = "vi,en"
    embed_video_thumbnail: bool = True
    embed_video_metadata: bool = True
    filename_template: str = "%(title)s - %(artist)s.%(ext)s"
    theme: str = "dark"
    language: str = "vi"
    volume: int = 80
    audio_output_device_id: str = ""
    autoplay_next: bool = True
    auto_play_after_download: bool = False
    shuffle_enabled: bool = False
    repeat_mode: str = "off"
    local_music_dir: str = ""
    max_concurrent_downloads: int = 1
    cookies_from_browser: Optional[str] = None
    cookies_file: str = ""
    ffmpeg_custom_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        defaults = cls().to_dict()
        merged: dict[str, Any] = {**defaults}
        for key, value in data.items():
            if key in defaults:
                merged[key] = value

        if merged["download_mode"] not in VALID_MEDIA_MODES:
            merged["download_mode"] = defaults["download_mode"]
        if merged["bitrate_kbps"] not in VALID_BITRATES:
            merged["bitrate_kbps"] = defaults["bitrate_kbps"]
        if merged["video_format"] not in VALID_VIDEO_FORMATS:
            merged["video_format"] = defaults["video_format"]
        if str(merged["video_quality"]) not in VALID_VIDEO_QUALITIES:
            merged["video_quality"] = defaults["video_quality"]
        else:
            merged["video_quality"] = str(merged["video_quality"])
        if merged["theme"] not in VALID_THEMES:
            merged["theme"] = defaults["theme"]
        if merged["language"] not in VALID_LANGUAGES:
            merged["language"] = defaults["language"]
        if merged["repeat_mode"] not in VALID_REPEAT_MODES:
            merged["repeat_mode"] = defaults["repeat_mode"]
        merged["autoplay_next"] = bool(merged["autoplay_next"])
        merged["auto_play_after_download"] = bool(merged["auto_play_after_download"])
        merged["shuffle_enabled"] = bool(merged["shuffle_enabled"])
        merged["local_music_dir"] = str(merged["local_music_dir"] or "").strip()
        merged["audio_output_device_id"] = str(merged["audio_output_device_id"] or "").strip()
        merged["subtitle_langs"] = str(merged["subtitle_langs"] or "vi,en").strip() or "vi,en"
        merged["video_download_dir"] = str(merged["video_download_dir"] or "").strip()
        merged["cookies_file"] = str(merged["cookies_file"] or "").strip()
        try:
            merged["volume"] = max(0, min(100, int(merged["volume"])))
        except (TypeError, ValueError):
            merged["volume"] = defaults["volume"]
        try:
            merged["max_concurrent_downloads"] = max(1, min(3, int(merged["max_concurrent_downloads"])))
        except (TypeError, ValueError):
            merged["max_concurrent_downloads"] = 1
        return cls(**merged)

    def resolve_download_dir(self, base_dir: Path) -> Path:
        raw = Path(self.download_dir)
        resolved = raw if raw.is_absolute() else (base_dir / raw)
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved

    def resolve_video_download_dir(self, base_dir: Path) -> Path:
        if not self.video_download_dir.strip():
            return self.resolve_download_dir(base_dir)
        raw = Path(self.video_download_dir.strip())
        resolved = raw if raw.is_absolute() else (base_dir / raw)
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved


@dataclass
class TrackInfo:
    video_id: str
    source_url: str
    title: str
    artist: str = ""
    duration_sec: int = 0
    thumbnail_url: Optional[str] = None
    playlist_id: Optional[str] = None
    playlist_index: Optional[int] = None
    media_type: str = "audio"
    description: str = ""
    view_count: Optional[int] = None
    upload_date: str = ""
    playlist_title: str = ""
    estimated_audio_bytes: Optional[int] = None
    estimated_video_bytes: Optional[int] = None
    resolution_label: str = ""


@dataclass
class DownloadRecord:
    video_id: str
    source_url: str
    title: str
    artist: str
    duration_sec: int
    file_path: str
    file_size_bytes: int
    audio_format: str
    bitrate_kbps: int
    thumbnail_url: Optional[str]
    playlist_id: Optional[str]
    playlist_index: Optional[int]
    status: str
    error_message: Optional[str]
    download_count: int
    play_count: int
    created_at: str
    updated_at: str
    last_played_at: Optional[str]
    id: Optional[int] = None
    media_type: str = "audio"
    quality_label: str = ""


@dataclass
class DownloadTask:
    track: TrackInfo
    status: DownloadStatus = DownloadStatus.PENDING
    progress_percent: float = 0.0
    speed_bps: float = 0.0
    eta_sec: Optional[int] = None
    file_path: Optional[str] = None
    error_message: Optional[str] = None
    force_redownload: bool = False
    auto_play_when_ready: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class PlaylistRecord:
    id: int
    name: str
    created_at: str
    updated_at: str
    item_count: int = 0


@dataclass
class PlaylistItemRecord:
    id: int
    playlist_id: int
    file_path: str
    normalized_path: str
    title: str
    artist: str = ""
    duration_sec: int = 0
    position: int = 0
    added_at: str = ""

    @property
    def track_id(self) -> str:
        return f"local:{self.normalized_path}"

    def to_track_info(self) -> TrackInfo:
        resolved = Path(self.file_path).resolve()
        return TrackInfo(
            video_id=self.track_id,
            source_url=resolved.as_uri(),
            title=self.title or resolved.stem,
            artist=self.artist,
            duration_sec=self.duration_sec,
            media_type="audio",
        )
