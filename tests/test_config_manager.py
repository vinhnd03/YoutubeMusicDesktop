from __future__ import annotations

import json
from pathlib import Path

from src.core.config_manager import ConfigManager
from src.core.models import AppConfig


def test_creates_default_config_when_missing(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    manager = ConfigManager(cfg_path)
    cfg = manager.load()
    assert cfg_path.is_file()
    assert cfg.bitrate_kbps == 320
    assert cfg.video_quality == "best"
    assert cfg.language == "en"
    assert cfg.theme == "dark"


def test_merges_partial_and_clamps_invalid_values(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"download_dir": "D:\\Nhạc", "bitrate_kbps": 999, "volume": 150, "theme": "neon"}),
        encoding="utf-8",
    )
    cfg = ConfigManager(cfg_path).load()
    assert cfg.download_dir == "D:\\Nhạc"
    assert cfg.bitrate_kbps == 320
    assert cfg.volume == 100
    assert cfg.theme == "dark"


def test_preserves_existing_user_language_and_quality_preferences(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"language": "vi", "bitrate_kbps": 192, "video_quality": "1080"}),
        encoding="utf-8",
    )
    cfg = ConfigManager(cfg_path).load()
    assert cfg.language == "vi"
    assert cfg.bitrate_kbps == 192
    assert cfg.video_quality == "1080"


def test_recovers_from_corrupted_json_with_backup(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{broken json", encoding="utf-8")
    cfg = ConfigManager(cfg_path).load()
    assert isinstance(cfg, AppConfig)
    assert cfg_path.with_suffix(".json.bak").is_file()
