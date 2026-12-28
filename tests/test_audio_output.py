from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.config_manager import ConfigManager
from src.core.models import AppConfig
from src.core.player import AudioPlayer
from src.database.download_repo import DownloadRepository
from src.database.migrations import run_migrations
from src.i18n import set_language
from src.ui.main_window import MainWindow
from src.ui.widgets.settings_dialog import SettingsDialog


def _fake_device(dev_id: str, description: str, is_null: bool = False) -> MagicMock:
    dev = MagicMock()
    dev.id.return_value = dev_id.encode("utf-8")
    dev.description.return_value = description
    dev.isNull.return_value = is_null
    return dev


def test_app_config_audio_output_device_id_default_and_trim(tmp_path: Path) -> None:
    cfg = AppConfig()
    assert cfg.audio_output_device_id == ""

    loaded = AppConfig.from_dict({"audio_output_device_id": "  dev-headphones  "})
    assert loaded.audio_output_device_id == "dev-headphones"

    empty_loaded = AppConfig.from_dict({"audio_output_device_id": None})
    assert empty_loaded.audio_output_device_id == ""

    cfg_path = tmp_path / "config.json"
    mgr = ConfigManager(cfg_path)
    mgr.save(loaded)
    assert mgr.load().audio_output_device_id == "dev-headphones"


def test_player_follows_default_on_audio_outputs_changed(qtbot) -> None:
    speakers = _fake_device("dev-spk", "Speakers")
    headphones = _fake_device("dev-hp", "Headphones")

    state = {"default": speakers, "list": [speakers]}
    fake_out = MagicMock()
    fake_out.device.return_value = speakers
    fake_out.volume.return_value = 0.65

    with (
        patch("src.core.player.QAudioOutput", return_value=fake_out),
        patch("src.core.player.QMediaPlayer"),
        patch("src.core.player.QMediaDevices.defaultAudioOutput", side_effect=lambda: state["default"]),
        patch("src.core.player.QMediaDevices.audioOutputs", side_effect=lambda: state["list"]),
    ):
        player = AudioPlayer(initial_volume=65)
        fake_out.reset_mock()

        # Simulate plugging in headphones and Windows changing default output
        state["default"] = headphones
        state["list"] = [speakers, headphones]
        player._on_audio_outputs_changed()

        fake_out.setDevice.assert_called_once_with(headphones)
        assert player.volume() == 65


def test_player_switches_explicit_device_and_handles_missing_reconnect(qtbot) -> None:
    speakers = _fake_device("dev-spk", "Speakers")
    headphones = _fake_device("dev-hp", "Headphones")
    state = {"default": speakers, "list": [speakers, headphones]}
    fake_out = MagicMock()
    fake_out.device.return_value = speakers

    with (
        patch("src.core.player.QAudioOutput", return_value=fake_out),
        patch("src.core.player.QMediaPlayer"),
        patch("src.core.player.QMediaDevices.defaultAudioOutput", side_effect=lambda: state["default"]),
        patch("src.core.player.QMediaDevices.audioOutputs", side_effect=lambda: state["list"]),
    ):
        player = AudioPlayer(initial_volume=70, initial_output_device_id="dev-hp")
        fake_out.setDevice.assert_called_with(headphones)

        # Unplug headphones -> fallback to system default and return False
        fake_out.reset_mock()
        fake_out.device.return_value = headphones
        state["list"] = [speakers]
        assert player._apply_output_device() is False
        fake_out.setDevice.assert_called_once_with(speakers)

        # Plug headphones back in -> auto-switches back to saved headphone device
        fake_out.reset_mock()
        fake_out.device.return_value = speakers
        state["list"] = [speakers, headphones]
        player._on_audio_outputs_changed()
        fake_out.setDevice.assert_called_once_with(headphones)


def test_settings_dialog_lists_devices_and_preserves_missing_id(qtbot) -> None:
    devices = [
        ("dev-spk", "Speakers (Realtek)", True),
        ("dev-hp", "Headphones (USB)", False),
    ]
    try:
        set_language("vi")
        with patch("src.ui.widgets.settings_dialog.list_audio_output_devices", return_value=devices):
            dialog = SettingsDialog(AppConfig(audio_output_device_id="dev-hp"))
            qtbot.addWidget(dialog)
            assert dialog.audio_output_combo.count() == 3
            assert dialog.audio_output_combo.itemData(0) == ""
            assert "Speakers (Realtek)" in dialog.audio_output_combo.itemText(0)
            assert dialog.audio_output_combo.currentData() == "dev-hp"
            assert dialog.to_config().audio_output_device_id == "dev-hp"

            # Selecting System default returns empty string
            dialog.audio_output_combo.setCurrentIndex(0)
            assert dialog.to_config().audio_output_device_id == ""

            # Saved device currently unplugged stays preserved in combo
            missing_dialog = SettingsDialog(AppConfig(audio_output_device_id="dev-bt-unplugged"))
            qtbot.addWidget(missing_dialog)
            assert missing_dialog.audio_output_combo.currentData() == "dev-bt-unplugged"
            assert missing_dialog.to_config().audio_output_device_id == "dev-bt-unplugged"
    finally:
        set_language("vi")


def test_mainwindow_passes_and_updates_audio_output_device(qtbot, tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    run_migrations(db_path)
    repo = DownloadRepository(db_path)
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = AppConfig(download_dir=str(tmp_path / "downloads"), audio_output_device_id="dev-init")
    cfg_mgr.save(cfg)

    with patch("src.core.player.QMediaDevices.audioOutputs", return_value=[]):
        win = MainWindow(
            app_data_dir=tmp_path,
            config_manager=cfg_mgr,
            config=cfg,
            repo=repo,
            show_welcome=False,
        )
        qtbot.addWidget(win)
        assert win._player.audio_output_device_id == "dev-init"

        with (
            patch.object(SettingsDialog, "exec", return_value=1),
            patch.object(
                SettingsDialog,
                "to_config",
                return_value=AppConfig(
                    download_dir=str(tmp_path / "downloads"),
                    audio_output_device_id="dev-new",
                ),
            ),
            patch.object(win._player, "set_output_device", return_value=True) as mock_set,
        ):
            win._open_settings()
            mock_set.assert_called_once_with("dev-new")
            assert cfg_mgr.load().audio_output_device_id == "dev-new"
