from __future__ import annotations

import string
from pathlib import Path

from src.core.config_manager import ConfigManager
from src.core.models import AppConfig
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import get_language, set_language, tr
from src.i18n.en import STRINGS_EN
from src.i18n.vi import STRINGS_VI
from src.ui.main_window import MainWindow


def _placeholders(template: str) -> set[str]:
    formatter = string.Formatter()
    return {field for _lit, field, _spec, _conv in formatter.parse(template) if field is not None}


def test_i18n_catalogs_have_full_key_and_placeholder_parity() -> None:
    assert set(STRINGS_VI.keys()) == set(STRINGS_EN.keys())
    for key in STRINGS_VI:
        assert STRINGS_VI[key], f"Empty VI value for {key}"
        assert STRINGS_EN[key], f"Empty EN value for {key}"
        assert _placeholders(STRINGS_VI[key]) == _placeholders(STRINGS_EN[key]), (
            f"Placeholder mismatch for key '{key}'"
        )


def test_i18n_fallback_and_switching() -> None:
    try:
        assert set_language("vi") == "vi"
        assert get_language() == "vi"
        assert tr("settings.tab_general") == "Chung"

        assert set_language("jp") == "en"
        assert get_language() == "en"
        assert tr("settings.tab_general") == "General"
        assert tr("nonexistent.key") == "nonexistent.key"
    finally:
        set_language("en")


def test_mainwindow_live_retranslate_vi_and_en(qtbot, tmp_path: Path) -> None:
    try:
        db_path = tmp_path / "app.db"
        run_migrations(db_path)
        repo = DownloadRepository(db_path)
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg = AppConfig(download_dir=str(tmp_path / "downloads"), language="vi")
        cfg_mgr.save(cfg)

        win = MainWindow(
            app_data_dir=tmp_path,
            config_manager=cfg_mgr,
            config=cfg,
            repo=repo,
            show_welcome=False,
        )
        qtbot.addWidget(win)

        assert win._tabs.tabText(0) == "Thông tin"
        assert win._tabs.tabText(1) == "Đang phát"
        assert win._chip_queue.text() == "Hàng đợi tải"

        set_language("en")
        win.retranslate_ui()
        assert win._tabs.tabText(0) == "Overview"
        assert win._tabs.tabText(1) == "Now Playing"
        assert win._tabs.tabText(2) == "Download Queue"
        assert win._tabs.tabText(4) == "Local Media"
        assert win._chip_queue.text() == "Download Queue"
        assert "Paste a YouTube" in win._url_bar.url_input.placeholderText()
        assert win._playlist_panel.play_all_button.text() == "Play all"
        assert win._playlist_panel.shuffle_play_button.text() == "Shuffle play"
        assert win._playlist_panel.shuffle_order_button.text() == "Shuffle order"
        assert win._now_playing_panel.open_folder_button.text() == "Open folder"

        set_language("vi")
        win.retranslate_ui()
        assert win._tabs.tabText(0) == "Thông tin"
        assert win._tabs.tabText(1) == "Đang phát"
    finally:
        set_language("vi")
