"""The polish cycle as plain logic (design doc section 5).

Depends only on the ``Platform`` and ``Backend`` interfaces, so it runs against
fakes in tests on any OS.
"""

from __future__ import annotations

import enum
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Hashable, Protocol

from ..backends.base import Backend, BackendError, Cancelled
from ..config import Timing
from ..prompt import sanitize

log = logging.getLogger(__name__)

POLL_S = 0.02


class Platform(Protocol):
    def send_copy(self) -> None: ...
    def send_select_all(self) -> None: ...
    def send_paste(self) -> None: ...
    def modifiers_released(self, timeout: float) -> bool: ...
    def foreground_window(self) -> Hashable: ...
    def clipboard_get_text(self) -> str | None: ...
    def clipboard_set_text(self, text: str) -> None: ...


class Mode(enum.Enum):
    SELECTION = "selection"
    ALL = "all"


class Outcome(enum.Enum):
    PASTED = "pasted"
    UNCHANGED = "already clean"
    NOTHING = "nothing to polish"
    TOO_LONG = "too long"
    MODIFIERS_HELD = "modifier keys still held"
    CANCELLED = "cancelled"
    WINDOW_CHANGED = "window changed"
    TEXT_CHANGED = "text changed"
    NOT_RELEASED = "modifier keys were held down"
    SUSPICIOUS = "result looked suspicious"
    ERROR = "error"

    @property
    def shows_result(self) -> bool:
        """Outcomes where we have a polished text but didn't paste it."""
        return self in (Outcome.WINDOW_CHANGED, Outcome.TEXT_CHANGED, Outcome.NOT_RELEASED, Outcome.SUSPICIOUS)


@dataclass
class CycleResult:
    outcome: Outcome
    draft: str | None = None
    result: str | None = None
    mode: Mode | None = None
    message: str = ""  # detail for the user (error text, suspicious reason)
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def reason(self) -> str:
        return self.message or self.outcome.value


def _normalize(text: str | None) -> str | None:
    return None if text is None else text.replace("\r\n", "\n")


