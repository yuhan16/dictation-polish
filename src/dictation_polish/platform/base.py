"""Pieces shared by the per-OS platforms: synthetic keys, the global hotkey, clipboard protocol."""

from __future__ import annotations

import logging
import math
import sys
import threading
import time
from typing import Any, Callable, Hashable, Protocol

log = logging.getLogger(__name__)


class Clipboard(Protocol):
    def get_text(self) -> str | None: ...
    def set_text(self, text: str) -> None: ...


class KeySender:
    """Sends Copy / SelectAll / Paste with pynput (Ctrl on Windows, Cmd on macOS).

    Linux uses its own XTest sender: pynput's X11 controller remaps keycodes in a
    way GTK4 apps ignore.
    """

    def __init__(self, key_delay: float):
        from pynput.keyboard import Controller, Key

        self._kb = Controller()
        self._mod = Key.cmd if sys.platform == "darwin" else Key.ctrl
        self._delay = key_delay
        self._lock = threading.Lock()

    def combo(self, char: str) -> None:
        with self._lock:
            with self._kb.pressed(self._mod):
                time.sleep(self._delay)
                self._kb.press(char)
                self._kb.release(char)
                time.sleep(self._delay)
            time.sleep(self._delay)


class BasePlatform:
    """Implements the cycle's ``Platform`` from a clipboard, a KeySender and two OS hooks."""

    def __init__(self, clipboard: Clipboard, key_delay: float, keys: Any = None):
        self.clipboard = clipboard
        self.keys = keys or KeySender(key_delay)

    def send_copy(self) -> None:
        self.keys.combo("c")

    def send_select_all(self) -> None:
        self.keys.combo("a")

    def send_paste(self) -> None:
        self.keys.combo("v")

    def clipboard_get_text(self) -> str | None:
        return self.clipboard.get_text()

    def clipboard_set_text(self, text: str) -> None:
        self.clipboard.set_text(text)

    # Per OS:
    def foreground_window(self) -> Hashable:
        raise NotImplementedError

    def modifiers_down(self) -> bool:
        raise NotImplementedError

    def modifiers_released(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.modifiers_down():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        return True

    def make_focus_free(self, window: Any) -> None:
        pass

    def round_corners(self, window: Any, radius: int) -> None:
        """Clip a borderless Tk toplevel to a rounded rectangle (best effort)."""

    def monitor_area(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        """(x, y, width, height) of the monitor that contains this point, or None.

        Tk only knows the whole X screen, which spans every monitor.
        """
        return None

    # Set on systems where a menu can't grab clicks in other apps (Windows).
    mouse_down: Callable[[], bool] | None = None

    def make_hotkey(self, spec: str, callback: Callable[[], None]) -> Any:
        """A global hotkey with ``start()`` and ``stop()``."""
        return HotkeyListener(spec, callback)

    def missing_permission(self) -> str | None:
        """Why the OS would drop our keys, or None when all is well."""
        return None

    def is_foreground(self, tk_window: Any) -> bool:
        """Is this Tk toplevel the foreground window? (self-test safety guard)"""
        raise NotImplementedError


def rounded_rect_rows(width: int, height: int, radius: int) -> list[tuple[int, int, int, int]]:
    """Rectangles (x, y, w, h) whose union is a rounded rectangle.

    Tk windows can't have see-through pixels, so the shape is cut out of the
    window instead: one rectangle per corner row plus one for the middle.
    """
    r = max(0, min(radius, width // 2, height // 2))
    rects = []
    for dy in range(r):
        inset = round(r - math.sqrt(r * r - (r - dy - 0.5) ** 2))
        rects.append((inset, dy, width - 2 * inset, 1))
        rects.append((inset, height - 1 - dy, width - 2 * inset, 1))
    if height - 2 * r > 0:
        rects.append((0, r, width, height - 2 * r))
    return rects


def autostart_command() -> list[str]:
    """The command that starts the app in the background, for login items."""
    import shutil
    from pathlib import Path

    if sys.platform == "win32":
        exe = shutil.which("dictation-polishw")
        if exe:
            return [exe, "run", "--foreground"]
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return [str(pythonw if pythonw.exists() else sys.executable), "-m", "dictation_polish", "run", "--foreground"]
    exe = shutil.which("dictation-polish")
    if exe:
        return [exe, "run", "--foreground"]
    return [sys.executable, "-m", "dictation_polish", "run", "--foreground"]


# --- global hotkey -----------------------------------------------------------

_MAC_KEYCODES = {
    0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v",
    11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t", 18: "1", 19: "2",
    20: "3", 21: "4", 22: "6", 23: "5", 25: "9", 26: "7", 28: "8", 29: "0", 31: "o",
    32: "u", 34: "i", 35: "p", 37: "l", 38: "j", 40: "k", 45: "n", 46: "m",
}

MODIFIER_NAMES = {"ctrl", "alt", "shift", "cmd"}


def parse_hotkey(spec: str) -> tuple[frozenset[str], str]:
    """``"<ctrl>+<alt>+j"`` -> ({"ctrl", "alt"}, "j"). Special keys stay as names ("f9")."""
    mods: set[str] = set()
    main: str | None = None
    for part in spec.lower().split("+"):
        part = part.strip()
        name = part[1:-1] if part.startswith("<") and part.endswith(">") else part
        name = {"control": "ctrl", "option": "alt", "super": "cmd", "win": "cmd", "meta": "cmd"}.get(name, name)
        if name in MODIFIER_NAMES:
            mods.add(name)
        elif main is None and name:
            main = name
        else:
            raise ValueError(f"bad hotkey {spec!r}")
    if main is None or not mods:
        raise ValueError(f"hotkey {spec!r} needs at least one modifier and one key")
    return frozenset(mods), main


def key_identity(key: Any) -> str | None:
    """Name a pynput key independent of held modifiers: 'j', '5', 'f9', or 'ctrl'/'alt'/...

    pynput's own ``char`` is unreliable here: Ctrl+J gives '\\n' on Windows and
    Option+J gives '∆' on macOS, so letters and digits come from the key code.
    """
    from pynput.keyboard import Key, KeyCode

    if isinstance(key, Key):
        name = key.name
        for mod in ("ctrl", "alt", "shift", "cmd"):
            if name == mod or name.startswith(mod + "_"):
                return mod
        if name == "alt_gr":
            return "alt"
        return name
    if isinstance(key, KeyCode):
        vk = key.vk
        if vk is not None:
            if sys.platform == "win32" and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
                return chr(vk).lower()
            if sys.platform == "darwin" and vk in _MAC_KEYCODES:
                return _MAC_KEYCODES[vk]
            if sys.platform.startswith("linux") and 0x20 < vk < 0x7F:
                return chr(vk).lower()  # X11 keysym of a Latin key
        if key.char:
            ch = key.char
            if len(ch) == 1 and ord(ch) < 0x20:  # control character: Ctrl+letter
                return chr(ord(ch) + 0x60)
            return ch.lower()
    return None


class HotkeyListener:
    """Calls ``callback`` when exactly the configured modifiers plus the key are pressed.

    It also tracks which modifiers are held, as a fallback for
    ``modifiers_down`` on systems without a direct query.
    """

    def __init__(self, spec: str, callback: Callable[[], None]):
        self.mods, self.main = parse_hotkey(spec)
        self.callback = callback
        self.held: set[str] = set()
        self._listener = None

    def start(self) -> None:
        from pynput import keyboard

        self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()

    def _on_press(self, key: Any) -> None:
        ident = key_identity(key)
        if ident in MODIFIER_NAMES:
            self.held.add(ident)
            return
        if ident == self.main and self.held == set(self.mods):
            try:
                self.callback()
            except Exception:
                log.exception("hotkey callback failed")

    def _on_release(self, key: Any) -> None:
        ident = key_identity(key)
        if ident in MODIFIER_NAMES:
            self.held.discard(ident)
