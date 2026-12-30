from __future__ import annotations

import re
from pathlib import Path

from PyQt6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PyQt6.QtGui import QIcon, QKeyEvent, QWheelEvent
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication, QComboBox, QListWidget, QSystemTrayIcon

import main as app_main
from src import APP_VERSION
from src.core.config_manager import ConfigManager
from src.core.models import AppConfig, TrackInfo
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import set_language, tr
from src.i18n.en import STRINGS_EN
from src.i18n.vi import STRINGS_VI
from src.ui.icons import _DRAWERS, _build_svg, get_icon
from src.ui.main_window import MainWindow, apply_theme
from src.ui.widgets.mini_player import MiniPlayerWindow, clamp_window_position
from src.ui.widgets.tray_controller import TrayController
from src.ui.widgets.video_stage import VideoStage
from src.utils.paths import get_resource_path

_ROOT = Path(__file__).resolve().parent.parent


def _has_opaque_pixels(pixmap) -> bool:
    img = pixmap.toImage()
    for y in range(img.height()):
        for x in range(img.width()):
            if img.pixelColor(x, y).alpha() > 0:
                return True
    return False


def test_all_svg_icons_valid_visible_and_hidpi(qtbot) -> None:
    for name in _DRAWERS:
        svg = _build_svg(name, "#e6e9ef")
        renderer = QSvgRenderer(svg)
        assert renderer.isValid(), f"Invalid SVG XML for icon '{name}'"

        icon = get_icon(name, "#e6e9ef", 22)
        pm_1x = icon.pixmap(QSize(22, 22), 1.0)
        assert pm_1x.width() == 22 and pm_1x.height() == 22
        assert _has_opaque_pixels(pm_1x), f"Icon '{name}' rendered fully transparent at 1x"

        pm_2x = icon.pixmap(QSize(22, 22), 2.0)
        assert pm_2x.devicePixelRatio() == 2.0
        assert pm_2x.width() == 44 and pm_2x.height() == 44
        assert _has_opaque_pixels(pm_2x), f"Icon '{name}' rendered fully transparent at 2x"

    # Disabled icon should still render non-empty, and unknown icon returns null QIcon.
    disabled_pm = get_icon("play", "#e6e9ef", 22).pixmap(QSize(22, 22), QIcon.Mode.Disabled, QIcon.State.Off)
    assert _has_opaque_pixels(disabled_pm)
    assert get_icon("__nonexistent_icon__").isNull() is True


