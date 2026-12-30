from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from src.i18n import tr
from src.utils.paths import get_resource_path


class TrayController(QObject):
    """System tray icon + playback & sleep-timer context menu."""

    toggle_window_requested = pyqtSignal()
    mini_player_requested = pyqtSignal()
    play_pause_requested = pyqtSignal()
    next_requested = pyqtSignal()
    prev_requested = pyqtSignal()
    sleep_minutes_requested = pyqtSignal(int)  # 0 = off, >0 = minutes
    sleep_custom_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._available = QSystemTrayIcon.isSystemTrayAvailable()
        self._current_title = ""
        self._is_playing = False
        self._window_visible = True
        self._tray: Optional[QSystemTrayIcon] = None
        self._menu: Optional[QMenu] = None
        if not self._available:
            return

        icon_path = get_resource_path("app_icon.ico")
        icon = QIcon(str(icon_path)) if icon_path.is_file() else QIcon()

        self._tray = QSystemTrayIcon(icon, parent)
        self._tray.setToolTip(tr("tray.tooltip"))

        self._menu = QMenu(parent if isinstance(parent, QWidget) else None)
        self._title_action = QAction(tr("tray.no_track"), self._menu)
        self._title_action.setEnabled(False)
        self._menu.addAction(self._title_action)
        self._menu.addSeparator()

        self._play_pause_action = QAction(tr("tray.play_pause"), self._menu)
        self._play_pause_action.triggered.connect(self.play_pause_requested.emit)
        self._prev_action = QAction(tr("tray.prev"), self._menu)
        self._prev_action.triggered.connect(self.prev_requested.emit)
        self._next_action = QAction(tr("tray.next"), self._menu)
        self._next_action.triggered.connect(self.next_requested.emit)

        self._menu.addAction(self._play_pause_action)
        self._menu.addAction(self._prev_action)
        self._menu.addAction(self._next_action)
        self._menu.addSeparator()

        self._show_action = QAction(tr("tray.show_window"), self._menu)
        self._show_action.triggered.connect(self.toggle_window_requested.emit)
        self._mini_action = QAction(tr("tray.mini_player"), self._menu)
        self._mini_action.triggered.connect(self.mini_player_requested.emit)
        self._menu.addAction(self._show_action)
        self._menu.addAction(self._mini_action)

        self._sleep_menu = self._menu.addMenu(tr("tray.sleep_menu"))
        self._sleep_actions: list[tuple[QAction, str, Optional[int]]] = []
        for label_key, mins in (
            ("np.sleep_off", 0),
            ("np.sleep_15", 15),
            ("np.sleep_30", 30),
            ("np.sleep_60", 60),
            ("np.sleep_custom", None),
        ):
            act = QAction(tr(label_key), self._sleep_menu)
            if mins is None:
                act.triggered.connect(self.sleep_custom_requested.emit)
            else:
                act.triggered.connect(lambda _c=False, m=mins: self.sleep_minutes_requested.emit(m))
            self._sleep_menu.addAction(act)
            self._sleep_actions.append((act, label_key, mins))

        self._menu.addSeparator()
        self._quit_action = QAction(tr("tray.quit"), self._menu)
        self._quit_action.triggered.connect(self.quit_requested.emit)
        self._menu.addAction(self._quit_action)

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        self._tray.show()

    @property
    def is_available(self) -> bool:
        return self._available and self._tray is not None

    def show_message(self, title: str, message: str, duration_ms: int = 4000) -> None:
        if self._tray is not None and self._tray.isVisible():
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, duration_ms)

    def update_track(self, title: str, artist: str = "") -> None:
        self._current_title = title.strip()
        if self._tray is None:
            return
        display = f"{title} — {artist}" if (title and artist) else (title or tr("tray.no_track"))
        short = display if len(display) <= 60 else display[:57] + "..."
        self._title_action.setText(short)
        tooltip = f"{tr('tray.tooltip')} — {short}" if title else tr("tray.tooltip")
        self._tray.setToolTip(tooltip[:127])

    def update_playing_state(self, is_playing: bool) -> None:
        self._is_playing = bool(is_playing)
        if self._tray is not None:
            self._play_pause_action.setText(tr("tray.play_pause"))

    def update_window_visible(self, visible: bool) -> None:
        self._window_visible = bool(visible)
        if self._tray is not None:
            self._show_action.setText(tr("tray.hide_window") if self._window_visible else tr("tray.show_window"))

    def retranslate_ui(self) -> None:
        if self._tray is None:
            return
        self._tray.setToolTip(tr("tray.tooltip"))
        if not self._current_title:
            self._title_action.setText(tr("tray.no_track"))
        self._play_pause_action.setText(tr("tray.play_pause"))
        self._prev_action.setText(tr("tray.prev"))
        self._next_action.setText(tr("tray.next"))
        self._show_action.setText(tr("tray.hide_window") if self._window_visible else tr("tray.show_window"))
        self._mini_action.setText(tr("tray.mini_player"))
        self._sleep_menu.setTitle(tr("tray.sleep_menu"))
        for act, key, _mins in self._sleep_actions:
            act.setText(tr(key))
        self._quit_action.setText(tr("tray.quit"))

    def hide(self) -> None:
        if self._tray is not None:
            self._tray.hide()

    def cleanup(self) -> None:
        """Hide tray icon and release context menu cleanly so no ghost icon lingers."""
        if self._menu is not None:
            if self._menu.isVisible():
                self._menu.close()
        if self._tray is not None:
            self._tray.hide()
            self._tray.setContextMenu(None)
            self._tray.deleteLater()
            self._tray = None
        if self._menu is not None:
            self._menu.deleteLater()
            self._menu = None

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window_requested.emit()
