"""Offline backend for trying the UI and cycle without a model.

It only drops a few filler words and tidies whitespace, after a short delay.
"""

from __future__ import annotations

import re
import threading
from typing import Any

from .base import Cancelled

_FILLERS = re.compile(r"(?i)(?<![\w])(um+|uh+|erm|嗯+|呃+|啊+)[,，]?\s*")


class DummyBackend:
    name = "dummy"

    def __init__(self, section: dict[str, Any], timeout: float, build: Any):
        self.delay = float(section.get("delay_s", 1.0))

    def polish(self, text: str, cancel: threading.Event) -> str:
        if cancel.wait(self.delay):
            raise Cancelled()
        out = _FILLERS.sub("", text)
        out = re.sub(r"[ \t]+", " ", out)
        return out.strip()
