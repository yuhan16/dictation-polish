"""Backend interface and helpers shared by the backends."""

from __future__ import annotations

import os
import subprocess
import tempfile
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


# Removed from CLI subprocess environments so the CLIs use their own logins,
# never a pay-per-use API key that happens to be set.
API_KEY_ENV_VARS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY",
    "DEEPSEEK_API_KEY",
)


def clean_env(extra_remove: tuple[str, ...] = ()) -> dict[str, str]:
    env = dict(os.environ)
    for k in API_KEY_ENV_VARS + extra_remove:
        env.pop(k, None)
    return env


def run_subprocess(
    argv: list[str],
    stdin_text: str,
    cancel: threading.Event,
    timeout: float,
    env: dict[str, str],
    cwd: str,
) -> tuple[int, str, str]:
    """Run a CLI, feeding stdin; kill it on cancel or timeout. Returns (code, stdout, stderr)."""
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True  # own process group, so we can kill its children
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=cwd,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,  # type: ignore[arg-type]
        )
    except FileNotFoundError as e:
        raise BackendError(f"command not found: {argv[0]}") from e
    out: dict[str, str] = {}

    def communicate() -> None:
        try:
            out["stdout"], out["stderr"] = proc.communicate(stdin_text)
        except Exception as e:  # killed mid-write, etc.
            out["stderr"] = str(e)

    t = threading.Thread(target=communicate, name="cli-io", daemon=True)
    t.start()
    waited = 0.0
    try:
        while t.is_alive():
            if cancel.wait(POLL_S):
                raise Cancelled()
            waited += POLL_S
            if waited >= timeout:
                raise BackendError(f"{os.path.basename(argv[0])} timed out after {timeout:.0f} s")
    finally:
        if proc.poll() is None:
            _kill_tree(proc)
            t.join(2)
    return proc.returncode, out.get("stdout", ""), out.get("stderr", "")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the CLI and anything it started (agent CLIs spawn helpers)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
            )
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    if proc.poll() is None:
        proc.kill()


def temp_workdir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="dictation-polish-")


def tail(text: str, n: int = 400) -> str:
    text = text.strip()
    return text if len(text) <= n else "…" + text[-n:]
