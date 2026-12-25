"""Offline rotating file logger stored inside ./data/logs/."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure_logging(log_file: Path, level: int = logging.INFO) -> logging.Logger:
    """Configure the root ``skycull`` logger to write to ``./data/logs/skycull.log``."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("skycull")
    logger.setLevel(level)

    resolved_target = str(log_file.resolve())
    for existing in logger.handlers:
        if isinstance(existing, RotatingFileHandler) and existing.baseFilename == resolved_target:
            return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        resolved_target,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger
