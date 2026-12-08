from __future__ import annotations

import os
import sys
from pathlib import Path

from loguru import logger

from .config import Settings


_configured = False


def _secure_opener(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def configure_logging(settings: Settings) -> Path:
    """Configure human-readable stderr plus persistent structured audit logs."""
    global _configured
    log_dir = Path(settings.log_dir).expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_dir.chmod(0o700)
    log_file = log_dir / "agent-proxy.jsonl"
    if _configured:
        return log_file

    logger.remove()
    logger.add(
        sys.stderr,
        level=settings.log_level,
        colorize=False,
        backtrace=False,
        diagnose=False,
        enqueue=True,
        format="{time:YYYY-MM-DDTHH:mm:ss.SSSZ} | {level} | {message} | {extra}",
    )
    logger.add(
        log_file,
        level=settings.log_level,
        serialize=True,
        rotation=settings.log_rotation or None,
        retention=None,
        compression="gz",
        opener=_secure_opener,
        backtrace=False,
        diagnose=False,
        enqueue=True,
    )
    _configured = True
    return log_file