class PolishCycle:
    def __init__(
        self,
        platform: Platform,
        backend: Backend,
        timing: Timing,
        max_chars: int = 8000,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.p = platform
        self.backend = backend
        self.timing = timing
        self.max_chars = max_chars
        self.sleep = sleep

    # -- helpers --------------------------------------------------------------

    def _wait_clipboard_change(self, marker: str, timeout: float) -> str | None:
        """Poll until the clipboard no longer holds ``marker``. Returns the new text or None.

        Reading can fail for a moment while another program uses the clipboard, so no text
        is not an answer yet: taken for an empty selection, we would polish the whole box.
        """
        deadline = time.monotonic() + timeout
        while True:
            current = self.p.clipboard_get_text()
            if current is not None and current != marker:
                return current
            if time.monotonic() >= deadline:
                return None
            self.sleep(POLL_S)

    def _copy(self, mode: Mode, marker: str) -> str | None:
        """Put the marker on the clipboard, send the copy keys for ``mode``, return the copied text."""
        self.p.clipboard_set_text(marker)
        if mode is Mode.SELECTION:
            self.p.send_copy()
            return self._wait_clipboard_change(marker, self.timing.copy_wait)
        self.p.send_select_all()
        self.sleep(self.timing.key_delay)
        self.p.send_copy()
        return self._wait_clipboard_change(marker, self.timing.select_all_copy_wait)

    def _restore(self, saved: str | None) -> None:
        # Non-text clipboard contents can't be restored (v1); leave it empty
        # rather than holding our marker.
        self.p.clipboard_set_text(saved if saved is not None else "")

    # -- the cycle ------------------------------------------------------------

    def run(self, cancel: threading.Event) -> CycleResult:
        t0 = time.monotonic()
        timings: dict[str, float] = {}

        def done(outcome: Outcome, **kw) -> CycleResult:
            timings["total"] = time.monotonic() - t0
            return CycleResult(outcome, timings=timings, **kw)

        if not self.p.modifiers_released(self.timing.modifier_release_timeout):
            return done(Outcome.MODIFIERS_HELD)
        if cancel.is_set():
            return done(Outcome.CANCELLED)

        window = self.p.foreground_window()
        saved = self.p.clipboard_get_text()
        marker = f"⁣dictation-polish:{uuid.uuid4()}"

        # READ
        try:
            mode = Mode.SELECTION
            draft = self._copy(Mode.SELECTION, marker)
            if not draft:  # no selection (or an empty one): take the whole box
                mode = Mode.ALL
                draft = self._copy(Mode.ALL, marker)
        finally:
            # The clipboard is the user's again while the model runs.
            self._restore(saved)
        timings["read"] = time.monotonic() - t0

        if not draft or not draft.strip():
            return done(Outcome.NOTHING, mode=mode)
        draft = _normalize(draft)
        assert draft is not None
        if len(draft) > self.max_chars:
            return done(Outcome.TOO_LONG, draft=draft, mode=mode,
                        message=f"text is longer than {self.max_chars} characters")

        # POLISH
        t_model = time.monotonic()
        try:
            raw = self.backend.polish(draft, cancel)
        except Cancelled:
            return done(Outcome.CANCELLED, draft=draft, mode=mode)
        except BackendError as e:
            return done(Outcome.ERROR, draft=draft, mode=mode, message=str(e))
        except Exception as e:  # a bug in a backend must not kill the app
            log.exception("backend %s crashed", getattr(self.backend, "name", "?"))
            return done(Outcome.ERROR, draft=draft, mode=mode, message=f"{type(e).__name__}: {e}")
        timings["model"] = time.monotonic() - t_model
        if cancel.is_set():
            return done(Outcome.CANCELLED, draft=draft, mode=mode)

        try:
            checked = sanitize.check(raw, draft)
        except sanitize.EmptyResult as e:
            return done(Outcome.ERROR, draft=draft, mode=mode, message=str(e))
        result = checked.text
        if result == draft.strip():
            return done(Outcome.UNCHANGED, draft=draft, result=result, mode=mode)
        if checked.suspicious:
            return done(Outcome.SUSPICIOUS, draft=draft, result=result, mode=mode,
                        message=checked.suspicious)
        if mode is Mode.SELECTION:  # keep the line break or space that separates it from the rest
            start = len(draft) - len(draft.lstrip())
            result = draft[:start] + result + draft[len(draft.rstrip()):]

        # CHECK: no keys held that would turn ours into other shortcuts (the user may just have
        # pressed the hotkey to cancel), same window, same text. Anything the user copied meanwhile is
        # saved again so we restore that, not the older clipboard.
        released = self.p.modifiers_released(self.timing.modifier_release_timeout)
        if cancel.is_set():
            return done(Outcome.CANCELLED, draft=draft, result=result, mode=mode)
        if not released:
            return done(Outcome.NOT_RELEASED, draft=draft, result=result, mode=mode)
        if self.p.foreground_window() != window:
            return done(Outcome.WINDOW_CHANGED, draft=draft, result=result, mode=mode)
        saved = self.p.clipboard_get_text()
        try:
            reread = _normalize(self._copy(mode, marker))
        except Exception:
            self._restore(saved)
            raise
        released = reread != draft or self.p.modifiers_released(self.timing.modifier_release_timeout)
        if reread != draft or not released or cancel.is_set():
            self._restore(saved)
            outcome = (Outcome.CANCELLED if cancel.is_set() else
                       Outcome.TEXT_CHANGED if reread != draft else Outcome.NOT_RELEASED)
            return done(outcome, draft=draft, result=result, mode=mode)

        # WRITE
        self.p.clipboard_set_text(result)
        self.p.send_paste()
        self.sleep(self.timing.paste_restore_delay)
        if self.p.clipboard_get_text() == result:
            self._restore(saved)
        return done(Outcome.PASTED, draft=draft, result=result, mode=mode)
