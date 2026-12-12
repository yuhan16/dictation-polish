"""Fake platform and backend for cycle tests.

``FakePlatform`` simulates one focused text box: text, selection, focus and a
text clipboard. Copy with no selection leaves the clipboard alone, like most
GUI text fields. Hooks let a test misbehave at chosen moments.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from dictation_polish.backends.base import BackendError, Cancelled


class FakePlatform:
    def __init__(self, text: str = "", selection: tuple[int, int] | None = None,
                 clipboard: str | None = "old clipboard"):
        self.text = text
        self.selection = selection  # (start, end) or None
        self.clipboard = clipboard
        self.window = "editor"
        self.modifiers_down = False
        self.copy_delay = 0.0  # seconds before a copy lands on the clipboard
        self.copy_ignored = False  # app ignores Ctrl+C entirely
        self.log: list[str] = []
        self.paste_count = 0
        self.on_copy: Callable[[FakePlatform], None] | None = None
        self._pending: list[threading.Timer] = []

    # -- keys -----------------------------------------------------------------

    def send_copy(self) -> None:
        self.log.append("copy")
        if self.on_copy:
            self.on_copy(self)
        if self.copy_ignored or self.selection is None:
            return
        start, end = self.selection
        if start == end:
            return
        content = self.text[start:end]
        if self.copy_delay:
            t = threading.Timer(self.copy_delay, self._set_clip, (content,))
            self._pending.append(t)
            t.start()
        else:
            self.clipboard = content

    def _set_clip(self, content: str) -> None:
        self.clipboard = content

    def send_select_all(self) -> None:
        self.log.append("select_all")
        self.selection = (0, len(self.text))

    def send_paste(self) -> None:
        self.log.append("paste")
        self.paste_count += 1
        if self.clipboard is None:
            return
        start, end = self.selection if self.selection else (len(self.text), len(self.text))
        self.text = self.text[:start] + self.clipboard + self.text[end:]
        self.selection = None

    def modifiers_released(self, timeout: float) -> bool:
        return not self.modifiers_down

    def foreground_window(self):
        return self.window

    def clipboard_get_text(self) -> str | None:
        return self.clipboard

    def clipboard_set_text(self, text: str) -> None:
        self.clipboard = text

    # -- user actions during a cycle ------------------------------------------

    def user_click_in_box(self) -> None:
        self.selection = None

    def user_types(self, more: str) -> None:
        self.text += more
        self.selection = None

    def user_copies(self, text: str) -> None:
        self.clipboard = text


class FakeBackend:
    """Returns ``result`` (or ``fn(draft)``), optionally after a delay, or raises."""

    name = "fake"

    def __init__(self, result: str | Callable[[str], str] = "Polished.", delay: float = 0.0,
                 error: Exception | None = None, wait_for_cancel: bool = False,
                 during: Callable[[], None] | None = None):
        self.result = result
        self.delay = delay
        self.error = error
        self.wait_for_cancel = wait_for_cancel
        self.during = during  # runs while "the model is thinking"
        self.calls: list[str] = []

    def polish(self, text: str, cancel: threading.Event) -> str:
        self.calls.append(text)
        if self.during:
            self.during()
        if self.wait_for_cancel:
            if cancel.wait(5):
                raise Cancelled()
            raise AssertionError("test expected a cancel")
        if self.delay and cancel.wait(self.delay):
            raise Cancelled()
        if self.error:
            raise self.error
        return self.result(text) if callable(self.result) else self.result


class CrashingBackend(FakeBackend):
    def polish(self, text, cancel):
        raise RuntimeError("boom")


def backend_error(msg: str = "network down") -> BackendError:
    return BackendError(msg)


def wait_until(pred: Callable[[], bool], timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()
