from __future__ import annotations

from pathlib import Path

from src.core.models import TrackInfo
from src.core.player import AudioPlayer


def test_release_if_active_unloads_and_allows_delete(qtbot, tmp_path: Path) -> None:
    audio_file = tmp_path / "lock_check.mp3"
    audio_file.write_bytes(b"\x00" * 256)

    player = AudioPlayer(initial_volume=50)
    track = TrackInfo(video_id="lk1", source_url="https://youtu.be/lk1", title="Lock Check")

    assert player.load_and_play(audio_file, track) is True
    assert player.current_path == audio_file.resolve()

    # Releasing an unrelated path leaves the active track intact.
    assert player.release_if_active(tmp_path / "other.mp3") is False
    assert player.current_path == audio_file.resolve()

    # Releasing the active path unloads and lets Windows delete the file cleanly.
    assert player.release_if_active(audio_file) is True
    assert player.current_path is None
    audio_file.unlink()
    assert not audio_file.exists()
