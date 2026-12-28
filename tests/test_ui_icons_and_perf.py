from __future__ import annotations

from src.core.models import DownloadStatus, DownloadTask, TrackInfo
from src.ui.icons import _DRAWERS, get_icon
from src.ui.widgets.history_table import HistoryTable
from src.ui.widgets.player_bar import PlayerBar
from src.ui.widgets.queue_panel import QueuePanel


def test_all_vector_icons_render_non_null(qtbot) -> None:
    for name in _DRAWERS:
        icon = get_icon(name, "#e6e9ef", 22)
        assert not icon.isNull(), f"Icon {name} rendered null"


def test_queue_panel_stop_all_button_and_tooltips(qtbot) -> None:
    panel = QueuePanel(theme="dark")
    qtbot.addWidget(panel)

    assert panel.stop_all_button.isEnabled() is False
    assert panel.stop_all_button.toolTip() == "Dừng toàn bộ hàng chờ"
    assert panel.clear_button.toolTip()

    t1 = DownloadTask(
        track=TrackInfo(video_id="v1", source_url="https://youtu.be/v1", title="One"),
        status=DownloadStatus.DOWNLOADING,
    )
    panel.set_tasks([t1])
    assert panel.stop_all_button.isEnabled() is True

    with qtbot.waitSignal(panel.cancel_all_requested, timeout=1000):
        panel.stop_all_button.click()

    # Verify incremental update keeps the exact same QProgressBar instance (no full rebuild).
    bar_before = panel._progress_bars["v1"]
    t1.progress_percent = 45.0
    t1.speed_bps = 512 * 1024
    panel.set_tasks([t1])
    assert panel._progress_bars["v1"] is bar_before
    assert bar_before.value() == 45


def test_history_table_search_is_debounced(qtbot) -> None:
    table = HistoryTable(theme="dark")
    qtbot.addWidget(table)

    emitted: list[str] = []
    table.search_changed.connect(emitted.append)

    table.search_input.setText("a")
    table.search_input.setText("ab")
    table.search_input.setText("abc")
    assert emitted == []  # Debounced!

    qtbot.waitUntil(lambda: emitted == ["abc"], timeout=1000)


def test_player_bar_icon_tooltips_and_mute_toggle(qtbot) -> None:
    bar = PlayerBar(initial_volume=60, theme="dark")
    qtbot.addWidget(bar)

    assert bar.play_pause_button.toolTip() == "Phát (Space)"
    assert bar.stop_button.toolTip() == "Dừng phát"
    assert bar.mute_button.toolTip() == "Tắt tiếng"

    bar.mute_button.click()
    assert bar.volume_slider.value() == 0
    assert bar.mute_button.toolTip() == "Bật lại âm lượng"

    bar.mute_button.click()
    assert bar.volume_slider.value() == 60
