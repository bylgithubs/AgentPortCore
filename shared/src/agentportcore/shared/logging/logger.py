from __future__ import annotations

import sys

from agentportcore.shared.config.settings import get_settings
from loguru import logger

_initialized = False


def get_logger():
    global _initialized
    if not _initialized:
        _init_logger()
        _initialized = True
    return logger


def _init_logger() -> None:
    s = get_settings()
    logger.remove()
    logger.add(
        sink=lambda msg: sys.stdout.write(msg),
        level=s.LOG_LEVEL,
        format="<green>{time:HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>",
        colorize=True,
    )
