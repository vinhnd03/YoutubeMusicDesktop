from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.models import DownloadRecord
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.controls import NoWheelComboBox
from src.ui.widgets.player_bar import format_duration_ms

_COL_CHECK = 0
_COL_TITLE = 1
_COL_ARTIST = 2
_COL_DURATION = 3
_COL_BITRATE = 4
_COL_SIZE = 5
_COL_ACTIONS = 6

_MEDIA_FILTERS = (
    ("all", "common.all"),
    ("audio", "common.music"),
    ("video", "common.video"),
)

_SORT_MODES = (
    ("newest", "history.sort_newest"),
    ("most_played", "history.sort_most_played"),
    ("recently_played", "history.sort_recently_played"),
    ("largest", "history.sort_largest"),
)


def _format_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "—"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _make_icon_button(icon_name: str, tooltip: str, color: str, obj_name: str = "iconButton", parent=None) -> QPushButton:
    btn = QPushButton(parent)
    btn.setObjectName(obj_name)
    btn.setFixedSize(30, 30)
    btn.setIconSize(QSize(15, 15))
    btn.setIcon(get_icon(icon_name, color, 17))
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


class HistoryTable(QWidget):
    """Tab displaying persistent download history with media filters, bulk selection, and debounced search."""

    search_changed = pyqtSignal(str)
    play_requested = pyqtSignal(str)
    redownload_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)
    bulk_redownload_requested = pyqtSignal(list)
    bulk_delete_requested = pyqtSignal(list)
    add_to_playlist_requested = pyqtSignal(list)  # list[str] audio video_ids
    edit_metadata_requested = pyqtSignal(str)  # video_id

    def __init__(self, theme: str = "dark", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._all_records: list[DownloadRecord] = []
        self._last_records: list[DownloadRecord] = []
        self._checked_ids: set[str] = set()
        self._playing_video_id: str | None = None
        self._syncing_checks = False
        self._media_filter = "all"
        self._sort_mode = "newest"

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(lambda: self.search_changed.emit(self.search_input.text()))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.select_all_cb = QCheckBox(self)
        self.select_all_cb.setToolTip(tr("history.select_all_tip"))
        self.select_all_cb.stateChanged.connect(self._on_select_all_changed)

        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label_key in _MEDIA_FILTERS:
            btn = QPushButton(tr(label_key), self)
            btn.setObjectName("queueFilterChip")
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.setProperty("active", "true" if key == "all" else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self.set_media_filter(k))
            self._filter_buttons[key] = btn

        self.search_icon_label = QLabel(self)
        self.search_icon_label.setFixedSize(20, 20)

        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText(tr("history.search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda _text: self._search_timer.start())

        self.count_label = QLabel(tr("history.count", count=0), self)
        self.count_label.setObjectName("mutedLabel")

        self.add_to_playlist_button = QPushButton(tr("history.add_to_playlist"), self)
        self.add_to_playlist_button.setObjectName("queueToolbarBtn")
        self.add_to_playlist_button.setToolTip(tr("history.add_to_playlist_tip"))
        self.add_to_playlist_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_to_playlist_button.clicked.connect(self._emit_add_to_playlist)

        self.bulk_redownload_button = QPushButton(self)
        self.bulk_redownload_button.setObjectName("iconButton")
        self.bulk_redownload_button.setFixedSize(34, 34)
        self.bulk_redownload_button.setIconSize(QSize(17, 17))
        self.bulk_redownload_button.setToolTip(tr("history.bulk_redownload_tip"))
        self.bulk_redownload_button.setAccessibleName(tr("history.bulk_redownload_acc"))
        self.bulk_redownload_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_redownload_button.clicked.connect(lambda: self._emit_bulk(self.bulk_redownload_requested))

        self.bulk_delete_button = QPushButton(self)
        self.bulk_delete_button.setObjectName("dangerIconButton")
        self.bulk_delete_button.setFixedSize(34, 34)
        self.bulk_delete_button.setIconSize(QSize(17, 17))
        self.bulk_delete_button.setToolTip(tr("history.bulk_delete_tip"))
        self.bulk_delete_button.setAccessibleName(tr("history.bulk_delete_acc"))
        self.bulk_delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_delete_button.clicked.connect(lambda: self._emit_bulk(self.bulk_delete_requested))

        self.sort_combo = NoWheelComboBox(self)
        self.sort_combo.setMinimumWidth(148)
        for skey, slabel in _SORT_MODES:
            self.sort_combo.addItem(tr(slabel), skey)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)

        toolbar_chips = QHBoxLayout()
        toolbar_chips.setSpacing(6)
        toolbar_chips.addWidget(self.select_all_cb)
        for key, _lk in _MEDIA_FILTERS:
            toolbar_chips.addWidget(self._filter_buttons[key])
        toolbar_chips.addStretch()
        toolbar_chips.addWidget(self.sort_combo)

        toolbar.addWidget(self.search_icon_label)
        toolbar.addWidget(self.search_input, stretch=1)
        toolbar.addWidget(self.count_label)
        toolbar.addWidget(self.add_to_playlist_button)
        toolbar.addWidget(self.bulk_redownload_button)
        toolbar.addWidget(self.bulk_delete_button)

        self.table = QTableWidget(0, 7, self)
        self._update_headers()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(_COL_CHECK, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_CHECK, 38)
        header.setSectionResizeMode(_COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_ARTIST, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(_COL_ARTIST, 180)
        header.setSectionResizeMode(_COL_DURATION, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_DURATION, 84)
        header.setSectionResizeMode(_COL_BITRATE, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_BITRATE, 118)
        header.setSectionResizeMode(_COL_SIZE, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_SIZE, 92)
        header.setSectionResizeMode(_COL_ACTIONS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_ACTIONS, 218)

        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._refresh_selection_ui)

        layout.addLayout(toolbar_chips)
        layout.addLayout(toolbar)
        layout.addWidget(self.table, stretch=1)
        self.apply_icon_theme(theme)
        self._refresh_selection_ui()

    @property
    def media_filter(self) -> str:
        return self._media_filter

    def _update_headers(self) -> None:
        self.table.setHorizontalHeaderLabels(
            [
                "",
                tr("history.col_title"),
                tr("history.col_artist"),
                tr("history.col_duration"),
                tr("history.col_quality"),
                tr("history.col_size"),
                tr("history.col_actions"),
            ]
        )

    def retranslate_ui(self) -> None:
        self.select_all_cb.setToolTip(tr("history.select_all_tip"))
        self.search_input.setPlaceholderText(tr("history.search_placeholder"))
        self.add_to_playlist_button.setText(tr("history.add_to_playlist"))
        self.add_to_playlist_button.setToolTip(tr("history.add_to_playlist_tip"))
        self.bulk_redownload_button.setToolTip(tr("history.bulk_redownload_tip"))
        self.bulk_redownload_button.setAccessibleName(tr("history.bulk_redownload_acc"))
        self.bulk_delete_button.setToolTip(tr("history.bulk_delete_tip"))
        self.bulk_delete_button.setAccessibleName(tr("history.bulk_delete_acc"))
        self._update_headers()
        self.sort_combo.blockSignals(True)
        for i, (_skey, slabel) in enumerate(_SORT_MODES):
            self.sort_combo.setItemText(i, tr(slabel))
        self.sort_combo.blockSignals(False)
        self._update_filter_counts()
        self._render_records()

    def _on_sort_changed(self) -> None:
        self._sort_mode = str(self.sort_combo.currentData() or "newest")
        self._apply_filter_and_render()

    @property
    def sort_mode(self) -> str:
        return self._sort_mode

    def set_sort_mode(self, mode: str) -> None:
        valid = {k for k, _ in _SORT_MODES}
        target = mode if mode in valid else "newest"
        self._sort_mode = target
        idx = self.sort_combo.findData(target)
        if idx >= 0:
            self.sort_combo.blockSignals(True)
            self.sort_combo.setCurrentIndex(idx)
            self.sort_combo.blockSignals(False)
        self._apply_filter_and_render()

    def set_media_filter(self, filter_key: str) -> None:
        if filter_key not in self._filter_buttons:
            filter_key = "all"
        self._media_filter = filter_key
        for key, btn in self._filter_buttons.items():
            active = key == filter_key
            btn.setChecked(active)
            btn.setProperty("active", "true" if active else "false")
            _repolish(btn)
        self._apply_filter_and_render()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        danger = "#f87171" if theme == "dark" else "#b91c1c"
        self.search_icon_label.setPixmap(get_icon("search", fg, 18).pixmap(18, 18))
        self.add_to_playlist_button.setIcon(get_icon("playlist", fg, 15))
        self.bulk_redownload_button.setIcon(get_icon("refresh", fg, 17))
        self.bulk_delete_button.setIcon(get_icon("trash", danger, 17))
        if self._last_records:
            self._render_records()

    def get_target_video_ids(self) -> list[str]:
        """Return checked video IDs among visible rows if any are checked, else highlighted rows."""
        if self._checked_ids:
            return [r.video_id for r in self._last_records if r.video_id in self._checked_ids]
        selected_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        result: list[str] = []
        for row in selected_rows:
            item = self.table.item(row, _COL_CHECK)
            if item is not None:
                vid = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(vid, str):
                    result.append(vid)
        return result

    def set_records(self, records: list[DownloadRecord]) -> None:
        self._all_records = list(records)
        valid_ids = {r.video_id for r in self._all_records}
        self._checked_ids &= valid_ids
        self._update_filter_counts()
        self._apply_filter_and_render()

    def _update_filter_counts(self) -> None:
        counts = {
            "all": len(self._all_records),
            "audio": sum(1 for r in self._all_records if r.media_type == "audio"),
            "video": sum(1 for r in self._all_records if r.media_type == "video"),
        }
        for key, label_key in _MEDIA_FILTERS:
            btn = self._filter_buttons[key]
            c = counts[key]
            btn.setText(f"{tr(label_key)} ({c})" if c > 0 else tr(label_key))

    def _apply_filter_and_render(self) -> None:
        if self._media_filter == "all":
            filtered = list(self._all_records)
        else:
            filtered = [r for r in self._all_records if r.media_type == self._media_filter]
        if self._sort_mode == "most_played":
            filtered.sort(key=lambda r: (r.play_count, r.last_played_at or "", r.created_at), reverse=True)
        elif self._sort_mode == "recently_played":
            filtered.sort(key=lambda r: (r.last_played_at or "", r.play_count, r.created_at), reverse=True)
        elif self._sort_mode == "largest":
            filtered.sort(key=lambda r: (r.file_size_bytes, r.created_at), reverse=True)
        else:
            filtered.sort(key=lambda r: (r.created_at, r.id or 0), reverse=True)
        self._last_records = filtered
        self._render_records()

    def _render_records(self) -> None:
        records = self._last_records
        self._syncing_checks = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(records))
            for row, rec in enumerate(records):
                vid = rec.video_id
                chk_item = QTableWidgetItem()
                chk_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
                chk_item.setCheckState(Qt.CheckState.Checked if vid in self._checked_ids else Qt.CheckState.Unchecked)
                chk_item.setData(Qt.ItemDataRole.UserRole, vid)
                self.table.setItem(row, _COL_CHECK, chk_item)

                title_item = QTableWidgetItem(rec.title)
                tooltip_lines = [rec.file_path]
                if rec.play_count > 0:
                    tooltip_lines.append(tr("history.plays_tooltip", count=rec.play_count))
                if rec.last_played_at:
                    tooltip_lines.append(tr("history.last_played_tooltip", ts=rec.last_played_at))
                title_item.setToolTip("\n".join(tooltip_lines))
                self.table.setItem(row, _COL_TITLE, title_item)

                self.table.setItem(row, _COL_ARTIST, QTableWidgetItem(rec.artist or "—"))

                dur_item = QTableWidgetItem(format_duration_ms(rec.duration_sec * 1000))
                dur_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_DURATION, dur_item)

                if rec.quality_label:
                    quality_text = rec.quality_label
                elif rec.media_type == "video":
                    quality_text = rec.audio_format.upper()
                else:
                    quality_text = f"{rec.audio_format.upper()} · {rec.bitrate_kbps}k"
                br_item = QTableWidgetItem(quality_text)
                br_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_BITRATE, br_item)

                size_text = _format_size(rec.file_size_bytes)
                if self._sort_mode in ("most_played", "recently_played") and rec.play_count > 0:
                    size_text = f"{rec.play_count}× · {size_text}"
                size_item = QTableWidgetItem(size_text)
                size_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_SIZE, size_item)

                self.table.setCellWidget(row, _COL_ACTIONS, self._build_actions(rec))
                self._apply_row_playing_style(row, vid == self._playing_video_id)
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing_checks = False
        self._refresh_selection_ui()

    def mark_playing(self, video_id: str | None) -> None:
        self._playing_video_id = video_id
        for row, rec in enumerate(self._last_records):
            self._apply_row_playing_style(row, video_id is not None and rec.video_id == video_id)

    def _apply_row_playing_style(self, row: int, is_playing: bool) -> None:
        item = self.table.item(row, _COL_TITLE)
        if item is None:
            return
        font = QFont(item.font())
        font.setBold(is_playing)
        item.setFont(font)
        if is_playing:
            accent = QColor("#60a5fa" if self._theme == "dark" else "#1d4ed8")
            item.setForeground(accent)
        else:
            normal = QColor("#e6e9ef" if self._theme == "dark" else "#1f2937")
            item.setForeground(normal)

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
        total = len(self._last_records)
        targets = self.get_target_video_ids()
        has_targets = len(targets) > 0
        audio_targets = self._filter_audio_video_ids(targets)

        self.add_to_playlist_button.setEnabled(len(audio_targets) > 0)
        self.bulk_redownload_button.setEnabled(has_targets)
        self.bulk_delete_button.setEnabled(has_targets)

        visible_checked = sum(1 for r in self._last_records if r.video_id in self._checked_ids)
        self._syncing_checks = True
        try:
            self.select_all_cb.setEnabled(total > 0)
            self.select_all_cb.setChecked(total > 0 and visible_checked == total)
        finally:
            self._syncing_checks = False

        base = tr("history.count", count=total)
        if has_targets:
            self.count_label.setText(tr("common.count_with_selection", base=base, selected=len(targets)))
        else:
            self.count_label.setText(base)

    def _filter_audio_video_ids(self, video_ids: list[str]) -> list[str]:
        by_id = {rec.video_id: rec for rec in self._last_records}
        return [vid for vid in video_ids if (rec := by_id.get(vid)) is not None and rec.media_type == "audio"]

    def _emit_add_to_playlist(self) -> None:
        audio_targets = self._filter_audio_video_ids(self.get_target_video_ids())
        if audio_targets:
            self.add_to_playlist_requested.emit(audio_targets)

    def _emit_bulk(self, signal: pyqtSignal) -> None:
        targets = self.get_target_video_ids()
        if targets:
            signal.emit(targets)

    def _build_actions(self, rec: DownloadRecord) -> QWidget:
        vid = rec.video_id
        fg = theme_icon_color(self._theme)
        danger_fg = "#f87171" if self._theme == "dark" else "#b91c1c"
        container = QWidget(self)
        container.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(container)
        row_layout.setContentsMargins(4, 2, 4, 2)
        row_layout.setSpacing(6)
        row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        play_btn = _make_icon_button("play", tr("history.action_play"), fg, parent=container)
        play_btn.clicked.connect(lambda _=False, v=vid: self.play_requested.emit(v))
        row_layout.addWidget(play_btn)

        if rec.media_type == "audio":
            pl_btn = _make_icon_button("playlist", tr("history.action_playlist"), fg, parent=container)
            pl_btn.clicked.connect(lambda _=False, v=vid: self.add_to_playlist_requested.emit([v]))
            row_layout.addWidget(pl_btn)

        edit_btn = _make_icon_button("edit", tr("meta.action_edit"), fg, parent=container)
        edit_btn.clicked.connect(lambda _=False, v=vid: self.edit_metadata_requested.emit(v))
        row_layout.addWidget(edit_btn)

        open_btn = _make_icon_button("folder", tr("common.open_file_folder"), fg, parent=container)
        open_btn.clicked.connect(lambda _=False, p=rec.file_path: self.open_folder_requested.emit(p))

        retry_btn = _make_icon_button("refresh", tr("history.action_redownload"), fg, parent=container)
        retry_btn.clicked.connect(lambda _=False, v=vid: self.redownload_requested.emit(v))

        del_btn = _make_icon_button("trash", tr("history.action_delete"), danger_fg, "dangerIconButton", container)
        del_btn.clicked.connect(lambda _=False, v=vid: self.delete_requested.emit(v))

        row_layout.addWidget(open_btn)
        row_layout.addWidget(retry_btn)
        row_layout.addWidget(del_btn)
        return container
