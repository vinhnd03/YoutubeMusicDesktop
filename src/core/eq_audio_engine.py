from __future__ import annotations

import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QIODevice, QObject, QTimer, pyqtSignal
from PyQt6.QtMultimedia import QAudio, QAudioDevice, QAudioFormat, QAudioSink, QMediaDevices

from src.core.models import EQ_FREQUENCIES_HZ
from src.utils.paths import get_ffmpeg_path, get_ffprobe_path

logger = logging.getLogger("yt_music.eq_engine")

_SAMPLE_RATE = 48000
_CHANNELS = 2
_BYTES_PER_SAMPLE = 2  # int16
_BYTES_PER_SEC = _SAMPLE_RATE * _CHANNELS * _BYTES_PER_SAMPLE
_READ_CHUNK_SIZE = 16384


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def build_eq_filter_chain(
    bands_db: list[float] | tuple[float, ...],
    playback_rate: float = 1.0,
    gain_factor: float = 1.0,
) -> str:
    """Build a safe FFmpeg audio filter chain for 5-band EQ, loudness gain, and speed."""
    filters: list[str] = []
    safe_bands = list(bands_db)[: len(EQ_FREQUENCIES_HZ)]
    while len(safe_bands) < len(EQ_FREQUENCIES_HZ):
        safe_bands.append(0.0)

    for freq, raw_gain in zip(EQ_FREQUENCIES_HZ, safe_bands):
        gain = max(-12.0, min(12.0, float(raw_gain)))
        if abs(gain) >= 0.05:
            filters.append(f"equalizer=f={freq}:t=q:w=1.2:g={gain:.2f}")

    safe_gain = max(0.05, min(2.5, float(gain_factor)))
    if abs(safe_gain - 1.0) >= 0.01:
        filters.append(f"volume={safe_gain:.4f}")

    rate = max(0.5, min(2.5, float(playback_rate)))
    if abs(rate - 1.0) >= 0.01:
        # FFmpeg atempo supports [0.5, 2.0] per stage.
        if rate > 2.0:
            filters.append("atempo=2.0")
            filters.append(f"atempo={rate / 2.0:.4f}")
        else:
            filters.append(f"atempo={rate:.4f}")

    filters.append("alimiter=limit=0.95")
    return ",".join(filters)


