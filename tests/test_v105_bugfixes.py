from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication

import main as app_main
from src.core.config_manager import ConfigManager
from src.core.models import AppConfig, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import set_language
from src.ui.main_window import MainWindow
from src.ui.widgets.mini_player import MiniPlayerWindow
from src.ui.widgets.settings_dialog import SettingsDialog


def test_settings_dialog_no_horizontal_clipping_vi_and_en(qtbot) -> None:
    try:
        for lang in ("vi", "en"):
            set_language(lang)
            cfg = AppConfig(
                language=lang,
                theme="dark",
                cookies_file=r"C:\Users\Example\YTMusicDesktop\cookies.txt",
            )
            dlg = SettingsDialog(cfg)
            qtbot.addWidget(dlg)
            dlg.resize(dlg.minimumWidth(), dlg.minimumHeight())
            dlg.show()

            for idx in range(dlg.tabs.count()):
                dlg.tabs.setCurrentIndex(idx)
                QApplication.processEvents()
                scroll = dlg.tabs.widget(idx)
                host = scroll.widget()
                assert host.minimumSizeHint().width() <= scroll.viewport().width(), (
                    f"Tab {idx} ({lang}) clipped: host_min={host.minimumSizeHint().width()} "
                    f"> viewport={scroll.viewport().width()}"
                )

            # Also verify Tab 2 when CDP login reveals Save Now + Cancel (6 buttons total).
            dlg.tabs.setCurrentIndex(2)
            dlg.cookie_save_now_btn.show()
            dlg.cookie_cancel_btn.show()
            QApplication.processEvents()
            scroll = dlg.tabs.widget(2)
            host = scroll.widget()
            assert host.minimumSizeHint().width() <= scroll.viewport().width(), (
                f"Tab 2 exporting ({lang}) clipped: host_min={host.minimumSizeHint().width()} "
                f"> viewport={scroll.viewport().width()}"
            )
            dlg.close()
    finally:
        set_language("en")


def test_mini_player_taskbar_flag_fixed_size_and_volume_slider(qtbot) -> None:
    mini = MiniPlayerWindow(theme="dark", always_on_top=True, initial_volume=70)
    qtbot.addWidget(mini)
    assert mini.width() == 376
    assert mini.height() == 134
    assert mini.windowType() == Qt.WindowType.Window
    assert bool(mini.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert mini.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is True
    assert mini.windowTitle() != ""
    assert mini.play_pause_button.objectName() == "miniPlayButton"
    assert mini.play_pause_button.size().width() == mini.play_pause_button.size().height() == 32
    assert mini.volume_slider.orientation() == Qt.Orientation.Horizontal
    assert mini.volume_slider.width() < mini.width() // 2
    assert mini.volume_slider.value() == 70
    assert mini.volume_value_label.text() == "70%"

    emitted: list[int] = []
    mini.volume_changed.connect(emitted.append)
    mini.volume_slider.setValue(45)
    assert emitted[-1] == 45
    assert mini.volume_value_label.text() == "45%"

    # Mute toggles to 0, second click restores previous non-zero volume (45).
    mini.mute_button.click()
    assert mini.volume_slider.value() == 0
    assert emitted[-1] == 0
    mini.mute_button.click()
    assert mini.volume_slider.value() == 45
    assert emitted[-1] == 45

    # Wheel up/down adjusts by +/-5 clamped within [0, 100].
    wheel_up = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    mini.wheelEvent(wheel_up)
    assert mini.volume_slider.value() == 50

    wheel_down = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    mini.wheelEvent(wheel_down)
    assert mini.volume_slider.value() == 45


def test_single_instance_server_notifies_and_activates(qtbot, tmp_path: Path) -> None:
    dir_a = tmp_path / "portable_a"
    dir_b = tmp_path / "portable_b"
    dir_a.mkdir()
    dir_b.mkdir()
    name_a = app_main.single_instance_server_name(dir_a)
    name_b = app_main.single_instance_server_name(dir_b)
    assert name_a == app_main.single_instance_server_name(dir_a / "." )
    assert name_a != name_b

    activated: list[bool] = []
    server = app_main.create_single_instance_server(name_a, on_activate=lambda: activated.append(True))
    assert server is not None
    try:
        assert app_main.try_notify_existing_instance(name_a, timeout_ms=500) is True
        qtbot.waitUntil(lambda: len(activated) == 1, timeout=1500)
        assert app_main.try_notify_existing_instance(name_b, timeout_ms=150) is False
    finally:
        server.close()


def test_shutdown_order_cleanup_and_activation_restore(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), minimize_to_tray_on_close=True, volume=60)
    cfg_mgr.save(cfg)

    win = MainWindow(tmp_path, cfg_mgr, cfg, repo, show_welcome=False)
    qtbot.addWidget(win)

    # Mini player mute button wired through volume_changed must not double-toggle.
    win._mini_player.mute_button.click()
    assert win._config.volume == 0
    assert win._player_bar.volume_slider.value() == 0
    win._mini_player.mute_button.click()
    assert win._config.volume == 60
    assert win._player_bar.volume_slider.value() == 60

    # restore_from_activation keeps Mini Player active if it is currently visible.
    win._open_mini_player()
    assert win._mini_player.isVisible() is True
    assert win.isVisible() is False
    win.restore_from_activation()
    assert win._mini_player.isVisible() is True
    assert win.isVisible() is False

    # Closing mini player + restoring brings MainWindow back.
    win._expand_from_mini_player()
    assert win.isVisible() is True

    # Ensure stop_and_unload(flush_events=False) runs BEFORE set_video_output(None).
    call_order: list[str] = []
    orig_stop = win._player.stop_and_unload
    orig_detach = win._player.set_video_output

    def spy_stop(emit_clear: bool = True, flush_events: bool = True) -> None:
        call_order.append(f"stop_and_unload(flush={flush_events})")
        orig_stop(emit_clear=emit_clear, flush_events=flush_events)

    def spy_detach(widget) -> None:
        call_order.append(f"set_video_output({widget})")
        orig_detach(widget)

    win._player.stop_and_unload = spy_stop  # type: ignore[method-assign]
    win._player.set_video_output = spy_detach  # type: ignore[method-assign]

    win.quit_app()
    assert win._shutdown_done is True
    assert win._repos_closed is True
    assert call_order == ["stop_and_unload(flush=False)", "set_video_output(None)"]
    assert win._tray._tray is None
    assert win._tray._menu is None
    # Calling _save_playback_session after DB close must be a safe no-op.
    win._player._current_track = TrackInfo("t1", "https://youtu.be/t1", "T", "A")
    win._player._current_path = tmp_path / "t1.mp3"
    win._save_playback_session()
