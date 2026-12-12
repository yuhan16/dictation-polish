"""Rotating log file in the config folder. Never logs draft/result text unless enabled."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from . import config


def log_dir() -> Path:
    return config.config_dir() / "logs"


def setup(level: str = "info", to_stderr: bool = False) -> Path:
    directory = log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "dictation-polish.log"
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3,
                                                   encoding="utf-8")
    handler.setFormatter(fmt)
    root.addHandler(handler)
    if to_stderr and sys.stderr is not None:
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        root.addHandler(stream)
    return path
