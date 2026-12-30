from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.models import DownloadStatus, DownloadTask
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import ElidedLabel, NoWheelComboBox
from src.ui.widgets.player_bar import format_duration_ms

_STATUS_LABEL_KEYS = {
    DownloadStatus.PENDING: "queue.status_pending",
    DownloadStatus.DOWNLOADING: "queue.status_downloading",
    DownloadStatus.COMPLETED: "queue.status_completed",
    DownloadStatus.CACHED: "queue.status_cached",
    DownloadStatus.FAILED: "queue.status_failed",
    DownloadStatus.CANCELLED: "queue.status_cancelled",
    DownloadStatus.MISSING: "queue.status_missing",
}

_FILTER_ALL = "all"
_FILTER_DOWNLOADING = "downloading"
_FILTER_PENDING = "pending"
_FILTER_DONE = "done"
_FILTER_ERROR = "error"

_FILTER_GROUPS = (
    (_FILTER_ALL, "queue.filter_all"),
    (_FILTER_DOWNLOADING, "queue.filter_downloading"),
    (_FILTER_PENDING, "queue.filter_pending"),
    (_FILTER_DONE, "queue.filter_done"),
    (_FILTER_ERROR, "queue.filter_error"),
)

_MEDIA_FILTER_OPTIONS = (
    ("all", "common.all"),
    ("audio", "common.music"),
    ("video", "common.video"),
)

_COL_CHECK = 0
_COL_TITLE = 1
_COL_STATUS = 2
_COL_PROGRESS = 3
_COL_SPEED = 4
_COL_ACTIONS = 5


def format_speed(speed_bps: float) -> str:
    if speed_bps <= 0:
        return "—"
    if speed_bps >= 1024 * 1024:
        return f"{speed_bps / (1024 * 1024):.1f} MB/s"
    return f"{speed_bps / 1024:.0f} KB/s"


def format_eta(eta_sec: int | None) -> str:
    if eta_sec is None or eta_sec <= 0:
        return ""
    total = int(eta_sec)
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return tr("queue.eta_hms", h=hours, m=minutes, s=seconds)
    return tr("queue.eta_ms", m=minutes, s=seconds)


def _format_speed_and_eta(speed_bps: float, eta_sec: int | None, is_downloading: bool) -> str:
    speed_text = format_speed(speed_bps)
    if is_downloading:
        eta_text = format_eta(eta_sec)
        if eta_text:
            return f"{speed_text}\n{eta_text}" if speed_text != "—" else eta_text
    return speed_text


def _status_matches_filter(status: DownloadStatus, filter_key: str) -> bool:
    if filter_key == _FILTER_ALL:
        return True
    if filter_key == _FILTER_DOWNLOADING:
        return status == DownloadStatus.DOWNLOADING
    if filter_key == _FILTER_PENDING:
        return status == DownloadStatus.PENDING
    if filter_key == _FILTER_DONE:
        return status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED)
    if filter_key == _FILTER_ERROR:
        return status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED, DownloadStatus.MISSING)
    return True


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _make_icon_button(
    icon_name: str,
    tooltip: str,
    color: str,
    obj_name: str = "iconButton",
    parent: QWidget | None = None,
) -> QPushButton:
    btn = QPushButton(parent)
    btn.setObjectName(obj_name)
    btn.setFixedSize(30, 30)
    btn.setIconSize(QSize(16, 16))
    btn.setIcon(get_icon(icon_name, color, 16))
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def _make_bulk_action_button(
    text: str,
    tooltip: str,
    obj_name: str = "queueBulkBtn",
    parent: QWidget | None = None,
) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setObjectName(obj_name)
    btn.setIconSize(QSize(14, 14))
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


