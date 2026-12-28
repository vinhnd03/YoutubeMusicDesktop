from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from src.core.models import AppConfig

logger = logging.getLogger("yt_music.config")


class ConfigManager:
    """Loads, validates, and atomically persists AppConfig as config.json."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = Path(config_path)

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            cfg = AppConfig()
            self.save(cfg)
            return cfg

        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Root config JSON must be an object.")
            return AppConfig.from_dict(raw)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Corrupted config.json (%s); backing up and resetting to defaults.", exc)
            self._backup_corrupt_file()
            cfg = AppConfig()
            self.save(cfg)
            return cfg

    def save(self, config: AppConfig) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(config.to_dict(), indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".config_",
            suffix=".tmp",
            dir=str(self.config_path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_name, self.config_path)
        except OSError:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
            raise

    def _backup_corrupt_file(self) -> None:
        if not self.config_path.exists():
            return
        backup_path = self.config_path.with_suffix(".json.bak")
        try:
            shutil.copy2(self.config_path, backup_path)
        except OSError:
            logger.debug("Could not create backup of corrupted config file.")
