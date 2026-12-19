"""Single instance and control commands (stop / show / hide / ping).

The running instance holds an exclusive lock on ``instance.lock`` in the config
folder and listens on a local socket (Unix) or named pipe (Windows). Other
invocations send one-line commands over it.
"""

from __future__ import annotations

import getpass
import hashlib
import logging
import os
import secrets
import sys
import threading
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path
from typing import Callable

from . import config

log = logging.getLogger(__name__)

COMMANDS = ("ping", "stop", "show", "hide", "trigger", "reload")


class AlreadyRunning(Exception):
    pass


def _address() -> tuple[str, str]:
    if sys.platform == "win32":
        user = "".join(ch for ch in getpass.getuser() if ch.isalnum()) or "user"
        home = os.environ.get("DICTATION_POLISH_HOME")  # a second copy with its own folder
        suffix = "-" + hashlib.sha256(os.path.normcase(os.path.abspath(home)).encode()).hexdigest()[:12] if home else ""
        return rf"\\.\pipe\dictation-polish-{user}{suffix}", "AF_PIPE"
    return str(config.config_dir() / "instance.sock"), "AF_UNIX"


def _key_path() -> Path:
    return config.config_dir() / "instance.key"


class _FileLock:
    def __init__(self, path: Path):
        self.path = path
        self._fh = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None


class InstanceServer:
    """Owned by the running instance. ``handler(cmd)`` runs on the server thread."""

    def __init__(self, handler: Callable[[str], str]):
        self._handler = handler
        self._lock = _FileLock(config.config_dir() / "instance.lock")
        self._listener: Listener | None = None
        self._thread: threading.Thread | None = None
        self._closing = False

    def start(self) -> None:
        if not self._lock.acquire():
            raise AlreadyRunning()
        address, family = _address()
        if family == "AF_UNIX" and os.path.exists(address):
            os.unlink(address)  # stale socket from a crashed run; we hold the lock
        authkey = secrets.token_bytes(32)
        key_path = _key_path()
        key_path.write_bytes(b"")
        if sys.platform != "win32":
            os.chmod(key_path, 0o600)
        key_path.write_bytes(authkey)
        self._listener = Listener(address, family=family, authkey=authkey)
        if family == "AF_UNIX":
            os.chmod(address, 0o600)
        self._thread = threading.Thread(target=self._serve, name="instance-server", daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        assert self._listener is not None
        while not self._closing:
            try:
                conn = self._listener.accept()
            except Exception:  # auth failure, or closed during shutdown
                if self._closing:
                    return
                log.warning("instance: rejected a connection", exc_info=True)
                continue
            with conn:
                self._handle(conn)

    def _handle(self, conn: Connection) -> None:
        try:
            cmd = conn.recv()
            reply = self._handler(cmd) if cmd in COMMANDS else f"unknown command {cmd!r}"
            conn.send(reply)
        except Exception:
            log.exception("instance: command failed")

    def close(self) -> None:
        self._closing = True
        address, family = _address()
        if self._listener is not None:
            try:
                # Wake the blocked accept() so the thread can exit.
                self._listener.close()
            except Exception:
                pass
        if family == "AF_UNIX":
            try:
                os.unlink(address)
            except OSError:
                pass
        self._lock.release()


def send_command(cmd: str, timeout: float = 3.0) -> str | None:
    """Send ``cmd`` to the running instance. Returns its reply, or None if none is running."""
    address, family = _address()
    key_path = _key_path()
    if not key_path.exists():
        return None
    if family == "AF_UNIX" and not os.path.exists(address):
        return None
    try:
        with Client(address, family=family, authkey=key_path.read_bytes()) as conn:
            conn.send(cmd)
            return conn.recv() if conn.poll(timeout) else "no reply"
    except (OSError, EOFError, AuthenticationError):
        return None


def is_running() -> bool:
    return send_command("ping") == "pong"
