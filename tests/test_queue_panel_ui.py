from __future__ import annotations

from PyQt6.QtCore import Qt

from src.core.models import DownloadStatus, DownloadTask, TrackInfo
from src.ui.widgets.queue_panel import QueuePanel, format_eta


def _make_task(
    vid: str,
    title: str,
    status: DownloadStatus,
    *,
    artist: str = "Channel",
    duration_sec: int = 185,
    media_type: str = "audio",
    progress: float = 0.0,
    speed_bps: float = 0.0,
    eta_sec: int | None = None,
    file_path: str | None = None,
    error_message: str | None = None,
) -> DownloadTask:
    return DownloadTask(
        track=TrackInfo(
            video_id=vid,
            source_url=f"https://youtu.be/{vid}",
            title=title,
            artist=artist,
            duration_sec=duration_sec,
            media_type=media_type,
        ),
        status=status,
        progress_percent=progress,
        speed_bps=speed_bps,
        eta_sec=eta_sec,
        file_path=file_path,
        error_message=error_message,
    )


def test_format_eta() -> None:
    assert format_eta(None) == ""
    assert format_eta(0) == ""
    assert format_eta(42) == "00:42 left"
    assert format_eta(125) == "02:05 left"
    assert format_eta(3661) == "1:01:01 left"


def test_queue_panel_empty_state_and_filter_reset(qtbot) -> None:
    panel = QueuePanel(theme="dark")
    qtbot.addWidget(panel)

    # Initial empty state
    assert panel._stack.currentWidget() is panel._empty_state
    assert panel._empty_title_label.text() == "Download queue is empty"
    assert panel._reset_filter_button.isVisibleTo(panel) is False
    assert panel.overall_progress.isHidden() is True

    # Populate mixed tasks
    tasks = [
        _make_task("v1", "Bai Hat Mot", DownloadStatus.DOWNLOADING, progress=50.0, speed_bps=2 * 1024 * 1024, eta_sec=35),
        _make_task("v2", "Video Hai", DownloadStatus.PENDING, media_type="video"),
        _make_task("v3", "Bai Da Xong", DownloadStatus.COMPLETED, progress=100.0, file_path="C:/music/v3.mp3"),
    ]
    panel.set_tasks(tasks)
    assert panel._stack.currentWidget() is panel.table
    assert panel.table.rowCount() == 3

    # Filter to error -> filtered empty state with reset button
    panel._filter_buttons["error"].click()
    assert panel._stack.currentWidget() is panel._empty_state
    assert panel._empty_title_label.text() == "No items match your filters"
    assert panel._reset_filter_button.isHidden() is False

    # Reset restores all rows
    panel._reset_filter_button.click()
    assert panel._stack.currentWidget() is panel.table
    assert panel.table.rowCount() == 3


def test_queue_panel_filters_search_and_counts(qtbot) -> None:
    panel = QueuePanel(theme="light")
    qtbot.addWidget(panel)

    tasks = [
        _make_task("a1", "Lofi Study", DownloadStatus.DOWNLOADING, artist="Chill Beats", progress=40.0, speed_bps=1024 * 1024, eta_sec=20),
        _make_task("a2", "Jazz Night", DownloadStatus.PENDING, artist="Blue Note"),
        _make_task("a3", "Rain Walk", DownloadStatus.CACHED, progress=100.0, file_path="C:/music/a3.mp3"),
        _make_task("a4", "Broken Clip", DownloadStatus.FAILED, media_type="video", error_message="HTTP 403 Forbidden"),
    ]
    panel.set_tasks(tasks)

    assert panel._filter_buttons["all"].text() == "All (4)"
    assert panel._filter_buttons["downloading"].text() == "Downloading (1)"
    assert panel._filter_buttons["pending"].text() == "Pending (1)"
    assert panel._filter_buttons["done"].text() == "Done (1)"
    assert panel._filter_buttons["error"].text() == "Error / Cancelled (1)"

    panel._filter_buttons["done"].click()
    assert panel.table.rowCount() == 1
    assert panel.table.item(0, 0).data(Qt.ItemDataRole.UserRole) == "a3"

    panel._filter_buttons["all"].click()
    panel.search_input.setText("video")
    qtbot.waitUntil(lambda: panel.table.rowCount() == 1, timeout=1000)
    assert panel.table.item(0, 0).data(Qt.ItemDataRole.UserRole) == "a4"
    assert "Error: HTTP 403 Forbidden" in panel._title_widgets["a4"].sub_label.full_text


def test_queue_panel_incremental_update_eta_and_overall_progress(qtbot) -> None:
    panel = QueuePanel(theme="dark")
    qtbot.addWidget(panel)

    t1 = _make_task("t1", "Song 1", DownloadStatus.DOWNLOADING, progress=20.0, speed_bps=1024 * 1024, eta_sec=60)
    t2 = _make_task("t2", "Song 2", DownloadStatus.PENDING)
    panel.set_tasks([t1, t2])

    bar_t1 = panel._progress_bars["t1"]
    bar_t2 = panel._progress_bars["t2"]
    assert panel.overall_progress.isHidden() is False
    assert panel.overall_progress.value() == 10
    assert "01:00 left" in panel.table.item(0, 4).text()

    # Live progress update includes ETA and updates aggregate progress bar.
    panel.update_progress("t1", 60.0, 2 * 1024 * 1024, 15)
    assert bar_t1.value() == 60
    assert "2.0 MB/s" in panel.table.item(0, 4).text()
    assert "00:15 left" in panel.table.item(0, 4).text()
    assert panel.overall_progress.value() == 30
    assert "2.0 MB/s" in panel.aggregate_stats_label.text()
    assert "00:15 left" in panel.aggregate_stats_label.text()

    # Status change on t1 keeps t2's QProgressBar instance untouched (no full rebuild).
    t1.status = DownloadStatus.COMPLETED
    t1.progress_percent = 100.0
    t1.speed_bps = 0.0
    t1.eta_sec = 0
    t1.file_path = "C:/music/t1.mp3"
    panel.set_tasks([t1, t2])
    assert panel._progress_bars["t1"] is bar_t1
    assert panel._progress_bars["t2"] is bar_t2
    assert panel.overall_progress.value() == 50
    assert panel._status_pills["t1"].text() == "Completed"


def test_queue_panel_contextual_bulk_bar_double_click_and_playing_state(qtbot) -> None:
    panel = QueuePanel(theme="dark")
    qtbot.addWidget(panel)

    t1 = _make_task("p1", "Track One", DownloadStatus.COMPLETED, progress=100.0, file_path="C:/music/p1.mp3")
    t2 = _make_task("p2", "Track Two", DownloadStatus.PENDING)
    panel.set_tasks([t1, t2])

    assert panel._bulk_bar.isHidden() is True
    panel.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert panel._bulk_bar.isHidden() is False
    assert panel._bulk_count_label.text() == "1 selected"

    panel.clear_selection()
    assert panel._bulk_bar.isHidden() is True
    assert panel.get_target_video_ids() == []

    # Double-click completed row triggers play_requested
    with qtbot.waitSignal(panel.play_requested, timeout=1000) as blocker:
        panel.table.cellDoubleClicked.emit(0, 1)
    assert blocker.args == ["p1"]

    # Playing state highlights title widget
    panel.mark_playing("p1")
    assert panel._title_widgets["p1"].title_label.property("playing") == "true"
    assert panel._title_widgets["p1"].playing_dot.isHidden() is False
    assert panel._title_widgets["p2"].title_label.property("playing") == "false"
    assert panel._title_widgets["p2"].playing_dot.isHidden() is True
