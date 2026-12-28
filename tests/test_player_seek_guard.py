from __future__ import annotations

from src.ui.widgets.player_bar import PlayerBar


def test_seek_bar_ignores_player_updates_while_user_drags(qtbot) -> None:
    bar = PlayerBar(initial_volume=75)
    qtbot.addWidget(bar)
    bar.update_duration(120_000)

    bar.update_position(10_000)
    assert bar.seek_slider.value() == 10_000
    assert bar.current_time_label.text() == "00:10"

    # Simulate user pressing and dragging to 01:05 while player keeps emitting updates.
    bar.seek_slider.sliderPressed.emit()
    assert bar.is_user_seeking is True

    bar.seek_slider.setValue(65_000)
    bar.seek_slider.sliderMoved.emit(65_000)
    bar.update_position(12_000)  # Must be ignored!
    assert bar.seek_slider.value() == 65_000
    assert bar.current_time_label.text() == "01:05"

    with qtbot.waitSignal(bar.seek_requested, timeout=1000) as blocker:
        bar.seek_slider.sliderReleased.emit()

    assert blocker.args == [65_000]
    assert bar.is_user_seeking is False

    # After release, normal timer updates resume.
    bar.update_position(66_000)
    assert bar.seek_slider.value() == 66_000