def probe_audio_duration_ms(file_path: Path, ffmpeg_custom_path: str = "") -> int:
    """Probe media duration in ms via mutagen first, then ffprobe fallback."""
    try:
        from mutagen import File as MutagenFile

        media = MutagenFile(str(file_path))
        if media is not None and getattr(media, "info", None) is not None:
            length = getattr(media.info, "length", 0.0)
            if length and length > 0:
                return int(round(float(length) * 1000.0))
    except Exception:
        pass

    ffprobe = get_ffprobe_path(ffmpeg_custom_path)
    if ffprobe is None:
        return 0
    try:
        proc = subprocess.run(
            [
                str(ffprobe),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return max(0, int(round(float(proc.stdout.strip()) * 1000.0)))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 0


class EqAudioEngine(QObject):
    """Audio-only playback engine streaming FFmpeg-filtered PCM into QAudioSink.

    Supports live 5-band EQ changes via a debounced restart at the current position
    with zero external Python DSP dependencies.
    """

    position_changed = pyqtSignal(int)
    duration_changed = pyqtSignal(int)
    playing_state_changed = pyqtSignal(bool)
    track_ended = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._file_path: Optional[Path] = None
        self._ffmpeg_custom_path = ""
        self._device: QAudioDevice = QMediaDevices.defaultAudioOutput()
        self._bands_db: list[float] = [0.0] * len(EQ_FREQUENCIES_HZ)
        self._volume = 0.8
        self._gain_factor = 1.0
        self._playback_rate = 1.0
        self._duration_ms = 0
        self._start_offset_ms = 0
        self._bytes_written = 0
        self._is_playing = False
        self._is_paused = False
        self._eof_reached = False
        self._pending_buf = bytearray()
        self._stop_flag = threading.Event()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._sink: Optional[QAudioSink] = None
        self._io: Optional[QIODevice] = None

        self._pump_timer = QTimer(self)
        self._pump_timer.setInterval(20)
        self._pump_timer.timeout.connect(self._pump_audio)

        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(150)
        self._restart_timer.timeout.connect(self._restart_at_current_position)

    @property
    def is_active(self) -> bool:
        return self._file_path is not None

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def current_position_ms(self) -> int:
        if self._sink is None or not self._is_playing and not self._is_paused:
            return self._start_offset_ms
        # Compute elapsed stream time from PCM bytes actually consumed by the sink.
        processed_ms = int(self._bytes_written * 1000.0 / _BYTES_PER_SEC)
        if self._sink is not None:
            try:
                sink_ms = int(self._sink.processedUSecs() // 1000)
                if 0 <= sink_ms <= processed_ms + 500:
                    processed_ms = sink_ms
            except Exception:
                pass
        pos = self._start_offset_ms + int(round(processed_ms * self._playback_rate))
        if self._duration_ms > 0:
            return min(self._duration_ms, max(0, pos))
        return max(0, pos)

    def configure(
        self,
        bands_db: list[float] | tuple[float, ...],
        volume: float,
        gain_factor: float,
        playback_rate: float,
        device: Optional[QAudioDevice] = None,
        ffmpeg_custom_path: str = "",
        restart_if_active: bool = False,
    ) -> None:
        self._bands_db = [max(-12.0, min(12.0, float(v))) for v in bands_db][: len(EQ_FREQUENCIES_HZ)]
        while len(self._bands_db) < len(EQ_FREQUENCIES_HZ):
            self._bands_db.append(0.0)
        self._volume = max(0.0, min(1.0, float(volume)))
        self._gain_factor = max(0.25, min(2.0, float(gain_factor)))
        self._playback_rate = max(0.5, min(2.5, float(playback_rate)))
        self._ffmpeg_custom_path = ffmpeg_custom_path
        if device is not None and not device.isNull():
            self._device = device
        if self._sink is not None:
            self._sink.setVolume(self._volume)
        if restart_if_active and self._file_path is not None:
            self._restart_timer.start()

    def set_volume(self, volume_0_to_1: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume_0_to_1)))
        if self._sink is not None:
            self._sink.setVolume(self._volume)

    def set_device(self, device: QAudioDevice) -> None:
        if device.isNull():
            return
        changed = self._device.isNull() or bytes(device.id()) != bytes(self._device.id())
        self._device = device
        if changed and self._file_path is not None:
            self._restart_timer.start()

    def load(
        self,
        file_path: Path,
        start_position_ms: int = 0,
        autoplay: bool = True,
    ) -> bool:
        self.stop_and_unload()
        if get_ffmpeg_path(self._ffmpeg_custom_path) is None:
            self.error_occurred.emit("FFmpeg is required for Equalizer playback.")
            return False
        if not file_path.is_file():
            self.error_occurred.emit(f"Audio file not found: {file_path.name}")
            return False

        self._file_path = file_path.resolve()
        self._duration_ms = probe_audio_duration_ms(self._file_path, self._ffmpeg_custom_path)
        self._start_offset_ms = max(0, int(start_position_ms))
        self.duration_changed.emit(self._duration_ms)
        self.position_changed.emit(self._start_offset_ms)

        if autoplay:
            return self._start_pipeline(self._start_offset_ms)
        self._is_paused = True
        self._is_playing = False
        self.playing_state_changed.emit(False)
        return True

    def play(self) -> None:
        if self._file_path is None:
            return
        if self._sink is not None and self._is_paused:
            self._sink.resume()
            self._is_paused = False
            self._is_playing = True
            self._pump_timer.start()
            self.playing_state_changed.emit(True)
            return
        if not self._is_playing:
            self._start_pipeline(self._start_offset_ms)

    def pause(self) -> None:
        if not self._is_playing:
            return
        self._start_offset_ms = self.current_position_ms
        if self._sink is not None:
            self._sink.suspend()
        self._pump_timer.stop()
        self._is_playing = False
        self._is_paused = True
        self.playing_state_changed.emit(False)

    def stop(self) -> None:
        self._restart_timer.stop()
        self._stop_pipeline()
        self._start_offset_ms = 0
        self._is_playing = False
        self._is_paused = False
        self.position_changed.emit(0)
        self.playing_state_changed.emit(False)

    def stop_and_unload(self) -> None:
        self._restart_timer.stop()
        self._stop_pipeline()
        self._file_path = None
        self._duration_ms = 0
        self._start_offset_ms = 0
        self._is_playing = False
        self._is_paused = False

    def seek(self, position_ms: int) -> None:
        if self._file_path is None:
            return
        target = max(0, int(position_ms))
        if self._duration_ms > 0:
            target = min(self._duration_ms, target)
        self._start_offset_ms = target
        self.position_changed.emit(target)
        if self._is_playing:
            self._start_pipeline(target)
        else:
            self._stop_pipeline()
            self._is_paused = True

    def _restart_at_current_position(self) -> None:
        if self._file_path is None:
            return
        pos = self.current_position_ms
        was_playing = self._is_playing
        self._start_offset_ms = pos
        if was_playing:
            self._start_pipeline(pos)
        else:
            self._stop_pipeline()

    def _build_audio_format(self) -> QAudioFormat:
        fmt = QAudioFormat()
        fmt.setSampleRate(_SAMPLE_RATE)
        fmt.setChannelCount(_CHANNELS)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return fmt

    def _start_pipeline(self, offset_ms: int) -> bool:
        self._stop_pipeline()
        ffmpeg_path = get_ffmpeg_path(self._ffmpeg_custom_path)
        if ffmpeg_path is None or self._file_path is None:
            return False

        filter_chain = build_eq_filter_chain(
            self._bands_db,
            playback_rate=self._playback_rate,
            gain_factor=self._gain_factor,
        )
        cmd = [
            str(ffmpeg_path),
            "-hide_banner",
            "-loglevel",
            "error",
        ]
        if offset_ms > 0:
            cmd += ["-ss", f"{offset_ms / 1000.0:.3f}"]
        cmd += [
            "-i",
            str(self._file_path),
            "-vn",
            "-af",
            filter_chain,
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(_SAMPLE_RATE),
            "-ac",
            str(_CHANNELS),
            "pipe:1",
        ]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=_no_window_flags(),
                bufsize=0,
            )
        except OSError as exc:
            logger.exception("Failed launching FFmpeg EQ pipeline")
            self.error_occurred.emit(str(exc))
            return False

        fmt = self._build_audio_format()
        device = self._device if not self._device.isNull() else QMediaDevices.defaultAudioOutput()
        self._sink = QAudioSink(device, fmt, self)
        self._sink.setVolume(self._volume)
        self._sink.setBufferSize(_BYTES_PER_SEC // 2)  # 500ms ring buffer avoids underruns
        self._io = self._sink.start()
        self._bytes_written = 0
        self._pending_buf.clear()
        self._eof_reached = False
        self._stop_flag.clear()
        self._is_playing = True
        self._is_paused = False
        self._pump_timer.start()
        self.playing_state_changed.emit(True)
        return True

    def _stop_pipeline(self) -> None:
        self._pump_timer.stop()
        self._stop_flag.set()
        if self._sink is not None:
            try:
                self._sink.stop()
            except Exception:
                pass
            self._sink.deleteLater()
            self._sink = None
        self._io = None
        self._pending_buf.clear()
        self._eof_reached = False
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            except Exception:
                pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    def _pump_audio(self) -> None:
        if not self._is_playing or self._sink is None or self._io is None or self._proc is None:
            return

        # Fill pending buffer non-blockingly using small blocking reads while sink wants data.
        free = self._sink.bytesFree()
        stdout = self._proc.stdout
        while free > 0 and stdout is not None:
            if not self._pending_buf and not self._eof_reached:
                chunk = stdout.read(min(_READ_CHUNK_SIZE, max(4096, free)))
                if not chunk:
                    self._eof_reached = True
                    break
                self._pending_buf.extend(chunk)
            if not self._pending_buf:
                break
            to_write = min(free, len(self._pending_buf))
            written = self._io.write(bytes(self._pending_buf[:to_write]))
            if written <= 0:
                break
            del self._pending_buf[:written]
            self._bytes_written += written
            free -= written

        self.position_changed.emit(self.current_position_ms)

        if self._eof_reached and not self._pending_buf:
            state = self._sink.state()
            if state == QAudio.State.IdleState or (
                self._duration_ms > 0 and self.current_position_ms >= self._duration_ms - 150
            ):
                ret = self._proc.poll()
                if ret is not None and ret != 0:
                    stderr_text = ""
                    if self._proc.stderr is not None:
                        try:
                            stderr_text = self._proc.stderr.read().decode("utf-8", "replace").strip()
                        except OSError:
                            pass
                    self._stop_pipeline()
                    self._is_playing = False
                    self.playing_state_changed.emit(False)
                    self.error_occurred.emit(stderr_text or "FFmpeg EQ playback failed.")
                    return
                self._stop_pipeline()
                self._is_playing = False
                self._is_paused = False
                self.playing_state_changed.emit(False)
                self.track_ended.emit()