def test_all_static_icon_references_exist_in_drawers() -> None:
    missing: list[tuple[str, str]] = []
    patterns = (
        re.compile(r'get_icon\(\s*["\']([a-zA-Z0-9_]+)["\']'),
        re.compile(r'_make_icon_button\(\s*["\']([a-zA-Z0-9_]+)["\']'),
        re.compile(r'_make_landing_chip\([^,]+,\s*["\']([a-zA-Z0-9_]+)["\']'),
    )
    for py_file in sorted((_ROOT / "src").rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for pat in patterns:
            for match in pat.finditer(text):
                name = match.group(1)
                if name not in _DRAWERS:
                    missing.append((str(py_file.relative_to(_ROOT)), name))
    assert missing == [], f"Missing icon keys referenced in src/: {missing}"


def test_qss_svg_assets_valid_and_themes_resolve_placeholders(qtbot) -> None:
    svg_assets = (
        "ui_check_white.svg",
        "ui_chevron_down_dark.svg",
        "ui_chevron_down_light.svg",
        "ui_chevron_up_dark.svg",
        "ui_chevron_up_light.svg",
    )
    for asset in svg_assets:
        path = get_resource_path(asset)
        assert path.is_file(), f"Missing SVG asset: {path}"
        renderer = QSvgRenderer(str(path))
        assert renderer.isValid(), f"Invalid SVG asset: {path}"

    app = QApplication.instance()
    assert app is not None
    for theme in ("dark", "light"):
        apply_theme(app, theme)
        qss = app.styleSheet()
        assert "{{" not in qss and "}}" not in qss, f"Unresolved placeholder in {theme}.qss"
        assert "ui_check_white.svg" in qss
        assert f"ui_chevron_down_{theme}.svg" in qss
        assert f"ui_chevron_up_{theme}.svg" in qss


def test_mini_player_edge_cases_and_retranslate(qtbot) -> None:
    mini = MiniPlayerWindow(theme="dark", always_on_top=True, initial_volume=0)
    qtbot.addWidget(mini)

    # Muted initial volume -> unmute falls back to at least 10%
    assert mini.volume_slider.value() == 0
    mini.mute_button.click()
    assert mini.volume_slider.value() >= 10

    # Clamp update_volume beyond [0, 100]
    mini.update_volume(150)
    assert mini.volume_slider.value() == 100
    assert mini.volume_value_label.text() == "100%"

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
    assert mini.volume_slider.value() == 100

    mini.update_volume(-25)
    assert mini.volume_slider.value() == 0
    assert mini.volume_value_label.text() == "0%"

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
    assert mini.volume_slider.value() == 0

    # Sleep badge show/hide
    mini.update_sleep_remaining(90)
    assert mini.sleep_badge.isHidden() is False
    mini.update_sleep_remaining(0)
    assert mini.sleep_badge.isHidden() is True

    # Reset track clears back to placeholder
    mini.update_track(TrackInfo("t1", "https://youtu.be/t1", "Song", "Singer"))
    assert mini.title_label.text() == "Song"
    mini.update_track(None)
    assert mini.title_label.text() == tr("mini.no_track")

    # Retranslate EN/VI
    try:
        set_language("vi")
        mini.retranslate_ui()
        assert mini.title_label.text() == tr("mini.no_track")
        assert mini.pin_button.toolTip() == tr("mini.pin_tip")
    finally:
        set_language("en")

    # clamp_window_position keeps window inside screen geometry
    pos = clamp_window_position(-50000, -50000, mini.width(), mini.height())
    assert pos.x() >= 0 and pos.y() >= 0


def test_video_stage_modifier_guards_and_missing_file(qtbot, monkeypatch) -> None:
    stage = VideoStage(theme="dark")
    qtbot.addWidget(stage)

    stage.set_current_file(None)
    assert stage.external_button.isEnabled() is False

    stage.set_status_text("Loading...")
    assert stage.status_label.text() == "Loading..."

    stage.show_codec_error("H.265 unsupported")
    assert stage.error_banner.isHidden() is False
    assert "H.265 unsupported" in stage.error_banner.text()

    fs_state = {"value": False}
    monkeypatch.setattr(stage.video_widget, "isFullScreen", lambda: fs_state["value"])
    monkeypatch.setattr(stage.video_widget, "setFullScreen", lambda flag: fs_state.__setitem__("value", bool(flag)))

    events: list[str] = []
    stage.toggle_play_requested.connect(lambda: events.append("play"))
    stage.seek_relative_requested.connect(lambda _d: events.append("seek"))
    stage.seek_fraction_requested.connect(lambda _f: events.append("frac"))
    stage.toggle_mute_requested.connect(lambda: events.append("mute"))

    # Escape when NOT fullscreen must not be handled
    assert stage._handle_video_key_event(QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Escape), Qt.KeyboardModifier.NoModifier)) is False

    # Ctrl+F/K/J/L/M/Space/0 must NOT trigger video actions
    for key in (Qt.Key.Key_F, Qt.Key.Key_K, Qt.Key.Key_J, Qt.Key.Key_L, Qt.Key.Key_M, Qt.Key.Key_Space, Qt.Key.Key_0):
        ev = QKeyEvent(QEvent.Type.KeyPress, int(key), Qt.KeyboardModifier.ControlModifier)
        assert stage._handle_video_key_event(ev) is False
    assert fs_state["value"] is False
    assert events == []

    # Retranslate switches button text
    try:
        set_language("vi")
        stage.retranslate_ui()
        assert stage.fullscreen_button.text() == tr("video.fullscreen_btn")
        assert stage.external_button.text() == tr("video.open_external")
    finally:
        set_language("en")


def test_check_writable_dir_and_restore_from_activation_hidden_main(qtbot, tmp_path: Path) -> None:
    app_main._check_writable_dir(tmp_path)
    assert list(tmp_path.glob(".write_probe*")) == []

    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"))
    cfg_mgr.save(cfg)
    win = MainWindow(tmp_path, cfg_mgr, cfg, repo, show_welcome=False)
    qtbot.addWidget(win)
    try:
        win.hide()
        assert win.isVisible() is False
        win.restore_from_activation()
        assert win.isVisible() is True
    finally:
        win.quit_app()


