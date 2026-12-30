from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QDropEvent, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.models import PlaylistItemRecord, PlaylistRecord
from src.core.shuffle import shuffled_order
from src.i18n import tr
from src.ui.icons import get_icon, theme_icon_color
from src.ui.widgets.player_bar import format_duration_ms

_COL_POS = 0
_COL_TITLE = 1
_COL_ARTIST = 2
_COL_FOLDER = 3
_COL_DURATION = 4
_COL_ACTIONS = 5


def _make_icon_button(
    icon_name: str,
    tooltip: str,
    color: str,
    obj_name: str = "iconButton",
    parent: Optional[QWidget] = None,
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


class _ReorderableTableWidget(QTableWidget):
    """QTableWidget supporting deterministic drag-and-drop row reordering."""

    rows_reordered = pyqtSignal(list)  # list[int] ordered item_ids

    def __init__(self, rows: int, cols: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(rows, cols, parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDragDropOverwriteMode(False)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is not self or not self.dragEnabled():
            event.ignore()
            return

        selected_rows = sorted({idx.row() for idx in self.selectionModel().selectedRows()})
        if not selected_rows:
            event.ignore()
            return

        all_ids: list[int] = []
        for r in range(self.rowCount()):
            cell = self.item(r, _COL_POS)
            item_id = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
            if isinstance(item_id, int):
                all_ids.append(item_id)

        if len(all_ids) != self.rowCount():
            event.ignore()
            return

        pos = event.position().toPoint()
        drop_row = self.rowAt(pos.y())
        if drop_row < 0:
            drop_row = self.rowCount()
        else:
            indicator = self.dropIndicatorPosition()
            if indicator == QAbstractItemView.DropIndicatorPosition.BelowItem:
                drop_row += 1

        moving_ids = [all_ids[r] for r in selected_rows]
        moving_set = set(moving_ids)
        remaining = [item_id for item_id in all_ids if item_id not in moving_set]
        shift_before = sum(1 for r in selected_rows if r < drop_row)
        insert_idx = max(0, min(len(remaining), drop_row - shift_before))
        new_order = remaining[:insert_idx] + moving_ids + remaining[insert_idx:]

        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()

        if new_order != all_ids:
            self.rows_reordered.emit(new_order)


class PlaylistPanel(QWidget):
    """Two-pane tab for managing local playlists spanning files from multiple folders."""

    create_playlist_requested = pyqtSignal()
    rename_playlist_requested = pyqtSignal(int)
    delete_playlist_requested = pyqtSignal(int)
    playlist_selected = pyqtSignal(int)
    add_files_requested = pyqtSignal(int)
    add_folder_requested = pyqtSignal(int)
    play_all_requested = pyqtSignal(int)
    shuffle_play_requested = pyqtSignal(int)
    play_item_requested = pyqtSignal(int, int)  # playlist_id, item_id
    open_file_folder_requested = pyqtSignal(str)
    remove_items_requested = pyqtSignal(int, list)  # playlist_id, list[int] item_ids
    reorder_items_requested = pyqtSignal(int, list)  # playlist_id, list[int] ordered_item_ids
    edit_metadata_requested = pyqtSignal(str)  # file_path
    import_m3u_requested = pyqtSignal()
    export_m3u_requested = pyqtSignal(int)  # playlist_id

    def __init__(self, theme: str = "dark", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._playlists: list[PlaylistRecord] = []
        self._current_playlist: Optional[PlaylistRecord] = None
        self._all_items: list[PlaylistItemRecord] = []
        self._visible_items: list[PlaylistItemRecord] = []
        self._missing_ids: set[int] = set()
        self._playing_track_id: Optional[str] = None
        self._syncing_list = False

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)

        # Left sidebar: playlist directory
        sidebar = QFrame(splitter)
        sidebar.setObjectName("playlistSidebarCard")
        sidebar.setMinimumWidth(215)
        sidebar.setMaximumWidth(340)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(10, 10, 10, 10)
        side_layout.setSpacing(8)

        side_header = QHBoxLayout()
        side_header.setSpacing(6)
        self.sidebar_title = QLabel(tr("playlist.sidebar_title"), sidebar)
        self.sidebar_title.setObjectName("queueSummaryTitle")
        self.create_button = QPushButton(tr("playlist.create"), sidebar)
        self.create_button.setObjectName("primaryButton")
        self.create_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.create_button.setToolTip(tr("playlist.create_tip"))
        self.create_button.clicked.connect(self.create_playlist_requested.emit)
        side_header.addWidget(self.sidebar_title, stretch=1)
        side_header.addWidget(self.create_button)

        self.playlist_list = QListWidget(sidebar)
        self.playlist_list.setObjectName("playlistListWidget")
        self.playlist_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.playlist_list.customContextMenuRequested.connect(self._show_playlist_context_menu)
        self.playlist_list.currentRowChanged.connect(self._on_playlist_row_changed)
        self.playlist_list.itemDoubleClicked.connect(self._on_playlist_double_clicked)

        side_actions = QHBoxLayout()
        side_actions.setSpacing(6)
        self.rename_button = QPushButton(tr("common.rename"), sidebar)
        self.rename_button.setObjectName("queueToolbarBtn")
        self.rename_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rename_button.setEnabled(False)
        self.rename_button.clicked.connect(self._emit_rename_current)

        self.delete_button = QPushButton(tr("common.delete"), sidebar)
        self.delete_button.setObjectName("queueDangerBtn")
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.setEnabled(False)
        self.delete_button.setToolTip(tr("playlist.delete_tip"))
        self.delete_button.clicked.connect(self._emit_delete_current)

        side_actions.addWidget(self.rename_button, stretch=1)
        side_actions.addWidget(self.delete_button, stretch=1)

        m3u_actions = QHBoxLayout()
        m3u_actions.setSpacing(6)
        self.import_m3u_button = QPushButton(tr("playlist.import_m3u"), sidebar)
        self.import_m3u_button.setObjectName("queueToolbarBtn")
        self.import_m3u_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_m3u_button.clicked.connect(self.import_m3u_requested.emit)
        self.export_m3u_button = QPushButton(tr("playlist.export_m3u"), sidebar)
        self.export_m3u_button.setObjectName("queueToolbarBtn")
        self.export_m3u_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_m3u_button.setEnabled(False)
        self.export_m3u_button.clicked.connect(self._emit_export_m3u)
        m3u_actions.addWidget(self.import_m3u_button, stretch=1)
        m3u_actions.addWidget(self.export_m3u_button, stretch=1)

        side_layout.addLayout(side_header)
        side_layout.addWidget(self.playlist_list, stretch=1)
        side_layout.addLayout(side_actions)
        side_layout.addLayout(m3u_actions)

        # Right content area: stacked empty state vs active playlist view
        self._right_stack = QStackedWidget(splitter)

        # Page 0: no playlist exists / selected
        no_pl_page = QFrame(self._right_stack)
        no_pl_page.setObjectName("playlistEmptyState")
        no_pl_layout = QVBoxLayout(no_pl_page)
        no_pl_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        no_pl_layout.setSpacing(10)
        self._empty_icon_label = QLabel(no_pl_page)
        self._empty_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_title_label = QLabel(tr("playlist.empty_title"), no_pl_page)
        self._empty_title_label.setObjectName("queueEmptyTitle")
        self._empty_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_desc_label = QLabel(tr("playlist.empty_desc"), no_pl_page)
        self._empty_desc_label.setObjectName("mutedLabel")
        self._empty_desc_label.setWordWrap(True)
        self._empty_desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_create_button = QPushButton(tr("playlist.empty_create"), no_pl_page)
        self.empty_create_button.setObjectName("primaryButton")
        self.empty_create_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_create_button.clicked.connect(self.create_playlist_requested.emit)
        no_pl_layout.addWidget(self._empty_icon_label)
        no_pl_layout.addWidget(self._empty_title_label)
        no_pl_layout.addWidget(self._empty_desc_label)
        no_pl_layout.addWidget(self.empty_create_button, 0, Qt.AlignmentFlag.AlignCenter)

        # Page 1: active playlist details + tracks
        active_page = QWidget(self._right_stack)
        active_layout = QVBoxLayout(active_page)
        active_layout.setContentsMargins(10, 0, 0, 0)
        active_layout.setSpacing(8)

        header_card = QFrame(active_page)
        header_card.setObjectName("playlistHeaderCard")
        hc_layout = QHBoxLayout(header_card)
        hc_layout.setContentsMargins(12, 10, 12, 10)
        hc_layout.setSpacing(10)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        self.title_label = QLabel("", header_card)
        self.title_label.setObjectName("trackTitleLabel")
        self.meta_label = QLabel("", header_card)
        self.meta_label.setObjectName("mutedLabel")
        meta_col.addWidget(self.title_label)
        meta_col.addWidget(self.meta_label)

        self.shuffle_play_button = QPushButton(tr("playlist.shuffle_play"), header_card)
        self.shuffle_play_button.setObjectName("queueToolbarBtn")
        self.shuffle_play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shuffle_play_button.setToolTip(tr("playlist.shuffle_play_tip"))
        self.shuffle_play_button.clicked.connect(self._emit_shuffle_play)

        self.play_all_button = QPushButton(tr("playlist.play_all"), header_card)
        self.play_all_button.setObjectName("primaryButton")
        self.play_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_all_button.setToolTip(tr("playlist.play_all_tip"))
        self.play_all_button.clicked.connect(self._emit_play_all)

        hc_layout.addLayout(meta_col, stretch=1)
        hc_layout.addWidget(self.shuffle_play_button)
        hc_layout.addWidget(self.play_all_button)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.add_files_button = QPushButton(tr("playlist.add_files"), active_page)
        self.add_files_button.setObjectName("queueToolbarBtn")
        self.add_files_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_files_button.setToolTip(tr("playlist.add_files_tip"))
        self.add_files_button.clicked.connect(self._emit_add_files)

        self.add_folder_button = QPushButton(tr("playlist.add_folder"), active_page)
        self.add_folder_button.setObjectName("queueToolbarBtn")
        self.add_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_folder_button.setToolTip(tr("playlist.add_folder_tip"))
        self.add_folder_button.clicked.connect(self._emit_add_folder)

        self.shuffle_order_button = QPushButton(tr("playlist.shuffle_order"), active_page)
        self.shuffle_order_button.setObjectName("queueToolbarBtn")
        self.shuffle_order_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shuffle_order_button.setToolTip(tr("playlist.shuffle_order_tip"))
        self.shuffle_order_button.clicked.connect(self._emit_shuffle_order)

        self.move_up_button = QPushButton(active_page)
        self.move_up_button.setObjectName("iconButton")
        self.move_up_button.setFixedSize(32, 32)
        self.move_up_button.setIconSize(QSize(15, 15))
        self.move_up_button.setToolTip(tr("playlist.move_up_tip"))
        self.move_up_button.setAccessibleName(tr("playlist.move_up_acc"))
        self.move_up_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.move_up_button.clicked.connect(lambda: self._move_selected(-1))

        self.move_down_button = QPushButton(active_page)
        self.move_down_button.setObjectName("iconButton")
        self.move_down_button.setFixedSize(32, 32)
        self.move_down_button.setIconSize(QSize(15, 15))
        self.move_down_button.setToolTip(tr("playlist.move_down_tip"))
        self.move_down_button.setAccessibleName(tr("playlist.move_down_acc"))
        self.move_down_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.move_down_button.clicked.connect(lambda: self._move_selected(1))

        self.remove_button = QPushButton(tr("playlist.remove"), active_page)
        self.remove_button.setObjectName("queueDangerBtn")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.setToolTip(tr("playlist.remove_tip"))
        self.remove_button.clicked.connect(self._emit_remove_selected)

        self.search_input = QLineEdit(active_page)
        self.search_input.setPlaceholderText(tr("playlist.search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMaximumWidth(210)
        self.search_input.textChanged.connect(lambda _t: self._apply_filter_and_render())

        toolbar.addWidget(self.add_files_button)
        toolbar.addWidget(self.add_folder_button)
        toolbar.addWidget(self.shuffle_order_button)
        toolbar.addWidget(self.move_up_button)
        toolbar.addWidget(self.move_down_button)
        toolbar.addWidget(self.remove_button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.search_input)

        self._items_stack = QStackedWidget(active_page)

        empty_items_frame = QFrame(self._items_stack)
        empty_items_frame.setObjectName("playlistEmptyState")
        ei_layout = QVBoxLayout(empty_items_frame)
        ei_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ei_layout.setSpacing(6)
        self._empty_items_title = QLabel(tr("playlist.empty_items_title"), empty_items_frame)
        self._empty_items_title.setObjectName("queueEmptyTitle")
        self._empty_items_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_items_hint = QLabel(tr("playlist.empty_items_hint"), empty_items_frame)
        self._empty_items_hint.setObjectName("mutedLabel")
        self._empty_items_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ei_layout.addWidget(self._empty_items_title)
        ei_layout.addWidget(self._empty_items_hint)

        self.table = _ReorderableTableWidget(0, 6, self._items_stack)
        self._update_headers()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(_COL_POS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_POS, 44)
        header.setSectionResizeMode(_COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_ARTIST, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(_COL_ARTIST, 155)
        header.setSectionResizeMode(_COL_FOLDER, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(_COL_FOLDER, 145)
        header.setSectionResizeMode(_COL_DURATION, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_DURATION, 84)
        header.setSectionResizeMode(_COL_ACTIONS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(_COL_ACTIONS, 152)

        self.table.itemSelectionChanged.connect(self._refresh_action_states)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.rows_reordered.connect(self._on_rows_reordered)

        self._items_stack.addWidget(empty_items_frame)
        self._items_stack.addWidget(self.table)

        active_layout.addWidget(header_card)
        active_layout.addLayout(toolbar)
        active_layout.addWidget(self._items_stack, stretch=1)

        self._right_stack.addWidget(no_pl_page)
        self._right_stack.addWidget(active_page)

        splitter.addWidget(sidebar)
        splitter.addWidget(self._right_stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([240, 740])

        root.addWidget(splitter)

        self.apply_icon_theme(theme)
        self._refresh_action_states()

    @property
    def current_playlist_id(self) -> Optional[int]:
        return self._current_playlist.id if self._current_playlist is not None else None

    @property
    def visible_items(self) -> list[PlaylistItemRecord]:
        return list(self._visible_items)

    def _update_headers(self) -> None:
        self.table.setHorizontalHeaderLabels(
            [
                "#",
                tr("playlist.col_title"),
                tr("playlist.col_artist"),
                tr("playlist.col_folder"),
                tr("playlist.col_duration"),
                tr("playlist.col_actions"),
            ]
        )

    def retranslate_ui(self) -> None:
        self.sidebar_title.setText(tr("playlist.sidebar_title"))
        self.create_button.setText(tr("playlist.create"))
        self.create_button.setToolTip(tr("playlist.create_tip"))
        self.rename_button.setText(tr("common.rename"))
        self.delete_button.setText(tr("common.delete"))
        self.delete_button.setToolTip(tr("playlist.delete_tip"))
        self.import_m3u_button.setText(tr("playlist.import_m3u"))
        self.export_m3u_button.setText(tr("playlist.export_m3u"))
        self._empty_title_label.setText(tr("playlist.empty_title"))
        self._empty_desc_label.setText(tr("playlist.empty_desc"))
        self.empty_create_button.setText(tr("playlist.empty_create"))
        self.shuffle_play_button.setText(tr("playlist.shuffle_play"))
        self.shuffle_play_button.setToolTip(tr("playlist.shuffle_play_tip"))
        self.play_all_button.setText(tr("playlist.play_all"))
        self.play_all_button.setToolTip(tr("playlist.play_all_tip"))
        self.add_files_button.setText(tr("playlist.add_files"))
        self.add_files_button.setToolTip(tr("playlist.add_files_tip"))
        self.add_folder_button.setText(tr("playlist.add_folder"))
        self.add_folder_button.setToolTip(tr("playlist.add_folder_tip"))
        self.shuffle_order_button.setText(tr("playlist.shuffle_order"))
        self.shuffle_order_button.setToolTip(tr("playlist.shuffle_order_tip"))
        self.move_up_button.setToolTip(tr("playlist.move_up_tip"))
        self.move_up_button.setAccessibleName(tr("playlist.move_up_acc"))
        self.move_down_button.setToolTip(tr("playlist.move_down_tip"))
        self.move_down_button.setAccessibleName(tr("playlist.move_down_acc"))
        self.remove_button.setText(tr("playlist.remove"))
        self.remove_button.setToolTip(tr("playlist.remove_tip"))
        self.search_input.setPlaceholderText(tr("playlist.search_placeholder"))
        self._empty_items_title.setText(tr("playlist.empty_items_title"))
        self._empty_items_hint.setText(tr("playlist.empty_items_hint"))
        self._update_headers()
        for idx, pl in enumerate(self._playlists):
            item = self.playlist_list.item(idx)
            if item is not None:
                item.setToolTip(tr("playlist.tooltip_count", name=pl.name, count=pl.item_count))
        if self._current_playlist is not None:
            self._update_meta_label()
            self._render_table()

    def apply_icon_theme(self, theme: str) -> None:
        self._theme = theme
        fg = theme_icon_color(theme)
        danger = "#f87171" if theme == "dark" else "#b91c1c"
        self.create_button.setIcon(get_icon("plus", "#ffffff", 15))
        self.empty_create_button.setIcon(get_icon("plus", "#ffffff", 15))
        self.rename_button.setIcon(get_icon("edit", fg, 14))
        self.delete_button.setIcon(get_icon("trash", danger, 14))
        self.shuffle_play_button.setIcon(get_icon("shuffle", fg, 14))
        self.play_all_button.setIcon(get_icon("play", "#ffffff", 15))
        self.add_files_button.setIcon(get_icon("plus", fg, 14))
        self.add_folder_button.setIcon(get_icon("folder", fg, 14))
        self.shuffle_order_button.setIcon(get_icon("shuffle", fg, 14))
        self.move_up_button.setIcon(get_icon("arrow_up", fg, 15))
        self.move_down_button.setIcon(get_icon("arrow_down", fg, 15))
        self.remove_button.setIcon(get_icon("trash", danger, 14))
        self._empty_icon_label.setPixmap(get_icon("playlist", fg, 36).pixmap(36, 36))
        if self._visible_items:
            self._render_table()

    def set_playlists(
        self,
        playlists: list[PlaylistRecord],
        selected_id: Optional[int] = None,
    ) -> None:
        self._playlists = list(playlists)
        self._syncing_list = True
        try:
            self.playlist_list.clear()
            target_row = -1
            for idx, pl in enumerate(self._playlists):
                item = QListWidgetItem(f"{pl.name} ({pl.item_count})")
                item.setData(Qt.ItemDataRole.UserRole, pl.id)
                item.setToolTip(tr("playlist.tooltip_count", name=pl.name, count=pl.item_count))
                self.playlist_list.addItem(item)
                if selected_id is not None and pl.id == selected_id:
                    target_row = idx
            if target_row < 0 and self._playlists:
                target_row = 0
            if target_row >= 0:
                self.playlist_list.setCurrentRow(target_row)
        finally:
            self._syncing_list = False
        self._refresh_sidebar_buttons()

    def _update_meta_label(self) -> None:
        total_dur = sum(max(0, item.duration_sec) for item in self._all_items)
        parts = [tr("playlist.meta_tracks", count=len(self._all_items))]
        if total_dur > 0:
            parts.append(format_duration_ms(total_dur * 1000))
        if self._missing_ids:
            parts.append(tr("playlist.meta_missing", count=len(self._missing_ids)))
        parts.append(tr("playlist.meta_hint"))
        self.meta_label.setText(" · ".join(parts))

    def set_items(
        self,
        playlist: Optional[PlaylistRecord],
        items: list[PlaylistItemRecord],
        missing_ids: Optional[set[int]] = None,
    ) -> None:
        self._current_playlist = playlist
        self._all_items = list(items)
        self._missing_ids = set(missing_ids or set())

        if playlist is None:
            self._right_stack.setCurrentIndex(0)
            self._visible_items = []
            self.table.setRowCount(0)
            self._refresh_sidebar_buttons()
            self._refresh_action_states()
            return

        self._right_stack.setCurrentIndex(1)
        self.title_label.setText(playlist.name)
        self._update_meta_label()

        self._apply_filter_and_render()
        self._refresh_sidebar_buttons()

    def mark_playing(self, track_id: Optional[str]) -> None:
        self._playing_track_id = track_id
        for row, item in enumerate(self._visible_items):
            self._apply_row_style(row, item)

    def _selected_item_ids(self) -> list[int]:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        ids: list[int] = []
        for row in rows:
            cell = self.table.item(row, _COL_POS)
            if cell is not None:
                item_id = cell.data(Qt.ItemDataRole.UserRole)
                if isinstance(item_id, int):
                    ids.append(item_id)
        return ids

    def _apply_filter_and_render(self) -> None:
        query = self.search_input.text().strip().casefold()
        if query:
            self._visible_items = [
                item
                for item in self._all_items
                if query in item.title.casefold()
                or query in item.artist.casefold()
                or query in Path(item.file_path).parent.name.casefold()
                or query in Path(item.file_path).name.casefold()
            ]
        else:
            self._visible_items = list(self._all_items)

        # Disable drag reorder while filtered so users never reorder a partial subset accidentally.
        self.table.setDragEnabled(not bool(query) and len(self._visible_items) > 1)

        if not self._all_items:
            self._items_stack.setCurrentIndex(0)
            self.table.setRowCount(0)
        else:
            self._items_stack.setCurrentIndex(1)
            self._render_table()
        self._refresh_action_states()

    def _render_table(self) -> None:
        selected_ids = set(self._selected_item_ids())
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._visible_items))
            for row, item in enumerate(self._visible_items):
                pos_item = QTableWidgetItem(str(item.position + 1))
                pos_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                pos_item.setData(Qt.ItemDataRole.UserRole, item.id)
                self.table.setItem(row, _COL_POS, pos_item)

                is_missing = item.id in self._missing_ids
                display_title = (
                    f"{item.title}  {tr('playlist.missing_suffix')}" if is_missing else item.title
                )
                title_item = QTableWidgetItem(display_title)
                title_item.setToolTip(
                    tr("playlist.missing_tooltip", path=item.file_path) if is_missing else item.file_path
                )
                self.table.setItem(row, _COL_TITLE, title_item)

                self.table.setItem(row, _COL_ARTIST, QTableWidgetItem(item.artist or "—"))

                parent_dir = Path(item.file_path).parent
                folder_item = QTableWidgetItem(parent_dir.name or str(parent_dir))
                folder_item.setToolTip(str(parent_dir))
                self.table.setItem(row, _COL_FOLDER, folder_item)

                dur_text = format_duration_ms(item.duration_sec * 1000) if item.duration_sec > 0 else "—"
                dur_item = QTableWidgetItem(dur_text)
                dur_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, _COL_DURATION, dur_item)

                self.table.setCellWidget(row, _COL_ACTIONS, self._build_actions(item, is_missing))
                self._apply_row_style(row, item)
                if item.id in selected_ids:
                    self.table.selectRow(row)
        finally:
            self.table.setUpdatesEnabled(True)

    def _apply_row_style(self, row: int, item: PlaylistItemRecord) -> None:
        title_cell = self.table.item(row, _COL_TITLE)
        if title_cell is None:
            return
        is_missing = item.id in self._missing_ids
        is_playing = self._playing_track_id is not None and item.track_id == self._playing_track_id
        font = QFont(title_cell.font())
        font.setBold(is_playing)
        title_cell.setFont(font)
        if is_missing:
            title_cell.setForeground(QColor("#f87171" if self._theme == "dark" else "#b91c1c"))
        elif is_playing:
            title_cell.setForeground(QColor("#60a5fa" if self._theme == "dark" else "#1d4ed8"))
        else:
            title_cell.setForeground(QColor("#e6e9ef" if self._theme == "dark" else "#1f2937"))

    def _build_actions(self, item: PlaylistItemRecord, is_missing: bool) -> QWidget:
        fg = theme_icon_color(self._theme)
        danger_fg = "#f87171" if self._theme == "dark" else "#b91c1c"
        container = QWidget(self)
        container.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(container)
        row_layout.setContentsMargins(4, 2, 4, 2)
        row_layout.setSpacing(6)
        row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        play_btn = _make_icon_button(
            "warning" if is_missing else "play",
            tr("playlist.action_missing") if is_missing else tr("playlist.action_play"),
            danger_fg if is_missing else fg,
            parent=container,
        )
        play_btn.clicked.connect(lambda _c=False, iid=item.id: self._emit_play_item(iid))

        if not is_missing:
            edit_btn = _make_icon_button("edit", tr("meta.action_edit"), fg, parent=container)
            edit_btn.clicked.connect(lambda _c=False, p=item.file_path: self.edit_metadata_requested.emit(p))
            row_layout.addWidget(edit_btn)

        open_btn = _make_icon_button("folder", tr("common.open_file_folder"), fg, parent=container)
        open_btn.clicked.connect(lambda _c=False, p=item.file_path: self.open_file_folder_requested.emit(p))

        rm_btn = _make_icon_button(
            "cancel", tr("playlist.action_remove"), danger_fg, "dangerIconButton", container
        )
        rm_btn.clicked.connect(lambda _c=False, iid=item.id: self._emit_remove_single(iid))

        row_layout.addWidget(play_btn)
        row_layout.addWidget(open_btn)
        row_layout.addWidget(rm_btn)
        return container

    def _refresh_sidebar_buttons(self) -> None:
        has_selection = self._current_playlist_id_from_list() is not None
        self.rename_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)
        self.export_m3u_button.setEnabled(has_selection)

    def _refresh_action_states(self) -> None:
        has_playlist = self._current_playlist is not None
        selected = self._selected_item_ids()
        has_selected = len(selected) > 0
        is_filtered = bool(self.search_input.text().strip())
        playable_count = sum(1 for item in self._all_items if item.id not in self._missing_ids)

        self.play_all_button.setEnabled(has_playlist and playable_count > 0)
        self.shuffle_play_button.setEnabled(has_playlist and playable_count > 0)
        self.add_files_button.setEnabled(has_playlist)
        self.add_folder_button.setEnabled(has_playlist)
        self.shuffle_order_button.setEnabled(has_playlist and (not is_filtered) and len(self._all_items) > 1)
        self.remove_button.setEnabled(has_playlist and has_selected)

        can_reorder = has_playlist and has_selected and (not is_filtered) and len(self._all_items) > 1
        self.move_up_button.setEnabled(can_reorder and self._can_shift(-1, selected))
        self.move_down_button.setEnabled(can_reorder and self._can_shift(1, selected))

    def _can_shift(self, delta: int, selected_ids: list[int]) -> bool:
        if not selected_ids:
            return False
        order = [item.id for item in self._all_items]
        indices = sorted(order.index(iid) for iid in selected_ids if iid in order)
        if not indices:
            return False
        if delta < 0:
            return indices[0] > 0
        return indices[-1] < len(order) - 1

    def _move_selected(self, delta: int) -> None:
        pl_id = self.current_playlist_id
        if pl_id is None or self.search_input.text().strip():
            return
        selected = set(self._selected_item_ids())
        if not selected:
            return
        order = [item.id for item in self._all_items]
        if delta < 0:
            for i in range(1, len(order)):
                if order[i] in selected and order[i - 1] not in selected:
                    order[i - 1], order[i] = order[i], order[i - 1]
        else:
            for i in range(len(order) - 2, -1, -1):
                if order[i] in selected and order[i + 1] not in selected:
                    order[i + 1], order[i] = order[i], order[i + 1]
        if order != [item.id for item in self._all_items]:
            self.reorder_items_requested.emit(pl_id, order)

    def _emit_shuffle_order(self) -> None:
        pl_id = self.current_playlist_id
        if pl_id is None or self.search_input.text().strip() or len(self._all_items) < 2:
            return
        new_order = shuffled_order([item.id for item in self._all_items])
        self.reorder_items_requested.emit(pl_id, new_order)

    def _emit_shuffle_play(self) -> None:
        if self._current_playlist is not None:
            self.shuffle_play_requested.emit(self._current_playlist.id)

    def _on_rows_reordered(self, ordered_ids: list[int]) -> None:
        pl_id = self.current_playlist_id
        if pl_id is not None and not self.search_input.text().strip():
            self.reorder_items_requested.emit(pl_id, ordered_ids)

    def _current_playlist_id_from_list(self) -> Optional[int]:
        item = self.playlist_list.currentItem()
        if item is None:
            return None
        pid = item.data(Qt.ItemDataRole.UserRole)
        return int(pid) if isinstance(pid, int) else None

    def _on_playlist_row_changed(self, _row: int) -> None:
        if self._syncing_list:
            return
        self._refresh_sidebar_buttons()
        pid = self._current_playlist_id_from_list()
        if pid is not None:
            self.playlist_selected.emit(pid)

    def _on_playlist_double_clicked(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(pid, int):
            self.rename_playlist_requested.emit(pid)

    def _show_playlist_context_menu(self, pos) -> None:
        item = self.playlist_list.itemAt(pos)
        if item is None:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(pid, int):
            return
        menu = QMenu(self)
        rename_act = QAction(tr("playlist.ctx_rename"), menu)
        rename_act.triggered.connect(lambda: self.rename_playlist_requested.emit(pid))
        delete_act = QAction(tr("playlist.ctx_delete"), menu)
        delete_act.triggered.connect(lambda: self.delete_playlist_requested.emit(pid))
        menu.addAction(rename_act)
        menu.addAction(delete_act)
        menu.exec(self.playlist_list.mapToGlobal(pos))

    def _on_cell_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._visible_items):
            self._emit_play_item(self._visible_items[row].id)

    def _emit_rename_current(self) -> None:
        pid = self._current_playlist_id_from_list()
        if pid is not None:
            self.rename_playlist_requested.emit(pid)

    def _emit_delete_current(self) -> None:
        pid = self._current_playlist_id_from_list()
        if pid is not None:
            self.delete_playlist_requested.emit(pid)

    def _emit_export_m3u(self) -> None:
        pid = self._current_playlist_id_from_list()
        if pid is not None:
            self.export_m3u_requested.emit(pid)

    def _emit_add_files(self) -> None:
        if self._current_playlist is not None:
            self.add_files_requested.emit(self._current_playlist.id)

    def _emit_add_folder(self) -> None:
        if self._current_playlist is not None:
            self.add_folder_requested.emit(self._current_playlist.id)

    def _emit_play_all(self) -> None:
        if self._current_playlist is not None:
            self.play_all_requested.emit(self._current_playlist.id)

    def _emit_play_item(self, item_id: int) -> None:
        if self._current_playlist is not None:
            self.play_item_requested.emit(self._current_playlist.id, item_id)

    def _emit_remove_single(self, item_id: int) -> None:
        if self._current_playlist is not None:
            self.remove_items_requested.emit(self._current_playlist.id, [item_id])

    def _emit_remove_selected(self) -> None:
        if self._current_playlist is None:
            return
        ids = self._selected_item_ids()
        if ids:
            self.remove_items_requested.emit(self._current_playlist.id, ids)
