"""Backend interface and helpers shared by the backends."""

from __future__ import annotations

import threading
from typing import Callable, Protocol, TypeVar

T = TypeVar("T")

POLL_S = 0.05


class Cancelled(Exception):
    """The user cancelled the polish (button or hotkey)."""


class BackendError(Exception):
    """The backend failed; the message is shown to the user."""


class Backend(Protocol):
    name: str

    def polish(self, text: str, cancel: threading.Event) -> str: ...


def run_cancellable(fn: Callable[[], T], cancel: threading.Event, timeout: float) -> T:
    """Run a blocking call on a helper thread; return early on cancel or timeout.

    A cancelled HTTP request is left to finish in the background (its result is
    dropped). That is cheap and avoids depending on per-library abort support.
    """
    box: dict[str, object] = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as e:  # re-raised on the caller's thread
            box["error"] = e

    t = threading.Thread(target=target, name="backend-call", daemon=True)
    t.start()
    waited = 0.0
    while t.is_alive():
        if cancel.wait(POLL_S):
            raise Cancelled()
        waited += POLL_S
        if waited >= timeout:
            raise BackendError(f"timed out after {timeout:.0f} s")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["value"]  # type: ignore[return-value]