def test_version_and_mediadock_ipc_prefix(tmp_path: Path) -> None:
    assert APP_VERSION == "1.0.5"
    ipc_name = app_main.single_instance_server_name(tmp_path)
    assert ipc_name.startswith("mediadock-")


def test_all_static_tr_keys_exist_in_catalogs() -> None:
    pat = re.compile(r'\btr\(\s*["\']([a-zA-Z0-9_.\-]+)["\']')
    missing: list[tuple[str, str]] = []
    for py_file in sorted((_ROOT / "src").rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for match in pat.finditer(text):
            key = match.group(1)
            if key not in STRINGS_EN or key not in STRINGS_VI:
                missing.append((str(py_file.relative_to(_ROOT)), key))
    assert missing == [], f"Missing i18n keys: {missing}"


def test_tray_retranslate_updates_show_hide_action(qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    tray = TrayController()
    try:
        set_language("en")
        tray.update_window_visible(True)
        assert tray._show_action.text() == "Hide to Tray"
        set_language("vi")
        tray.retranslate_ui()
        assert tray._show_action.text() == tr("tray.hide_window")
        tray.update_window_visible(False)
        assert tray._show_action.text() == tr("tray.show_window")
        set_language("en")
        tray.retranslate_ui()
        assert tray._show_action.text() == "Show Window"
    finally:
        set_language("en")
        tray.cleanup()


def test_mainwindow_up_down_does_not_steal_nav_widget_keys_and_adjusts_video_volume(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    from src.core.player import AudioPlayer

    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), volume=50)
    cfg_mgr.save(cfg)
    win = MainWindow(tmp_path, cfg_mgr, cfg, repo, show_welcome=False)
    qtbot.addWidget(win)
    try:
        # Ensure no WindowShortcut grabs Key_Up / Key_Down globally.
        from PyQt6.QtGui import QShortcut

        bound_keys = {sc.key().toString() for sc in win.findChildren(QShortcut)}
        assert "Up" not in bound_keys
        assert "Down" not in bound_keys

        # Arrow navigation works naturally in QListWidget & QComboBox.
        lst = QListWidget(win)
        lst.addItems(["a", "b"])
        lst.setCurrentRow(0)
        cb = QComboBox(win)
        cb.addItems(["x", "y"])
        cb.setCurrentIndex(0)
        QApplication.sendEvent(lst, QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Down), Qt.KeyboardModifier.NoModifier))
        assert lst.currentRow() == 1
        QApplication.sendEvent(cb, QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Down), Qt.KeyboardModifier.NoModifier))
        assert cb.currentIndex() == 1

        # When video is active and MainWindow receives Up/Down directly, volume adjusts by +/-5.
        vol_calls: list[int] = []
        monkeypatch.setattr(AudioPlayer, "volume", lambda _self: 50)
        monkeypatch.setattr(win, "_on_volume_changed", vol_calls.append)
        win._now_playing_panel.update_track(
            TrackInfo("v1", "https://youtu.be/v1", "Clip", "Artist", media_type="video"),
            None,
        )
        win.setFocus()
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Up), Qt.KeyboardModifier.NoModifier))
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Down), Qt.KeyboardModifier.NoModifier))
        assert vol_calls == [55, 45]
    finally:
        win.quit_app()


def test_preview_detail_pane_uses_i18n_for_unknown_artist_and_views(qtbot, monkeypatch) -> None:
    from src.ui.widgets.media_preview_panel import MediaPreviewPanel

    panel = MediaPreviewPanel(theme="dark")
    qtbot.addWidget(panel)
    monkeypatch.setattr(panel, "_load_thumbnail", lambda *_a, **_kw: None)
    t1 = TrackInfo("v8", "https://youtu.be/v8", "First", "Channel")
    t2 = TrackInfo("v9", "https://youtu.be/v9", "Mystery", "", view_count=1234)
    try:
        set_language("vi")
        panel.set_tracks([t1, t2], mode="audio")
        panel._render_detail_pane(t2, loading=False)
        assert panel._detail_artist_lbl is not None
        assert panel._detail_meta_lbl is not None
        assert panel._detail_artist_lbl.text() == tr("preview.unknown_artist")
        assert tr("preview.views", val=1234) in panel._detail_meta_lbl.text()
        assert "preview.unknown_channel" not in panel._detail_artist_lbl.text()
    finally:
        panel.cleanup()
        set_language("en")