class _TitleCellWidget(QWidget):
    """Two-line title cell showing media type badge, title, artist/duration, or inline error."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 5, 8, 5)
        root.setSpacing(2)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self.playing_dot = QLabel(self)
        self.playing_dot.setFixedSize(12, 12)
        self.playing_dot.hide()

        self.type_badge = QLabel(self)
        self.type_badge.setObjectName("queueTypeBadge")
        self.type_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.type_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self.title_label = ElidedLabel("", self)
        self.title_label.setObjectName("queueRowTitle")

        top_row.addWidget(self.playing_dot)
        top_row.addWidget(self.type_badge)
        top_row.addWidget(self.title_label, stretch=1)

        self.sub_label = ElidedLabel("", self)
        self.sub_label.setObjectName("queueRowMeta")

        root.addLayout(top_row)
        root.addWidget(self.sub_label)

    def update_content(self, task: DownloadTask, is_playing: bool, theme: str) -> None:
        track = task.track
        is_video = track.media_type == "video"
        self.type_badge.setText("VIDEO" if is_video else "MP3")
        self.type_badge.setProperty("media", "video" if is_video else "audio")
        _repolish(self.type_badge)

        if is_playing:
            accent = "#60a5fa" if theme == "dark" else "#2563eb"
            self.playing_dot.setPixmap(get_icon("play", accent, 12).pixmap(12, 12))
            self.playing_dot.show()
        else:
            self.playing_dot.hide()

        self.title_label.setText(track.title)
        self.title_label.setProperty("playing", "true" if is_playing else "false")
        _repolish(self.title_label)

        if task.status == DownloadStatus.FAILED and task.error_message:
            compact_err = " ".join(task.error_message.split())
            if len(compact_err) > 96:
                compact_err = compact_err[:93] + "..."
            self.sub_label.setText(tr("queue.error_inline", msg=compact_err))
            self.sub_label.setProperty("error", "true")
            _repolish(self.sub_label)
        else:
            parts: list[str] = []
            if track.artist:
                parts.append(track.artist)
            if track.duration_sec > 0:
                parts.append(format_duration_ms(track.duration_sec * 1000))
            if not parts:
                parts.append(tr("common.youtube"))
            self.sub_label.setText(" · ".join(parts))
            self.sub_label.setProperty("error", "false")
            _repolish(self.sub_label)


class QueuePanel(QWidget):
    """Tab displaying the background Prefetch Download Queue with filters, ETA, and bulk actions."""

    play_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)
    promote_requested = pyqtSignal(str)
    cancel_requested = pyqtSignal(str)
    cancel_all_requested = pyqtSignal()
    retry_requested = pyqtSignal(str)
    clear_finished_requested = pyqtSignal()
    bulk_promote_requested = pyqtSignal(list)
    bulk_cancel_requested = pyqtSignal(list)
    bulk_retry_requested = pyqtSignal(list)
    bulk_remove_requested = pyqtSignal(list)

    def __init__(self, theme: str = "dark", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._row_by_id: dict[str, int] = {}
        self._progress_bars: dict[str, QProgressBar] = {}
        self._title_widgets: dict[str, _TitleCellWidget] = {}
        self._status_pills: dict[str, QLabel] = {}
        self._row_meta_signature: dict[str, tuple[DownloadStatus, str, str, str]] = {}
        self._rendered_ids: list[str] = []
        self._last_tasks: list[DownloadTask] = []
        self._tasks_by_id: dict[str, DownloadTask] = {}
        self._visible_tasks: list[DownloadTask] = []
        self._last_progress_value: dict[str, tuple[int, str]] = {}
        self._status_overrides: dict[str, str] = {}
        self._checked_ids: set[str] = set()
        self._playing_video_id: str | None = None
        self._syncing_checks = False
        self._active_filter = _FILTER_ALL
        self._media_filter = "all"
        self._search_query = ""

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._on_search_debounced)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # 1) Aggregate summary & overall progress card
        self._summary_card = QFrame(self)
        self._summary_card.setObjectName("queueSummaryCard")
        summary_root = QVBoxLayout(self._summary_card)
        summary_root.setContentsMargins(12, 10, 12, 10)
        summary_root.setSpacing(7)

        summary_top = QHBoxLayout()
        summary_top.setSpacing(10)

        self.summary_label = QLabel(tr("queue.summary_empty"), self._summary_card)
        self.summary_label.setObjectName("queueSummaryTitle")

        self.aggregate_stats_label = QLabel("", self._summary_card)
        self.aggregate_stats_label.setObjectName("mutedLabel")
        self.aggregate_stats_label.hide()

        self.stop_all_button = QPushButton(tr("queue.stop_all"), self._summary_card)
        self.stop_all_button.setObjectName("queueDangerBtn")
        self.stop_all_button.setIconSize(QSize(15, 15))
        self.stop_all_button.setToolTip(tr("queue.stop_all_tip"))
        self.stop_all_button.setAccessibleName(tr("queue.stop_all_tip"))
        self.stop_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_all_button.setEnabled(False)
        self.stop_all_button.clicked.connect(self.cancel_all_requested.emit)

        self.clear_button = QPushButton(tr("queue.clear_done"), self._summary_card)
        self.clear_button.setObjectName("queueToolbarBtn")
        self.clear_button.setIconSize(QSize(15, 15))
        self.clear_button.setToolTip(tr("queue.clear_done_tip"))
        self.clear_button.setAccessibleName(tr("queue.clear_done_tip"))
        self.clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_button.setEnabled(False)
        self.clear_button.clicked.connect(self.clear_finished_requested.emit)

        summary_top.addWidget(self.summary_label)
        summary_top.addWidget(self.aggregate_stats_label)
        summary_top.addStretch()
        summary_top.addWidget(self.stop_all_button)
        summary_top.addWidget(self.clear_button)

        self.overall_progress = QProgressBar(self._summary_card)
        self.overall_progress.setObjectName("queueOverallProgress")
        self.overall_progress.setRange(0, 100)
        self.overall_progress.setValue(0)
        self.overall_progress.setTextVisible(False)
        self.overall_progress.setFixedHeight(6)
        self.overall_progress.hide()

        summary_root.addLayout(summary_top)
        summary_root.addWidget(self.overall_progress)

        # 2) Filter chips + search toolbar (2 compact rows so nothing clips at minimum window width)
        filter_chips_row = QHBoxLayout()
        filter_chips_row.setSpacing(6)

        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label_key in _FILTER_GROUPS:
            btn = QPushButton(tr(label_key), self)
            btn.setObjectName("queueFilterChip")
            btn.setCheckable(True)
            btn.setChecked(key == _FILTER_ALL)
            btn.setProperty("active", "true" if key == _FILTER_ALL else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked, k=key: self._set_active_filter(k))
            self._filter_buttons[key] = btn
            filter_chips_row.addWidget(btn)
        filter_chips_row.addStretch()

        filter_tools_row = QHBoxLayout()
        filter_tools_row.setSpacing(8)

        self.select_all_cb = QCheckBox(tr("queue.select_all"), self)
        self.select_all_cb.setToolTip(tr("queue.select_all_tip"))
        self.select_all_cb.stateChanged.connect(self._on_select_all_changed)
        filter_tools_row.addWidget(self.select_all_cb)

        self.media_filter_combo = NoWheelComboBox(self)
        self.media_filter_combo.setMinimumWidth(104)
        self.media_filter_combo.setToolTip(tr("common.media_filter_tooltip"))
        for val, label_key in _MEDIA_FILTER_OPTIONS:
            self.media_filter_combo.addItem(tr(label_key), val)
        self.media_filter_combo.currentIndexChanged.connect(self._on_media_filter_changed)
        filter_tools_row.addWidget(self.media_filter_combo)

        filter_tools_row.addStretch()

        self.search_icon_label = QLabel(self)
        self.search_icon_label.setFixedSize(18, 18)

        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText(tr("queue.search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(200)
        self.search_input.setMaximumWidth(320)
        self.search_input.textChanged.connect(lambda _text: self._search_timer.start())

        filter_tools_row.addWidget(self.search_icon_label)
        filter_tools_row.addWidget(self.search_input, stretch=1)

        # 3) Contextual bulk action bar (appears only when >=1 row checked or highlighted)
        self._bulk_bar = QFrame(self)
        self._bulk_bar.setObjectName("queueBulkBar")
        bulk_layout = QHBoxLayout(self._bulk_bar)
        bulk_layout.setContentsMargins(10, 6, 10, 6)
        bulk_layout.setSpacing(8)

        self._bulk_count_label = QLabel(tr("queue.bulk_count", count=0), self._bulk_bar)
        self._bulk_count_label.setObjectName("queueBulkCount")

        self.bulk_promote_button = _make_bulk_action_button(
            tr("queue.bulk_promote"), tr("queue.bulk_promote_tip"), parent=self._bulk_bar
        )
        self.bulk_promote_button.clicked.connect(lambda: self._emit_bulk(self.bulk_promote_requested))

        self.bulk_retry_button = _make_bulk_action_button(
            tr("queue.bulk_retry"), tr("queue.bulk_retry_tip"), parent=self._bulk_bar
        )
        self.bulk_retry_button.clicked.connect(lambda: self._emit_bulk(self.bulk_retry_requested))

        self.bulk_cancel_button = _make_bulk_action_button(
            tr("queue.bulk_cancel"), tr("queue.bulk_cancel_tip"), "queueDangerBtn", parent=self._bulk_bar
        )
        self.bulk_cancel_button.clicked.connect(lambda: self._emit_bulk(self.bulk_cancel_requested))

        self.bulk_remove_button = _make_bulk_action_button(
            tr("queue.bulk_remove"), tr("queue.bulk_remove_tip"), "queueDangerBtn", parent=self._bulk_bar
        )
        self.bulk_remove_button.clicked.connect(lambda: self._emit_bulk(self.bulk_remove_requested))

        self._bulk_clear_sel_button = QPushButton(tr("queue.bulk_clear_sel"), self._bulk_bar)
        self._bulk_clear_sel_button.setObjectName("queueLinkBtn")
        self._bulk_clear_sel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bulk_clear_sel_button.clicked.connect(self.clear_selection)

        bulk_layout.addWidget(self._bulk_count_label)
        bulk_layout.addStretch()
        bulk_layout.addWidget(self.bulk_promote_button)
        bulk_layout.addWidget(self.bulk_retry_button)
        bulk_layout.addWidget(self.bulk_cancel_button)
        bulk_layout.addWidget(self.bulk_remove_button)
        bulk_layout.addWidget(self._bulk_clear_sel_button)
        self._bulk_bar.hide()

        # 4) Stacked view: Empty State vs Queue Table
        self._stack = QStackedWidget(self)

        self._empty_state = QFrame(self._stack)
        self._empty_state.setObjectName("queueEmptyState")
        empty_layout = QVBoxLayout(self._empty_state)
        empty_layout.setContentsMargins(24, 36, 24, 36)
        empty_layout.setSpacing(8)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._empty_icon_label = QLabel(self._empty_state)
        self._empty_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_title_label = QLabel(tr("queue.empty_title"), self._empty_state)
        self._empty_title_label.setObjectName("queueEmptyTitle")
        self._empty_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_subtitle_label = QLabel(tr("queue.empty_subtitle"), self._empty_state)
        self._empty_subtitle_label.setObjectName("mutedLabel")
        self._empty_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_subtitle_label.setWordWrap(True)

        self._reset_filter_button = QPushButton(tr("queue.reset_filters"), self._empty_state)
        self._reset_filter_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_filter_button.clicked.connect(self._reset_filters)
        self._reset_filter_button.hide()

        empty_layout.addWidget(self._empty_icon_label, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_title_label)
        empty_layout.addWidget(self._empty_subtitle_label)
        empty_layout.addSpacing(4)
        empty_layout.addWidget(self._reset_filter_button, 0, Qt.AlignmentFlag.AlignCenter)

        self.table = QTableWidget(0, 6, self._stack)
        self.table.setObjectName("queueTable")
        self._update_headers()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(60)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(_COL_CHECK, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_CHECK, 38)
        header.setSectionResizeMode(_COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_STATUS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_STATUS, 158)
        header.setSectionResizeMode(_COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_PROGRESS, 154)
        header.setSectionResizeMode(_COL_SPEED, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_SPEED, 124)
        header.setSectionResizeMode(_COL_ACTIONS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_ACTIONS, 108)

        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._refresh_selection_ui)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.customContextMenuRequested.connect(self._on_context_menu)

        self._stack.addWidget(self._empty_state)
        self._stack.addWidget(self.table)

        layout.addWidget(self._summary_card)
        layout.addLayout(filter_chips_row)
        layout.addLayout(filter_tools_row)
        layout.addWidget(self._bulk_bar)
        layout.addWidget(self._stack, stretch=1)

        self.apply_icon_theme(theme)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def _update_headers(self) -> None:
        self.table.setHorizontalHeaderLabels(
            [
                "",
                tr("queue.col_title"),
                tr("queue.col_status"),
                tr("queue.col_progress"),
                tr("queue.col_speed"),
                tr("queue.col_actions"),
            ]
        )

    def retranslate_ui(self) -> None:
        self.stop_all_button.setText(tr("queue.stop_all"))
        self.stop_all_button.setToolTip(tr("queue.stop_all_tip"))
        self.stop_all_button.setAccessibleName(tr("queue.stop_all_tip"))
        self.clear_button.setText(tr("queue.clear_done"))
        self.clear_button.setToolTip(tr("queue.clear_done_tip"))
        self.clear_button.setAccessibleName(tr("queue.clear_done_tip"))
        self.select_all_cb.setText(tr("queue.select_all"))
        self.select_all_cb.setToolTip(tr("queue.select_all_tip"))
        self.media_filter_combo.setToolTip(tr("common.media_filter_tooltip"))
        for idx, (_val, label_key) in enumerate(_MEDIA_FILTER_OPTIONS):
            self.media_filter_combo.setItemText(idx, tr(label_key))
        self.search_input.setPlaceholderText(tr("queue.search_placeholder"))
        self.bulk_promote_button.setText(tr("queue.bulk_promote"))
        self.bulk_promote_button.setToolTip(tr("queue.bulk_promote_tip"))
        self.bulk_retry_button.setText(tr("queue.bulk_retry"))
        self.bulk_retry_button.setToolTip(tr("queue.bulk_retry_tip"))
        self.bulk_cancel_button.setText(tr("queue.bulk_cancel"))
        self.bulk_cancel_button.setToolTip(tr("queue.bulk_cancel_tip"))
        self.bulk_remove_button.setText(tr("queue.bulk_remove"))
        self.bulk_remove_button.setToolTip(tr("queue.bulk_remove_tip"))
        self._bulk_clear_sel_button.setText(tr("queue.bulk_clear_sel"))
        self._reset_filter_button.setText(tr("queue.reset_filters"))
        self._update_headers()
        self._update_filter_counts()
        self._update_aggregate_summary()
        if self._last_tasks:
            self._rendered_ids = []
            self._render_visible_tasks(force_rebuild=True)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        muted = "#64748b" if theme == "dark" else "#94a3b8"
        danger = "#f87171" if theme == "dark" else "#b91c1c"
        self.bulk_promote_button.setIcon(get_icon("priority", fg, 14))
        self.bulk_retry_button.setIcon(get_icon("refresh", fg, 14))
        self.bulk_cancel_button.setIcon(get_icon("cancel", danger, 14))
        self.bulk_remove_button.setIcon(get_icon("trash", danger, 14))
        self.stop_all_button.setIcon(get_icon("stop_all", danger, 15))
        self.clear_button.setIcon(get_icon("clear", fg, 15))
        self.search_icon_label.setPixmap(get_icon("search", fg, 16).pixmap(16, 16))
        self._empty_icon_label.setPixmap(get_icon("queue", muted, 42).pixmap(42, 42))
        if self._last_tasks:
            self._rendered_ids = []
            self._render_visible_tasks(force_rebuild=True)

    def get_target_video_ids(self) -> list[str]:
        """Return checked video IDs if any are checked, else highlighted rows."""
        if self._checked_ids:
            return [t.track.video_id for t in self._visible_tasks if t.track.video_id in self._checked_ids]
        selected_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        result: list[str] = []
        for row in selected_rows:
            item = self.table.item(row, _COL_CHECK)
            if item is not None:
                vid = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(vid, str):
                    result.append(vid)
        return result

    def clear_selection(self) -> None:
        self._checked_ids.clear()
        self._syncing_checks = True
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, _COL_CHECK)
                if item is not None and item.checkState() != Qt.CheckState.Unchecked:
                    item.setCheckState(Qt.CheckState.Unchecked)
            self.table.clearSelection()
        finally:
            self._syncing_checks = False
        self._refresh_selection_ui()

    def set_tasks(self, tasks: list[DownloadTask]) -> None:
        self._last_tasks = list(tasks)
        self._tasks_by_id = {t.track.video_id: t for t in self._last_tasks}
        valid_ids = set(self._tasks_by_id.keys())
        self._checked_ids &= valid_ids
        self._status_overrides = {
            vid: msg
            for vid, msg in self._status_overrides.items()
            if vid in valid_ids and self._tasks_by_id[vid].status == DownloadStatus.DOWNLOADING
        }

        self._update_filter_counts()
        self._update_aggregate_summary()
        self._render_visible_tasks(force_rebuild=False)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def mark_playing(self, video_id: str | None) -> None:
        prev_id = self._playing_video_id
        self._playing_video_id = video_id
        for target_id in (prev_id, video_id):
            if target_id is None:
                continue
            task = self._tasks_by_id.get(target_id)
            widget = self._title_widgets.get(target_id)
            if task is not None and widget is not None:
                widget.update_content(task, target_id == video_id, self._theme)

    def update_progress(
        self,
        video_id: str,
        percent: float,
        speed_bps: float,
        eta_sec: int | None = None,
    ) -> None:
        task = self._tasks_by_id.get(video_id)
        if task is not None:
            task.progress_percent = percent
            task.speed_bps = speed_bps
            task.eta_sec = eta_sec if isinstance(eta_sec, int) else None

        row = self._row_by_id.get(video_id)
        if row is not None:
            pct = int(round(percent))
            is_downloading = task.status == DownloadStatus.DOWNLOADING if task is not None else False
            resolved_eta = task.eta_sec if task is not None else eta_sec
            speed_text = _format_speed_and_eta(speed_bps, resolved_eta, is_downloading)
            if self._last_progress_value.get(video_id) != (pct, speed_text):
                self._last_progress_value[video_id] = (pct, speed_text)
                bar = self._progress_bars.get(video_id)
                if bar is not None:
                    bar.setValue(pct)
                speed_item = self.table.item(row, _COL_SPEED)
                if speed_item is not None:
                    speed_item.setText(speed_text)

        self._update_aggregate_summary()

    def update_status_message(self, video_id: str, message: str) -> None:
        task = self._tasks_by_id.get(video_id)
        if task is not None and task.status == DownloadStatus.DOWNLOADING:
            self._status_overrides[video_id] = message
        pill = self._status_pills.get(video_id)
        if pill is not None:
            pill.setText(message)
            pill.setToolTip(message)

    def _compute_visible_tasks(self) -> list[DownloadTask]:
        query = self._search_query
        result: list[DownloadTask] = []
        for task in self._last_tasks:
            if not _status_matches_filter(task.status, self._active_filter):
                continue
            if self._media_filter != "all" and task.track.media_type != self._media_filter:
                continue
            if query:
                haystack = " ".join(
                    (
                        task.track.title,
                        task.track.artist,
                        task.track.video_id,
                        "video" if task.track.media_type == "video" else "mp3 audio",
                    )
                ).casefold()
                if query not in haystack:
                    continue
            result.append(task)
        return result

    def _render_visible_tasks(self, force_rebuild: bool = False) -> None:
        self._visible_tasks = self._compute_visible_tasks()
        visible_ids = [t.track.video_id for t in self._visible_tasks]

        if not force_rebuild and visible_ids == self._rendered_ids:
            # Incremental in-place update: never destroys scroll position, selection, or unchanged widgets.
            for row, task in enumerate(self._visible_tasks):
                vid = task.track.video_id
                meta_sig = self._make_meta_signature(task)
                if meta_sig != self._row_meta_signature.get(vid):
                    self._row_meta_signature[vid] = meta_sig
                    self._update_row_metadata(row, task)
                self._sync_row_progress(row, task)
            return

        self._rendered_ids = visible_ids
        self._row_by_id.clear()
        self._progress_bars.clear()
        self._title_widgets.clear()
        self._status_pills.clear()
        self._row_meta_signature.clear()
        self._last_progress_value.clear()

        self._syncing_checks = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._visible_tasks))
            for row, task in enumerate(self._visible_tasks):
                vid = task.track.video_id
                self._row_by_id[vid] = row
                self._row_meta_signature[vid] = self._make_meta_signature(task)

                chk_item = QTableWidgetItem()
                chk_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
                chk_item.setCheckState(Qt.CheckState.Checked if vid in self._checked_ids else Qt.CheckState.Unchecked)
                chk_item.setData(Qt.ItemDataRole.UserRole, vid)
                self.table.setItem(row, _COL_CHECK, chk_item)

                title_item = QTableWidgetItem()
                title_item.setToolTip(self._build_row_tooltip(task))
                self.table.setItem(row, _COL_TITLE, title_item)
                title_widget = _TitleCellWidget(self.table)
                title_widget.update_content(task, vid == self._playing_video_id, self._theme)
                self._title_widgets[vid] = title_widget
                self.table.setCellWidget(row, _COL_TITLE, title_widget)

                status_container = QWidget(self.table)
                status_container.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                status_layout = QHBoxLayout(status_container)
                status_layout.setContentsMargins(6, 4, 6, 4)
                status_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
                pill = QLabel(self._resolve_status_text(task), status_container)
                pill.setObjectName("queueStatusBadge")
                pill.setProperty("status", task.status.value)
                pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
                pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                pill.setToolTip(task.error_message or pill.text())
                status_layout.addWidget(pill)
                self._status_pills[vid] = pill
                self.table.setCellWidget(row, _COL_STATUS, status_container)

                bar = QProgressBar(self.table)
                bar.setObjectName("queueRowProgress")
                bar.setRange(0, 100)
                bar.setProperty("status", task.status.value)
                self._progress_bars[vid] = bar
                prog_container = QWidget(self.table)
                prog_container.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                prog_layout = QHBoxLayout(prog_container)
                prog_layout.setContentsMargins(6, 0, 6, 0)
                prog_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
                prog_layout.addWidget(bar)
                self.table.setCellWidget(row, _COL_PROGRESS, prog_container)

                speed_item = QTableWidgetItem("—")
                speed_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_SPEED, speed_item)
                self._sync_row_progress(row, task)

                self.table.setCellWidget(row, _COL_ACTIONS, self._build_actions(task))
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing_checks = False

    def _make_meta_signature(self, task: DownloadTask) -> tuple[DownloadStatus, str, str, str]:
        return (
            task.status,
            task.error_message or "",
            task.file_path or "",
            task.track.media_type,
        )

    def _build_row_tooltip(self, task: DownloadTask) -> str:
        if task.error_message:
            return f"{task.track.title}\n\n{tr('queue.error_inline', msg=task.error_message)}"
        parts = [task.track.title]
        if task.track.artist:
            parts.append(task.track.artist)
        if task.file_path:
            parts.append(task.file_path)
        return "\n".join(parts)

    def _resolve_status_text(self, task: DownloadTask) -> str:
        if task.status == DownloadStatus.DOWNLOADING:
            override = self._status_overrides.get(task.track.video_id)
            if override:
                return override
        key = _STATUS_LABEL_KEYS.get(task.status)
        return tr(key) if key else task.status.value

    def _update_row_metadata(self, row: int, task: DownloadTask) -> None:
        vid = task.track.video_id
        title_item = self.table.item(row, _COL_TITLE)
        if title_item is not None:
            title_item.setToolTip(self._build_row_tooltip(task))

        title_widget = self._title_widgets.get(vid)
        if title_widget is not None:
            title_widget.update_content(task, vid == self._playing_video_id, self._theme)

        pill = self._status_pills.get(vid)
        if pill is not None:
            status_text = self._resolve_status_text(task)
            pill.setText(status_text)
            pill.setProperty("status", task.status.value)
            pill.setToolTip(task.error_message or status_text)
            _repolish(pill)

        bar = self._progress_bars.get(vid)
        if bar is not None:
            bar.setProperty("status", task.status.value)
            _repolish(bar)

        self.table.setCellWidget(row, _COL_ACTIONS, self._build_actions(task))

    def _sync_row_progress(self, row: int, task: DownloadTask) -> None:
        vid = task.track.video_id
        pct = int(round(task.progress_percent))
        speed_text = _format_speed_and_eta(
            task.speed_bps,
            task.eta_sec,
            task.status == DownloadStatus.DOWNLOADING,
        )
        if self._last_progress_value.get(vid) == (pct, speed_text):
            return
        self._last_progress_value[vid] = (pct, speed_text)

        bar = self._progress_bars.get(vid)
        if bar is not None:
            bar.setValue(pct)
        speed_item = self.table.item(row, _COL_SPEED)
        if speed_item is not None:
            speed_item.setText(speed_text)

    def _update_filter_counts(self) -> None:
        counts = {
            _FILTER_ALL: len(self._last_tasks),
            _FILTER_DOWNLOADING: 0,
            _FILTER_PENDING: 0,
            _FILTER_DONE: 0,
            _FILTER_ERROR: 0,
        }
        for task in self._last_tasks:
            if task.status == DownloadStatus.DOWNLOADING:
                counts[_FILTER_DOWNLOADING] += 1
            elif task.status == DownloadStatus.PENDING:
                counts[_FILTER_PENDING] += 1
            elif task.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED):
                counts[_FILTER_DONE] += 1
            else:
                counts[_FILTER_ERROR] += 1

        for key, label_key in _FILTER_GROUPS:
            btn = self._filter_buttons[key]
            label = tr(label_key)
            btn.setText(f"{label} ({counts[key]})" if counts[key] > 0 else label)

    def _update_aggregate_summary(self) -> None:
        total = len(self._last_tasks)
        active_count = sum(
            1 for t in self._last_tasks if t.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING)
        )
        done_count = sum(
            1 for t in self._last_tasks if t.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED)
        )
        error_count = sum(
            1
            for t in self._last_tasks
            if t.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED, DownloadStatus.MISSING)
        )
        downloading_tasks = [t for t in self._last_tasks if t.status == DownloadStatus.DOWNLOADING]
        clearable_count = done_count + error_count

        self.stop_all_button.setEnabled(active_count > 0)
        self.clear_button.setEnabled(clearable_count > 0)

        if total == 0:
            self.summary_label.setText(tr("queue.summary_empty"))
            self.aggregate_stats_label.hide()
            self.overall_progress.hide()
            return

        if active_count > 0:
            self.summary_label.setText(tr("queue.summary_active", done=done_count, total=total))
        elif error_count > 0:
            self.summary_label.setText(
                tr("queue.summary_error", done=done_count, total=total, err=error_count)
            )
        else:
            self.summary_label.setText(tr("queue.summary_done", done=done_count, total=total))

        # Overall weighted progress across all non-cancelled tasks.
        weighted_sum = 0.0
        weighted_total = 0
        for task in self._last_tasks:
            if task.status == DownloadStatus.CANCELLED:
                continue
            weighted_total += 1
            if task.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED):
                weighted_sum += 100.0
            elif task.status == DownloadStatus.DOWNLOADING:
                weighted_sum += max(0.0, min(100.0, task.progress_percent))

        overall_pct = int(round(weighted_sum / weighted_total)) if weighted_total > 0 else 0
        self.overall_progress.setValue(overall_pct)
        self.overall_progress.setProperty("status", "completed" if active_count == 0 and error_count == 0 else "downloading")
        _repolish(self.overall_progress)
        self.overall_progress.show()

        parts: list[str] = [f"{overall_pct}%"]
        if active_count > 0:
            parts.append(tr("queue.stats_active", count=active_count))
        if error_count > 0 and active_count > 0:
            parts.append(tr("queue.stats_error", count=error_count))
        if downloading_tasks:
            total_speed = sum(max(0.0, t.speed_bps) for t in downloading_tasks)
            if total_speed > 0:
                parts.append(format_speed(total_speed))
            etas = [t.eta_sec for t in downloading_tasks if isinstance(t.eta_sec, int) and t.eta_sec > 0]
            if etas:
                parts.append(format_eta(max(etas)))

        self.aggregate_stats_label.setText(" · ".join(parts))
        self.aggregate_stats_label.show()

    def _set_active_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        for key, btn in self._filter_buttons.items():
            active = key == filter_key
            btn.setChecked(active)
            btn.setProperty("active", "true" if active else "false")
            _repolish(btn)
        self._render_visible_tasks(force_rebuild=False)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def _on_media_filter_changed(self, _index: int) -> None:
        self._media_filter = str(self.media_filter_combo.currentData() or "all")
        self._render_visible_tasks(force_rebuild=False)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def _on_search_debounced(self) -> None:
        self._search_query = self.search_input.text().strip().casefold()
        self._render_visible_tasks(force_rebuild=False)
        self._refresh_empty_state()
        self._refresh_selection_ui()

    def _reset_filters(self) -> None:
        self._search_timer.stop()
        self._search_query = ""
        self._media_filter = "all"
        self.media_filter_combo.blockSignals(True)
        self.media_filter_combo.setCurrentIndex(0)
        self.media_filter_combo.blockSignals(False)
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self._set_active_filter(_FILTER_ALL)

    def _refresh_empty_state(self) -> None:
        if self._visible_tasks:
            self._stack.setCurrentWidget(self.table)
            return

        if not self._last_tasks:
            self._empty_title_label.setText(tr("queue.empty_title"))
            self._empty_subtitle_label.setText(tr("queue.empty_subtitle"))
            self._reset_filter_button.hide()
        else:
            self._empty_title_label.setText(tr("queue.filtered_empty_title"))
            self._empty_subtitle_label.setText(tr("queue.filtered_empty_subtitle"))
            self._reset_filter_button.show()
        self._stack.setCurrentWidget(self._empty_state)

    def _on_select_all_changed(self, state: int) -> None:
        if self._syncing_checks:
            return
        checked = Qt.CheckState(state) == Qt.CheckState.Checked
        self._syncing_checks = True
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, _COL_CHECK)
                if item is None:
                    continue
                vid = item.data(Qt.ItemDataRole.UserRole)
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if isinstance(vid, str):
                    if checked:
                        self._checked_ids.add(vid)
                    else:
                        self._checked_ids.discard(vid)
        finally:
            self._syncing_checks = False
        self._refresh_selection_ui()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_checks or item.column() != _COL_CHECK:
            return
        vid = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(vid, str):
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_ids.add(vid)
        else:
            self._checked_ids.discard(vid)
        self._refresh_selection_ui()

    def _refresh_selection_ui(self) -> None:
        visible_total = len(self._visible_tasks)
        targets = self.get_target_video_ids()
        has_targets = len(targets) > 0

        self.bulk_promote_button.setEnabled(has_targets)
        self.bulk_retry_button.setEnabled(has_targets)
        self.bulk_cancel_button.setEnabled(has_targets)
        self.bulk_remove_button.setEnabled(has_targets)
        self._bulk_count_label.setText(tr("queue.bulk_count", count=len(targets)))
        self._bulk_bar.setVisible(has_targets)

        visible_checked = sum(1 for t in self._visible_tasks if t.track.video_id in self._checked_ids)
        self._syncing_checks = True
        try:
            self.select_all_cb.setEnabled(visible_total > 0)
            self.select_all_cb.setChecked(visible_total > 0 and visible_checked == visible_total)
        finally:
            self._syncing_checks = False

    def _emit_bulk(self, signal: pyqtSignal) -> None:
        targets = self.get_target_video_ids()
        if targets:
            signal.emit(targets)

    def _on_cell_double_clicked(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._visible_tasks)):
            return
        task = self._visible_tasks[row]
        if task.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED):
            self.play_requested.emit(task.track.video_id)
        elif task.status == DownloadStatus.FAILED and task.error_message:
            self._show_error_details(task)

    def _on_context_menu(self, pos: QPoint) -> None:
        row = self.table.rowAt(pos.y())
        if not (0 <= row < len(self._visible_tasks)):
            return
        task = self._visible_tasks[row]
        vid = task.track.video_id

        targets = self.get_target_video_ids()
        multi = len(targets) > 1 and vid in targets

        menu = QMenu(self)
        fg = theme_icon_color(self._theme)
        danger = "#f87171" if self._theme == "dark" else "#b91c1c"

        if not multi:
            if task.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED):
                play_act = QAction(get_icon("play", fg, 15), tr("queue.ctx_play"), menu)
                play_act.triggered.connect(lambda: self.play_requested.emit(vid))
                menu.addAction(play_act)
                if task.file_path:
                    open_act = QAction(get_icon("folder", fg, 15), tr("common.open_file_folder"), menu)
                    open_act.triggered.connect(lambda: self.open_folder_requested.emit(task.file_path or ""))
                    menu.addAction(open_act)
            elif task.status == DownloadStatus.PENDING:
                prio_act = QAction(get_icon("priority", fg, 15), tr("queue.ctx_promote"), menu)
                prio_act.triggered.connect(lambda: self.promote_requested.emit(vid))
                menu.addAction(prio_act)
                cancel_act = QAction(get_icon("cancel", danger, 15), tr("queue.ctx_cancel"), menu)
                cancel_act.triggered.connect(lambda: self.cancel_requested.emit(vid))
                menu.addAction(cancel_act)
            elif task.status == DownloadStatus.DOWNLOADING:
                cancel_act = QAction(get_icon("cancel", danger, 15), tr("queue.ctx_stop"), menu)
                cancel_act.triggered.connect(lambda: self.cancel_requested.emit(vid))
                menu.addAction(cancel_act)
            elif task.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
                retry_act = QAction(get_icon("refresh", fg, 15), tr("queue.ctx_retry"), menu)
                retry_act.triggered.connect(lambda: self.retry_requested.emit(vid))
                menu.addAction(retry_act)
                if task.error_message:
                    err_act = QAction(get_icon("warning", danger, 15), tr("queue.ctx_error"), menu)
                    err_act.triggered.connect(lambda: self._show_error_details(task))
                    menu.addAction(err_act)

            if task.track.source_url:
                menu.addSeparator()
                copy_act = QAction(get_icon("external_link", fg, 15), tr("queue.ctx_copy_url"), menu)
                copy_act.triggered.connect(lambda: QApplication.clipboard().setText(task.track.source_url))
                menu.addAction(copy_act)

            remove_act = QAction(get_icon("trash", danger, 15), tr("queue.ctx_remove"), menu)
            remove_act.triggered.connect(lambda: self.bulk_remove_requested.emit([vid]))
            menu.addAction(remove_act)
        else:
            prio_act = QAction(get_icon("priority", fg, 15), tr("queue.ctx_bulk_promote", count=len(targets)), menu)
            prio_act.triggered.connect(lambda: self.bulk_promote_requested.emit(targets))
            menu.addAction(prio_act)

            retry_act = QAction(get_icon("refresh", fg, 15), tr("queue.ctx_bulk_retry", count=len(targets)), menu)
            retry_act.triggered.connect(lambda: self.bulk_retry_requested.emit(targets))
            menu.addAction(retry_act)

            cancel_act = QAction(get_icon("cancel", danger, 15), tr("queue.ctx_bulk_cancel", count=len(targets)), menu)
            cancel_act.triggered.connect(lambda: self.bulk_cancel_requested.emit(targets))
            menu.addAction(cancel_act)

            remove_act = QAction(get_icon("trash", danger, 15), tr("queue.ctx_bulk_remove", count=len(targets)), menu)
            remove_act.triggered.connect(lambda: self.bulk_remove_requested.emit(targets))
            menu.addAction(remove_act)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _show_error_details(self, task: DownloadTask) -> None:
        QMessageBox.information(
            self,
            tr("queue.error_dialog_title"),
            tr(
                "queue.error_dialog_msg",
                title=task.track.title,
                vid=task.track.video_id,
                err=task.error_message or tr("queue.error_no_detail"),
            ),
        )

    def _build_actions(self, task: DownloadTask) -> QWidget:
        vid = task.track.video_id
        fg = theme_icon_color(self._theme)
        danger_fg = "#f87171" if self._theme == "dark" else "#b91c1c"
        container = QWidget(self.table)
        row_layout = QHBoxLayout(container)
        row_layout.setContentsMargins(4, 2, 4, 2)
        row_layout.setSpacing(4)
        row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if task.status in (DownloadStatus.COMPLETED, DownloadStatus.CACHED):
            play_btn = _make_icon_button("play", tr("queue.ctx_play"), fg, parent=container)
            play_btn.clicked.connect(lambda _, v=vid: self.play_requested.emit(v))
            row_layout.addWidget(play_btn)
            if task.file_path:
                folder_btn = _make_icon_button("folder", tr("common.open_file_folder"), fg, parent=container)
                folder_btn.clicked.connect(lambda _, p=task.file_path: self.open_folder_requested.emit(p))
                row_layout.addWidget(folder_btn)
        elif task.status == DownloadStatus.PENDING:
            prio_btn = _make_icon_button("priority", tr("queue.ctx_promote"), fg, parent=container)
            prio_btn.clicked.connect(lambda _, v=vid: self.promote_requested.emit(v))
            cancel_btn = _make_icon_button("cancel", tr("queue.ctx_cancel"), danger_fg, "dangerIconButton", container)
            cancel_btn.clicked.connect(lambda _, v=vid: self.cancel_requested.emit(v))
            row_layout.addWidget(prio_btn)
            row_layout.addWidget(cancel_btn)
        elif task.status == DownloadStatus.DOWNLOADING:
            cancel_btn = _make_icon_button("cancel", tr("queue.ctx_stop"), danger_fg, "dangerIconButton", container)
            cancel_btn.clicked.connect(lambda _, v=vid: self.cancel_requested.emit(v))
            row_layout.addWidget(cancel_btn)
        elif task.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
            retry_btn = _make_icon_button("refresh", tr("queue.ctx_retry"), fg, parent=container)
            retry_btn.clicked.connect(lambda _, v=vid: self.retry_requested.emit(v))
            row_layout.addWidget(retry_btn)
            if task.error_message:
                err_btn = _make_icon_button("info", tr("queue.ctx_error"), danger_fg, "dangerIconButton", container)
                err_btn.clicked.connect(lambda _, t=task: self._show_error_details(t))
                row_layout.addWidget(err_btn)

        return container
