from __future__ import annotations

from pathlib import Path
from typing import Optional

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

from src.core.local_library import LocalMediaItem
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.loading import IndeterminateProgressBar
from src.ui.widgets.player_bar import format_duration_ms

_COL_CHECK = 0
_COL_TITLE = 1
_COL_ARTIST = 2
_COL_TYPE = 3
_COL_DURATION = 4
_COL_SIZE = 5
_COL_ACTIONS = 6

_MEDIA_FILTERS = (
    ("all", "common.all"),
    ("audio", "common.music"),
    ("video", "common.video"),
    ("image", "common.image"),
)

_SORT_KEYS = {
    _COL_TITLE: lambda item: item.title.casefold(),
    _COL_ARTIST: lambda item: (item.artist.casefold(), item.title.casefold()),
    _COL_TYPE: lambda item: (item.extension.casefold(), item.title.casefold()),
    _COL_DURATION: lambda item: item.duration_sec,
    _COL_SIZE: lambda item: item.file_size_bytes,
}


def _format_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "—"
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / 1024:.0f} KB"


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


class LocalMusicPanel(QWidget):
    """Tab for browsing, filtering, playing, sorting, and safely deleting files from a local folder."""

    folder_select_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    open_current_folder_requested = pyqtSignal()
    play_requested = pyqtSignal(str)  # file_path
    open_file_folder_requested = pyqtSignal(str)  # file_path
    delete_requested = pyqtSignal(str)  # file_path
    bulk_delete_requested = pyqtSignal(list)  # list[str] file paths
    add_to_playlist_requested = pyqtSignal(list)  # list[str] audio file paths
    edit_metadata_requested = pyqtSignal(str)  # file_path
    recursive_changed = pyqtSignal(bool)

    def __init__(self, theme: str = "dark", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._current_folder: str = ""
        self._all_items: list[LocalMediaItem] = []
        self._visible_items: list[LocalMediaItem] = []
        self._checked_paths: set[str] = set()
        self._playing_track_id: Optional[str] = None
        self._syncing_checks = False
        self._sort_col: int = _COL_TITLE
        self._sort_asc: bool = True
        self._media_filter = "all"

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._apply_filter_and_render)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # Row 1: Folder selector toolbar
        folder_bar = QHBoxLayout()
        folder_bar.setSpacing(8)

        self.choose_folder_button = QPushButton(tr("local.choose_folder"), self)
        self.choose_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose_folder_button.setToolTip(tr("local.choose_folder_tip"))
        self.choose_folder_button.clicked.connect(self.folder_select_requested.emit)

        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("iconButton")
        self.refresh_button.setFixedSize(34, 34)
        self.refresh_button.setIconSize(QSize(17, 17))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setToolTip(tr("local.refresh_tip"))
        self.refresh_button.setAccessibleName(tr("local.refresh_acc"))
        self.refresh_button.setEnabled(False)
        self.refresh_button.clicked.connect(self.refresh_requested.emit)

        self.open_folder_button = QPushButton(self)
        self.open_folder_button.setObjectName("iconButton")
        self.open_folder_button.setFixedSize(34, 34)
        self.open_folder_button.setIconSize(QSize(17, 17))
        self.open_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_button.setToolTip(tr("local.open_folder_tip"))
        self.open_folder_button.setAccessibleName(tr("local.open_folder_acc"))
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self.open_current_folder_requested.emit)

        self.folder_path_label = QLabel(tr("local.no_folder"), self)
        self.folder_path_label.setObjectName("mutedLabel")
        self.folder_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.recursive_cb = QCheckBox(tr("local.scan_recursive"), self)
        self.recursive_cb.setToolTip(tr("local.scan_recursive_tip"))
        self.recursive_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recursive_cb.toggled.connect(self.recursive_changed.emit)

        folder_bar.addWidget(self.choose_folder_button)
        folder_bar.addWidget(self.refresh_button)
        folder_bar.addWidget(self.open_folder_button)
        folder_bar.addWidget(self.folder_path_label, stretch=1)
        folder_bar.addWidget(self.recursive_cb)

        # Row 2: Selection, media type filters, search, count, actions
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.select_all_cb = QCheckBox(self)
        self.select_all_cb.setToolTip(tr("local.select_all_tip"))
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
        self.search_input.setPlaceholderText(tr("local.search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda _text: self._search_timer.start())

        self.count_label = QLabel(tr("local.count", count=0), self)
        self.count_label.setObjectName("mutedLabel")

        self.add_to_playlist_button = QPushButton(tr("history.add_to_playlist"), self)
        self.add_to_playlist_button.setObjectName("queueToolbarBtn")
        self.add_to_playlist_button.setToolTip(tr("local.add_to_playlist_tip"))
        self.add_to_playlist_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_to_playlist_button.clicked.connect(self._emit_add_to_playlist)

        self.bulk_delete_button = QPushButton(self)
        self.bulk_delete_button.setObjectName("dangerIconButton")
        self.bulk_delete_button.setFixedSize(34, 34)
        self.bulk_delete_button.setIconSize(QSize(17, 17))
        self.bulk_delete_button.setToolTip(tr("local.bulk_delete_tip"))
        self.bulk_delete_button.setAccessibleName(tr("local.bulk_delete_acc"))
        self.bulk_delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_delete_button.clicked.connect(self._emit_bulk_delete)

        toolbar.addWidget(self.select_all_cb)
        for key, _lk in _MEDIA_FILTERS:
            toolbar.addWidget(self._filter_buttons[key])
        toolbar.addWidget(self.search_icon_label)
        toolbar.addWidget(self.search_input, stretch=1)
        toolbar.addWidget(self.count_label)
        toolbar.addWidget(self.add_to_playlist_button)
        toolbar.addWidget(self.bulk_delete_button)

        self.loading_bar = IndeterminateProgressBar(theme=theme, height=3, parent=self)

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
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_col, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._on_header_clicked)
        header.setSectionResizeMode(_COL_CHECK, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_CHECK, 38)
        header.setSectionResizeMode(_COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_ARTIST, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(_COL_ARTIST, 175)
        header.setSectionResizeMode(_COL_TYPE, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_TYPE, 78)
        header.setSectionResizeMode(_COL_DURATION, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_DURATION, 88)
        header.setSectionResizeMode(_COL_SIZE, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_SIZE, 94)
        header.setSectionResizeMode(_COL_ACTIONS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_ACTIONS, 186)

        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._refresh_selection_ui)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)

        layout.addLayout(folder_bar)
        layout.addLayout(toolbar)
        layout.addWidget(self.loading_bar)
        layout.addWidget(self.table, stretch=1)

        self.apply_icon_theme(theme)
        self._refresh_selection_ui()

    @property
    def current_folder(self) -> str:
        return self._current_folder

    @property
    def visible_items(self) -> list[LocalMediaItem]:
        return list(self._visible_items)

    @property
    def all_items(self) -> list[LocalMediaItem]:
        return list(self._all_items)

    @property
    def media_filter(self) -> str:
        return self._media_filter

    def _update_headers(self) -> None:
        self.table.setHorizontalHeaderLabels(
            [
                "",
                tr("local.col_title"),
                tr("local.col_artist"),
                tr("local.col_type"),
                tr("local.col_duration"),
                tr("local.col_size"),
                tr("local.col_actions"),
            ]
        )

    def retranslate_ui(self) -> None:
        self.choose_folder_button.setText(tr("local.choose_folder"))
        self.choose_folder_button.setToolTip(tr("local.choose_folder_tip"))
        self.recursive_cb.setText(tr("local.scan_recursive"))
        self.recursive_cb.setToolTip(tr("local.scan_recursive_tip"))
        self.refresh_button.setToolTip(tr("local.refresh_tip"))
        self.refresh_button.setAccessibleName(tr("local.refresh_acc"))
        self.open_folder_button.setToolTip(tr("local.open_folder_tip"))
        self.open_folder_button.setAccessibleName(tr("local.open_folder_acc"))
        if not self._current_folder:
            self.folder_path_label.setText(tr("local.no_folder"))
        self.select_all_cb.setToolTip(tr("local.select_all_tip"))
        self.search_input.setPlaceholderText(tr("local.search_placeholder"))
        self.add_to_playlist_button.setText(tr("history.add_to_playlist"))
        self.add_to_playlist_button.setToolTip(tr("local.add_to_playlist_tip"))
        self.bulk_delete_button.setToolTip(tr("local.bulk_delete_tip"))
        self.bulk_delete_button.setAccessibleName(tr("local.bulk_delete_acc"))
        self._update_headers()
        self._update_filter_counts()
        self._render_table()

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

    def _update_filter_counts(self) -> None:
        counts = {
            "all": len(self._all_items),
            "audio": sum(1 for item in self._all_items if item.media_type == "audio"),
            "video": sum(1 for item in self._all_items if item.media_type == "video"),
            "image": sum(1 for item in self._all_items if item.media_type == "image"),
        }
        for key, label_key in _MEDIA_FILTERS:
            btn = self._filter_buttons[key]
            c = counts[key]
            btn.setText(f"{tr(label_key)} ({c})" if c > 0 else tr(label_key))

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        danger = "#f87171" if theme == "dark" else "#b91c1c"
        self.choose_folder_button.setIcon(get_icon("folder", fg, 16))
        self.refresh_button.setIcon(get_icon("refresh", fg, 17))
        self.open_folder_button.setIcon(get_icon("folder", fg, 17))
        self.search_icon_label.setPixmap(get_icon("search", fg, 18).pixmap(18, 18))
        self.add_to_playlist_button.setIcon(get_icon("playlist", fg, 15))
        self.bulk_delete_button.setIcon(get_icon("trash", danger, 17))
        self.loading_bar.set_theme(theme)
        if self._visible_items:
            self._render_table()

    def set_recursive(self, enabled: bool) -> None:
        self.recursive_cb.blockSignals(True)
        self.recursive_cb.setChecked(bool(enabled))
        self.recursive_cb.blockSignals(False)

    def set_scanning(self, scanning: bool) -> None:
        self.choose_folder_button.setEnabled(not scanning)
        self.recursive_cb.setEnabled(not scanning)
        self.refresh_button.setEnabled((not scanning) and bool(self._current_folder))
        if scanning:
            self.loading_bar.start()
        else:
            self.loading_bar.stop()

    def set_folder(self, folder_path: str, items: list[LocalMediaItem]) -> None:
        self._current_folder = folder_path
        self._all_items = list(items)
        valid_paths = {item.path for item in self._all_items}
        self._checked_paths &= valid_paths

        has_folder = bool(folder_path)
        self.refresh_button.setEnabled(has_folder)
        self.open_folder_button.setEnabled(has_folder)
        if has_folder:
            self.folder_path_label.setText(folder_path)
            self.folder_path_label.setToolTip(folder_path)
        else:
            self.folder_path_label.setText(tr("local.no_folder"))
            self.folder_path_label.setToolTip("")

        self._update_filter_counts()
        self._apply_filter_and_render()

    def find_item_by_path(self, file_path: str) -> Optional[LocalMediaItem]:
        norm = str(Path(file_path).resolve()).casefold()
        for item in self._all_items:
            if str(Path(item.path).resolve()).casefold() == norm:
                return item
        return None

    def get_target_paths(self) -> list[str]:
        """Return checked file paths among visible rows if any are checked, else highlighted rows."""
        if self._checked_paths:
            return [item.path for item in self._visible_items if item.path in self._checked_paths]
        selected_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        result: list[str] = []
        for row in selected_rows:
            chk = self.table.item(row, _COL_CHECK)
            if chk is not None:
                path = chk.data(Qt.ItemDataRole.UserRole)
                if isinstance(path, str):
                    result.append(path)
        return result

    def mark_playing(self, track_id: Optional[str]) -> None:
        self._playing_track_id = track_id
        for row, item in enumerate(self._visible_items):
            self._apply_row_playing_style(row, track_id is not None and item.track_id == track_id)

    def _on_header_clicked(self, logical_index: int) -> None:
        if logical_index not in _SORT_KEYS:
            return
        if self._sort_col == logical_index:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = logical_index
            self._sort_asc = True
        order = Qt.SortOrder.AscendingOrder if self._sort_asc else Qt.SortOrder.DescendingOrder
        self.table.horizontalHeader().setSortIndicator(self._sort_col, order)
        self._apply_filter_and_render()

    def _apply_filter_and_render(self) -> None:
        query = self.search_input.text().strip().casefold()
        filtered = [
            item
            for item in self._all_items
            if (self._media_filter == "all" or item.media_type == self._media_filter)
        ]
        if query:
            filtered = [
                item
                for item in filtered
                if query in item.title.casefold()
                or query in item.artist.casefold()
                or query in item.file_name.casefold()
                or query in item.extension.casefold()
            ]

        key_fn = _SORT_KEYS.get(self._sort_col, _SORT_KEYS[_COL_TITLE])
        filtered.sort(key=key_fn, reverse=not self._sort_asc)
        self._visible_items = filtered
        self._render_table()

    def _render_table(self) -> None:
        self._syncing_checks = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._visible_items))
            for row, item in enumerate(self._visible_items):
                chk_item = QTableWidgetItem()
                chk_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
                chk_item.setCheckState(
                    Qt.CheckState.Checked if item.path in self._checked_paths else Qt.CheckState.Unchecked
                )
                chk_item.setData(Qt.ItemDataRole.UserRole, item.path)
                self.table.setItem(row, _COL_CHECK, chk_item)

                title_item = QTableWidgetItem(item.title)
                title_item.setToolTip(f"{item.file_name}\n{item.path}")
                self.table.setItem(row, _COL_TITLE, title_item)

                self.table.setItem(row, _COL_ARTIST, QTableWidgetItem(item.artist or "—"))

                type_item = QTableWidgetItem(item.extension.lstrip(".").upper())
                type_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_TYPE, type_item)

                dur_text = format_duration_ms(item.duration_sec * 1000) if item.duration_sec > 0 else "—"
                dur_item = QTableWidgetItem(dur_text)
                dur_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_DURATION, dur_item)

                size_item = QTableWidgetItem(_format_size(item.file_size_bytes))
                size_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_SIZE, size_item)

                self.table.setCellWidget(row, _COL_ACTIONS, self._build_actions(item))
                self._apply_row_playing_style(
                    row, self._playing_track_id is not None and item.track_id == self._playing_track_id
                )
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing_checks = False
        self._refresh_selection_ui()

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
                path = item.data(Qt.ItemDataRole.UserRole)
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if isinstance(path, str):
                    if checked:
                        self._checked_paths.add(path)
                    else:
                        self._checked_paths.discard(path)
        finally:
            self._syncing_checks = False
        self._refresh_selection_ui()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_checks or item.column() != _COL_CHECK:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(path, str):
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_paths.add(path)
        else:
            self._checked_paths.discard(path)
        self._refresh_selection_ui()

    def _on_cell_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._visible_items):
            self.play_requested.emit(self._visible_items[row].path)

    def _refresh_selection_ui(self) -> None:
        total = len(self._visible_items)
        targets = self.get_target_paths()
        has_targets = len(targets) > 0
        audio_targets = self._filter_audio_paths(targets)
        self.add_to_playlist_button.setEnabled(len(audio_targets) > 0)
        self.bulk_delete_button.setEnabled(has_targets)

        visible_checked = sum(1 for item in self._visible_items if item.path in self._checked_paths)
        self._syncing_checks = True
        try:
            self.select_all_cb.setEnabled(total > 0)
            self.select_all_cb.setChecked(total > 0 and visible_checked == total)
        finally:
            self._syncing_checks = False

        base = tr("local.count", count=total)
        if has_targets:
            self.count_label.setText(tr("common.count_with_selection", base=base, selected=len(targets)))
        else:
            self.count_label.setText(base)

    def _filter_audio_paths(self, paths: list[str]) -> list[str]:
        by_path = {item.path: item for item in self._visible_items}
        return [p for p in paths if (item := by_path.get(p)) is not None and item.media_type == "audio"]

    def _emit_add_to_playlist(self) -> None:
        audio_targets = self._filter_audio_paths(self.get_target_paths())
        if audio_targets:
            self.add_to_playlist_requested.emit(audio_targets)

    def _emit_bulk_delete(self) -> None:
        targets = self.get_target_paths()
        if targets:
            self.bulk_delete_requested.emit(targets)

    def _build_actions(self, item: LocalMediaItem) -> QWidget:
        fg = theme_icon_color(self._theme)
        danger_fg = "#f87171" if self._theme == "dark" else "#b91c1c"
        container = QWidget(self)
        container.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(container)
        row_layout.setContentsMargins(4, 2, 4, 2)
        row_layout.setSpacing(6)
        row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if item.media_type == "audio":
            play_icon, play_tip = "play", tr("local.action_play_audio")
        elif item.media_type == "video":
            play_icon, play_tip = "video", tr("local.action_open_video")
        else:
            play_icon, play_tip = "image", tr("local.action_open_image")

        play_btn = _make_icon_button(play_icon, play_tip, fg, parent=container)
        play_btn.clicked.connect(lambda _, p=item.path: self.play_requested.emit(p))

        row_layout.addWidget(play_btn)

        if item.media_type == "audio":
            pl_btn = _make_icon_button("playlist", tr("local.action_playlist"), fg, parent=container)
            pl_btn.clicked.connect(lambda _, p=item.path: self.add_to_playlist_requested.emit([p]))
            row_layout.addWidget(pl_btn)

        if item.media_type in ("audio", "video"):
            edit_btn = _make_icon_button("edit", tr("meta.action_edit"), fg, parent=container)
            edit_btn.clicked.connect(lambda _, p=item.path: self.edit_metadata_requested.emit(p))
            row_layout.addWidget(edit_btn)

        open_btn = _make_icon_button("folder", tr("common.open_file_folder"), fg, parent=container)
        open_btn.clicked.connect(lambda _, p=item.path: self.open_file_folder_requested.emit(p))

        del_btn = _make_icon_button("trash", tr("local.action_delete"), danger_fg, "dangerIconButton", container)
        del_btn.clicked.connect(lambda _, p=item.path: self.delete_requested.emit(p))

        row_layout.addWidget(open_btn)
        row_layout.addWidget(del_btn)
        return container
