from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QCoreApplication, QObject, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioDevice, QAudioOutput, QMediaDevices, QMediaPlayer

from src.core.eq_audio_engine import EqAudioEngine
from src.core.models import EQ_FREQUENCIES_HZ, TrackInfo
from src.utils.paths import get_ffmpeg_path

logger = logging.getLogger("yt_music.player")


def audio_device_id(device: QAudioDevice) -> str:
    """Return a stable UTF-8 string identifier for a Qt audio device."""
    return bytes(device.id()).decode("utf-8", "replace")


def list_audio_output_devices() -> list[tuple[str, str, bool]]:
    """Return available audio output devices as (id, description, is_default)."""
    default_id = audio_device_id(QMediaDevices.defaultAudioOutput())
    devices: list[tuple[str, str, bool]] = []
    for dev in QMediaDevices.audioOutputs():
        if dev.isNull():
            continue
        dev_id = audio_device_id(dev)
        devices.append((dev_id, dev.description(), bool(default_id and dev_id == default_id)))
    return devices


class AudioPlayer(QObject):
    """Unified QMediaPlayer + optional VideoOutput + FFmpeg EQ engine wrapper.

    Guarantees Windows-safe file handle release and deferred resume seeking.
    """

    position_changed = pyqtSignal(int)
    duration_changed = pyqtSignal(int)
    playback_state_changed = pyqtSignal(QMediaPlayer.PlaybackState)
    track_changed = pyqtSignal(object)  # TrackInfo | None
    track_ended = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(
        self,
        initial_volume: int = 80,
        initial_output_device_id: str = "",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._audio_output = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio_output)
        self._media_devices = QMediaDevices(self)
        self._selected_output_device_id = (initial_output_device_id or "").strip()

        self._eq_engine = EqAudioEngine(parent=self)
        self._eq_enabled = False
        self._eq_bands_db: list[float] = [0.0] * len(EQ_FREQUENCIES_HZ)
        self._ffmpeg_custom_path = ""
        self._loudness_gain_factor = 1.0
        self._user_volume_percent = max(0, min(100, int(initial_volume)))
        self._using_eq = False
        self._is_streaming = False
        self._playback_rate = 1.0
        self._pending_resume_seek_ms: Optional[int] = None
        self._video_widget: Optional[object] = None

        self._current_path: Optional[Path] = None
        self._current_track: Optional[TrackInfo] = None

        self.set_volume(self._user_volume_percent)
        self._apply_output_device()

        self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)
        self._player.positionChanged.connect(self._on_qt_position_changed)
        self._player.durationChanged.connect(self._on_qt_duration_changed)
        self._player.playbackStateChanged.connect(self._on_qt_state_changed)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.errorOccurred.connect(self._on_error)

        self._eq_engine.position_changed.connect(self._on_eq_position_changed)
        self._eq_engine.duration_changed.connect(self._on_eq_duration_changed)
        self._eq_engine.playing_state_changed.connect(self._on_eq_playing_state_changed)
        self._eq_engine.track_ended.connect(self._on_eq_track_ended)
        self._eq_engine.error_occurred.connect(self._on_eq_error)

    @property
    def current_path(self) -> Optional[Path]:
        return self._current_path

    @property
    def current_track(self) -> Optional[TrackInfo]:
        return self._current_track

    @property
    def is_playing(self) -> bool:
        if self._using_eq:
            return self._eq_engine.is_playing
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    @property
    def audio_output_device_id(self) -> str:
        return self._selected_output_device_id

    @property
    def using_eq_engine(self) -> bool:
        return self._using_eq

    @property
    def loudness_gain_factor(self) -> float:
        return self._loudness_gain_factor

    def position_ms(self) -> int:
        if self._using_eq:
            return self._eq_engine.current_position_ms
        return max(0, int(self._player.position()))

    def duration_ms(self) -> int:
        if self._using_eq:
            return max(0, int(self._eq_engine._duration_ms))
        return max(0, int(self._player.duration()))

    def set_video_output(self, video_widget: Optional[object]) -> None:
        self._video_widget = video_widget
        self._player.setVideoOutput(video_widget)

    def active_output_device_description(self) -> str:
        dev = self._audio_output.device()
        return "" if dev.isNull() else dev.description()

    def set_output_device(self, device_id: str = "") -> bool:
        """Select a specific output device id, or '' to follow the system default."""
        self._selected_output_device_id = (device_id or "").strip()
        return self._apply_output_device()

    def set_loudness_gain(self, gain_factor: float) -> None:
        """Apply a linear loudness multiplier immediately without re-encoding."""
        self._loudness_gain_factor = max(0.25, min(2.0, float(gain_factor)))
        self._apply_effective_volume()
        if self._using_eq:
            target, _ = self._resolve_target_device()
            self._eq_engine.configure(
                self._eq_bands_db,
                volume=self._user_volume_percent / 100.0,
                gain_factor=self._loudness_gain_factor,
                playback_rate=self._playback_rate,
                device=target,
                ffmpeg_custom_path=self._ffmpeg_custom_path,
                restart_if_active=True,
            )

    def set_eq_settings(
        self,
        enabled: bool,
        bands_db: list[float] | tuple[float, ...],
        ffmpeg_custom_path: str = "",
    ) -> None:
        was_enabled = self._eq_enabled
        self._eq_enabled = bool(enabled)
        self._ffmpeg_custom_path = ffmpeg_custom_path
        cleaned = [max(-12.0, min(12.0, float(v))) for v in bands_db][: len(EQ_FREQUENCIES_HZ)]
        while len(cleaned) < len(EQ_FREQUENCIES_HZ):
            cleaned.append(0.0)
        self._eq_bands_db = cleaned

        target, _ = self._resolve_target_device()
        self._eq_engine.configure(
            self._eq_bands_db,
            volume=self._user_volume_percent / 100.0,
            gain_factor=self._loudness_gain_factor,
            playback_rate=self._playback_rate,
            device=target,
            ffmpeg_custom_path=self._ffmpeg_custom_path,
            restart_if_active=self._using_eq and self._eq_enabled,
        )

        # Seamlessly switch engines for an actively loaded audio file when toggled.
        if (
            self._current_path is not None
            and self._current_track is not None
            and self._current_track.media_type == "audio"
            and was_enabled != self._eq_enabled
        ):
            pos = self.position_ms()
            playing = self.is_playing
            track = self._current_track
            path = self._current_path
            if playing:
                self.load_and_play(path, track, start_position_ms=pos)
            else:
                self.load_paused_at(path, track, position_ms=pos)

    def _should_use_eq_for(self, track: Optional[TrackInfo]) -> bool:
        if not self._eq_enabled:
            return False
        if track is not None and track.media_type == "video":
            return False
        return get_ffmpeg_path(self._ffmpeg_custom_path) is not None

    def _resolve_target_device(self) -> tuple[QAudioDevice, bool]:
        if not self._selected_output_device_id:
            return QMediaDevices.defaultAudioOutput(), True
        for dev in QMediaDevices.audioOutputs():
            if not dev.isNull() and audio_device_id(dev) == self._selected_output_device_id:
                return dev, True
        return QMediaDevices.defaultAudioOutput(), False

    def _apply_output_device(self) -> bool:
        target, matched = self._resolve_target_device()
        if target.isNull():
            return False
        current = self._audio_output.device()
        if current.isNull() or audio_device_id(current) != audio_device_id(target):
            self._audio_output.setDevice(target)
            logger.info(
                "Audio output device switched to: %s (matched=%s)",
                target.description(),
                matched,
            )
        self._eq_engine.set_device(target)
        if not matched:
            logger.warning(
                "Saved audio output device '%s' not found; falling back to '%s'",
                self._selected_output_device_id,
                target.description(),
            )
        return matched

    def _apply_effective_volume(self) -> None:
        base = self._user_volume_percent / 100.0
        if self._using_eq:
            self._eq_engine.set_volume(base)
        effective = max(0.0, min(1.0, base * self._loudness_gain_factor))
        self._audio_output.setVolume(effective)

    def _on_audio_outputs_changed(self) -> None:
        self._apply_output_device()

    def load_and_play(
        self,
        file_path: Path | str,
        track: Optional[TrackInfo] = None,
        start_position_ms: int = 0,
    ) -> bool:
        return self._load_media(file_path, track=track, start_position_ms=start_position_ms, autoplay=True)

    def load_paused_at(
        self,
        file_path: Path | str,
        track: Optional[TrackInfo] = None,
        position_ms: int = 0,
    ) -> bool:
        return self._load_media(file_path, track=track, start_position_ms=position_ms, autoplay=False)

    def _load_media(
        self,
        file_path: Path | str,
        track: Optional[TrackInfo] = None,
        start_position_ms: int = 0,
        autoplay: bool = True,
    ) -> bool:
        target = Path(file_path).resolve()
        if not target.is_file():
            self.error_occurred.emit(f"Media file not found: {target.name}")
            return False

        self.stop_and_unload(emit_clear=False)
        self._apply_output_device()
        self._current_path = target
        self._current_track = track
        safe_pos = max(0, int(start_position_ms))

        if self._should_use_eq_for(track):
            dev, _ = self._resolve_target_device()
            self._using_eq = True
            self._eq_engine.configure(
                self._eq_bands_db,
                volume=self._user_volume_percent / 100.0,
                gain_factor=self._loudness_gain_factor,
                playback_rate=self._playback_rate,
                device=dev,
                ffmpeg_custom_path=self._ffmpeg_custom_path,
                restart_if_active=False,
            )
            if self._eq_engine.load(target, start_position_ms=safe_pos, autoplay=autoplay):
                self.track_changed.emit(track)
                logger.info("Playing (EQ): %s @ %dms (autoplay=%s)", target.name, safe_pos, autoplay)
                return True
            # Fallback to direct QMediaPlayer on EQ start error.
            self._using_eq = False

        self._using_eq = False
        self._apply_effective_volume()
        self._pending_resume_seek_ms = safe_pos if safe_pos > 0 else None
        self._player.setPlaybackRate(self._playback_rate)
        self._player.setSource(QUrl.fromLocalFile(str(target)))
        if autoplay:
            self._player.play()
        else:
            self._player.pause()
            self.position_changed.emit(safe_pos)
            self.playback_state_changed.emit(QMediaPlayer.PlaybackState.PausedState)
        self.track_changed.emit(track)
        logger.info("Playing: %s @ %dms (autoplay=%s)", target.name, safe_pos, autoplay)
        return True

    def load_stream_url(self, stream_url: str, track: TrackInfo) -> bool:
        """Stream a remote HTTP/HTTPS audio URL directly without downloading."""
        cleaned = (stream_url or "").strip()
        if not cleaned.startswith(("http://", "https://")):
            self.error_occurred.emit("Invalid stream URL")
            return False
        self.stop_and_unload(emit_clear=False)
        self._apply_output_device()
        self._using_eq = False
        self._is_streaming = True
        self._current_path = None
        self._current_track = track
        self._apply_effective_volume()
        self._player.setPlaybackRate(self._playback_rate)
        self._player.setSource(QUrl(cleaned))
        self._player.play()
        self.track_changed.emit(track)
        logger.info("Streaming preview: %s", track.title)
        return True

    def toggle_play_pause(self) -> None:
        if self._current_path is None and not self._is_streaming:
            return
        if self._using_eq:
            if self._eq_engine.is_playing:
                self._eq_engine.pause()
            else:
                self._eq_engine.play()
            return
        if self.is_playing:
            self._player.pause()
        else:
            self._player.play()

    def pause(self) -> None:
        if self._current_path is None and not self._is_streaming:
            return
        if self._using_eq:
            self._eq_engine.pause()
        else:
            self._player.pause()

    def stop(self) -> None:
        if self._using_eq:
            self._eq_engine.stop()
        else:
            self._player.stop()

    def stop_and_unload(self, emit_clear: bool = True, flush_events: bool = True) -> None:
        """Stop playback and clear source URL to release OS file locks on Windows."""
        self._pending_resume_seek_ms = None
        self._eq_engine.stop_and_unload()
        self._using_eq = False
        self._player.stop()
        self._player.setSource(QUrl())
        self._current_path = None
        self._current_track = None
        self._is_streaming = False
        if flush_events:
            QCoreApplication.processEvents()
        if emit_clear:
            self.position_changed.emit(0)
            self.duration_changed.emit(0)
            self.track_changed.emit(None)

    def release_if_active(self, target_path: Path | str) -> bool:
        """Release file lock if target_path matches the currently loaded media file."""
        if self._current_path is None:
            return False
        norm_current = os.path.normcase(str(self._current_path.resolve()))
        norm_target = os.path.normcase(str(Path(target_path).resolve()))
        if norm_current == norm_target:
            logger.info("Releasing active media handle for %s", target_path)
            self.stop_and_unload()
            return True
        return False

    def seek(self, position_ms: int) -> None:
        target = max(0, int(position_ms))
        if self._using_eq:
            self._eq_engine.seek(target)
        else:
            self._pending_resume_seek_ms = None
            self._player.setPosition(target)

    def seek_relative(self, delta_ms: int) -> None:
        duration = self.duration_ms()
        target = self.position_ms() + int(delta_ms)
        if duration > 0:
            target = min(duration, target)
        self.seek(max(0, target))

    def set_volume(self, volume_percent: int) -> None:
        self._user_volume_percent = max(0, min(100, int(volume_percent)))
        self._apply_effective_volume()

    def volume(self) -> int:
        return self._user_volume_percent

    def set_playback_rate(self, rate: float) -> None:
        clamped = max(0.5, min(2.5, float(rate)))
        self._playback_rate = clamped
        self._player.setPlaybackRate(clamped)
        if self._using_eq:
            target, _ = self._resolve_target_device()
            self._eq_engine.configure(
                self._eq_bands_db,
                volume=self._user_volume_percent / 100.0,
                gain_factor=self._loudness_gain_factor,
                playback_rate=clamped,
                device=target,
                ffmpeg_custom_path=self._ffmpeg_custom_path,
                restart_if_active=True,
            )

    def playback_rate(self) -> float:
        return self._playback_rate

    def _on_qt_position_changed(self, pos: int) -> None:
        if not self._using_eq:
            self.position_changed.emit(pos)

    def _on_qt_duration_changed(self, dur: int) -> None:
        if not self._using_eq:
            self.duration_changed.emit(dur)

    def _on_qt_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        if not self._using_eq:
            self.playback_state_changed.emit(state)

    def _on_eq_position_changed(self, pos: int) -> None:
        if self._using_eq:
            self.position_changed.emit(pos)

    def _on_eq_duration_changed(self, dur: int) -> None:
        if self._using_eq:
            self.duration_changed.emit(dur)

    def _on_eq_playing_state_changed(self, playing: bool) -> None:
        if self._using_eq:
            state = QMediaPlayer.PlaybackState.PlayingState if playing else QMediaPlayer.PlaybackState.PausedState
            self.playback_state_changed.emit(state)

    def _on_eq_track_ended(self) -> None:
        if self._using_eq:
            self.track_ended.emit()

    def _on_eq_error(self, message: str) -> None:
        logger.warning("EQ engine error (%s); falling back to QMediaPlayer.", message)
        path = self._current_path
        track = self._current_track
        pos = self._eq_engine.current_position_ms
        self._eq_engine.stop_and_unload()
        self._using_eq = False
        self.error_occurred.emit(message)
        if path is not None and path.is_file():
            self._apply_effective_volume()
            self._pending_resume_seek_ms = pos if pos > 0 else None
            self._player.setSource(QUrl.fromLocalFile(str(path)))
            self._player.pause()

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if self._using_eq:
            return
        if (
            status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
            and self._pending_resume_seek_ms is not None
        ):
            target = self._pending_resume_seek_ms
            self._pending_resume_seek_ms = None
            dur = self._player.duration()
            if dur > 0:
                target = min(target, max(0, dur - 500))
            self._player.setPosition(target)
            self.position_changed.emit(target)
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.track_ended.emit()

    def _on_error(self, error: QMediaPlayer.Error, error_string: str) -> None:
        if not self._using_eq and error != QMediaPlayer.Error.NoError:
            message = error_string or "Unknown media playback error."
            logger.error("QMediaPlayer error (%s): %s", error, message)
            self.error_occurred.emit(message)
