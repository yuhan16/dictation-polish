"""Per-OS platform layer: keys, clipboard, foreground window, focus-free button, autostart."""

from __future__ import annotations

import os
import sys
from typing import Any, Callable

from .base import BasePlatform, Clipboard


class UnsupportedPlatform(Exception):
    pass


def check_supported() -> None:
    if sys.platform.startswith("linux"):
        if os.environ.get("WAYLAND_DISPLAY") and os.environ.get("XDG_SESSION_TYPE") == "wayland":
            raise UnsupportedPlatform(
                "Wayland session: global hotkeys and synthetic keys aren't allowed there. "
                "Log in with an X11 session ('Ubuntu on Xorg')."
            )
        if not os.environ.get("DISPLAY"):
            raise UnsupportedPlatform("no X11 display (DISPLAY is not set)")
    elif sys.platform not in ("win32", "darwin"):
        raise UnsupportedPlatform(f"unsupported OS: {sys.platform}")


def os_module():
    """The module for this OS. Besides its platform class, each one has ``autostart(enable)``,
    ``autostart_enabled()`` and ``open_path(path)``."""
    if sys.platform == "win32":
        from . import windows as module
    elif sys.platform == "darwin":
        from . import macos as module
    else:
        from . import linux_x11 as module
    return module


def create(clipboard: Clipboard, key_delay: float,
           call_in_main: Callable[[Callable[[], Any]], Any]) -> BasePlatform:
    check_supported()
    if sys.platform == "win32":
        from .windows import WindowsPlatform

        return WindowsPlatform(clipboard, key_delay)
    if sys.platform == "darwin":
        from .macos import MacPlatform

        return MacPlatform(clipboard, key_delay, call_in_main)
    from .linux_x11 import LinuxX11Platform

    return LinuxX11Platform(clipboard, key_delay)
