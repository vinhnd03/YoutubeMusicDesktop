from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.utils.logger import setup_logger


def test_setup_logger_rotating_utf8_and_idempotent(tmp_path: Path) -> None:
    logger_name = f"yt_music_test_{tmp_path.name}"
    log_dir = tmp_path / "logs"

    logger = setup_logger(log_dir, name=logger_name, level=logging.DEBUG)
    try:
        assert logger.propagate is False
        assert logger.level == logging.DEBUG
        assert (log_dir / "app.log").is_file()

        rotating = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
        assert len(rotating) == 1
        assert rotating[0].maxBytes == 2 * 1024 * 1024
        assert rotating[0].backupCount == 3

        handler_count = len(logger.handlers)
        same_logger = setup_logger(log_dir, name=logger_name)
        assert same_logger is logger
        assert len(same_logger.handlers) == handler_count

        logger.info("Xin chào MediaDock v1.0.5")
        for h in logger.handlers:
            h.flush()
        content = (log_dir / "app.log").read_text(encoding="utf-8")
        assert "Xin chào MediaDock v1.0.5" in content
    finally:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()
