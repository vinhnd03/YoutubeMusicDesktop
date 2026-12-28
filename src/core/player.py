from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QCoreApplication, QObject, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioDevice, QAudioOutput, QMediaDevices, QMediaPlayer

from src.core.models import TrackInfo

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
    """QMediaPlayer + QAudioOutput wrapper with Windows-safe file handle release."""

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

        self._current_path: Optional[Path] = None
        self._current_track: Optional[TrackInfo] = None

        self.set_volume(initial_volume)
        self._apply_output_device()

        self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)
        self._player.positionChanged.connect(self.position_changed.emit)
        self._player.durationChanged.connect(self.duration_changed.emit)
        self._player.playbackStateChanged.connect(self.playback_state_changed.emit)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.errorOccurred.connect(self._on_error)

    @property
    def current_path(self) -> Optional[Path]:
        return self._current_path

    @property
    def current_track(self) -> Optional[TrackInfo]:
        return self._current_track

    @property
    def is_playing(self) -> bool:
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    @property
    def audio_output_device_id(self) -> str:
        return self._selected_output_device_id

    def active_output_device_description(self) -> str:
        dev = self._audio_output.device()
        return "" if dev.isNull() else dev.description()

    def set_output_device(self, device_id: str = "") -> bool:
        """Select a specific output device id, or '' to follow the system default."""
        self._selected_output_device_id = (device_id or "").strip()
        return self._apply_output_device()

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
        if not matched:
            logger.warning(
                "Saved audio output device '%s' not found; falling back to '%s'",
                self._selected_output_device_id,
                target.description(),
            )
        return matched

    def _on_audio_outputs_changed(self) -> None:
        self._apply_output_device()

    def load_and_play(self, file_path: Path | str, track: Optional[TrackInfo] = None) -> bool:
        target = Path(file_path).resolve()
        if not target.is_file():
            self.error_occurred.emit(f"Không tìm thấy file nhạc: {target.name}")
            return False

        self.stop_and_unload(emit_clear=False)
        self._apply_output_device()
        self._current_path = target
        self._current_track = track
        self._player.setSource(QUrl.fromLocalFile(str(target)))
        self._player.play()
        self.track_changed.emit(track)
        logger.info("Playing: %s", target.name)
        return True

    def toggle_play_pause(self) -> None:
        if self._current_path is None:
            return
        if self.is_playing:
            self._player.pause()
        else:
            self._player.play()

    def stop(self) -> None:
        self._player.stop()

    def stop_and_unload(self, emit_clear: bool = True) -> None:
        """Stop playback and clear source URL to release OS file locks on Windows."""
        self._player.stop()
        self._player.setSource(QUrl())
        self._current_path = None
        self._current_track = None
        # Flush queued Qt multimedia events so Windows releases the handle promptly.
        QCoreApplication.processEvents()
        if emit_clear:
            self.position_changed.emit(0)
            self.duration_changed.emit(0)
            self.track_changed.emit(None)

    def release_if_active(self, target_path: Path | str) -> bool:
        """Release file lock if target_path matches the currently loaded audio file."""
        if self._current_path is None:
            return False
        norm_current = os.path.normcase(str(self._current_path.resolve()))
        norm_target = os.path.normcase(str(Path(target_path).resolve()))
        if norm_current == norm_target:
            logger.info("Releasing active audio handle for %s", target_path)
            self.stop_and_unload()
            return True
        return False

    def seek(self, position_ms: int) -> None:
        self._player.setPosition(max(0, int(position_ms)))

    def seek_relative(self, delta_ms: int) -> None:
        duration = self._player.duration()
        target = self._player.position() + int(delta_ms)
        if duration > 0:
            target = min(duration, target)
        self._player.setPosition(max(0, target))

    def set_volume(self, volume_percent: int) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        self._audio_output.setVolume(clamped / 100.0)

    def volume(self) -> int:
        return int(round(self._audio_output.volume() * 100))

    def set_playback_rate(self, rate: float) -> None:
        clamped = max(0.5, min(2.5, float(rate)))
        self._player.setPlaybackRate(clamped)

    def playback_rate(self) -> float:
        return float(self._player.playbackRate())

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.track_ended.emit()

    def _on_error(self, error: QMediaPlayer.Error, error_string: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            message = error_string or "Lỗi không xác định khi phát âm thanh."
            logger.error("QMediaPlayer error (%s): %s", error, message)
            self.error_occurred.emit(message)
