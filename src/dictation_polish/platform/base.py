"""Pieces shared by the per-OS platforms: synthetic keys, the global hotkey, clipboard protocol."""

from __future__ import annotations

import logging
import math
import sys
import time
from typing import Any, Callable, Hashable, Protocol

log = logging.getLogger(__name__)


class Clipboard(Protocol):
    def get_text(self) -> str | None: ...
    def set_text(self, text: str) -> None: ...


class BasePlatform:
    """Implements the cycle's ``Platform`` from a clipboard, a key sender and two OS hooks."""

    def __init__(self, clipboard: Clipboard, keys: Any):
        self.clipboard = clipboard
        self.keys = keys  # has combo(char): press Ctrl (Cmd on macOS) and that key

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

    def held_modifiers(self) -> set[str]:
        """Which of ctrl, alt, shift and cmd are physically down."""
        raise NotImplementedError

    def modifiers_released(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while held := self.held_modifiers():
            if time.monotonic() >= deadline:
                log.info("still held: %s", ", ".join(sorted(held)))
                return False
            time.sleep(0.02)
        return True

    def make_focus_free(self, window: Any) -> None:
        pass

    def round_corners(self, window: Any, radius: int) -> None:
        """Clip a borderless Tk toplevel to a rounded rectangle (best effort)."""

    def monitor_area(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        """(x, y, width, height) of the monitor that contains this point, or None if none does.

        Tk only knows the whole X screen, which spans every monitor.
        """
        raise NotImplementedError

    # Set on systems where a menu can't grab clicks in other apps (Windows).
    mouse_down: Callable[[], bool] | None = None

    def make_hotkey(self, spec: str, callback: Callable[[], None]) -> Any:
        """A global hotkey with ``start()`` and ``stop()``."""
        return HotkeyListener(spec, callback, self.held_modifiers)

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
        return [str(pythonw if pythonw.exists() else sys.executable), "-P", "-m", "dictation_polish", "run", "--foreground"]
    exe = shutil.which("dictation-polish")
    if exe:
        return [exe, "run", "--foreground"]
    return [sys.executable, "-P", "-m", "dictation_polish", "run", "--foreground"]


# --- global hotkey -----------------------------------------------------------

MODIFIER_NAMES = {"ctrl", "alt", "shift", "cmd"}

# Keys besides letters and digits that work on every OS, by pynput's names.
NAMED_KEYS = {
    "space", "enter", "tab", "esc", "backspace", "delete", "insert", "home", "end",
    "page_up", "page_down", "up", "down", "left", "right", *(f"f{n}" for n in range(1, 13)),
}

_ALIASES = {
    "control": "ctrl", "option": "alt", "super": "cmd", "win": "cmd", "meta": "cmd", "command": "cmd",
    "escape": "esc", "return": "enter", "del": "delete", "ins": "insert",
    "pageup": "page_up", "pgup": "page_up", "pagedown": "page_down", "pgdn": "page_down",
}


def parse_hotkey(spec: str) -> tuple[frozenset[str], str]:
    """``"<ctrl>+<alt>+j"`` -> ({"ctrl", "alt"}, "j"). Special keys stay as names ("f9")."""
    mods: set[str] = set()
    main: str | None = None
    for part in spec.lower().split("+"):
        part = part.strip()
        name = part[1:-1] if part.startswith("<") and part.endswith(">") else part
        name = _ALIASES.get(name, name)
        if name in MODIFIER_NAMES:
            mods.add(name)
        elif main is None and name:
            main = name
        else:
            raise ValueError(f"bad hotkey {spec!r}")
    if main is None or not mods:
        raise ValueError(f"hotkey {spec!r} needs at least one modifier and one key")
    return frozenset(mods), main


# X11 names these keys differently while Shift is down, and pynput doesn't know the names.
_X11_SHIFTED = {0xFFE7: "alt", 0xFFE8: "alt", 0xFE20: "tab"}  # Meta_L, Meta_R, ISO_Left_Tab


def key_identity(key: Any) -> str | None:
    """Name a pynput key independent of held modifiers: 'j', '5', 'f9', or 'ctrl'/'alt'/...

    pynput's own ``char`` is unreliable here: Ctrl+J gives '\\n' on Windows, so letters
    and digits come from the key code.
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
            if vk in _X11_SHIFTED:
                return _X11_SHIFTED[vk]
            if sys.platform.startswith("linux") and 0x20 < vk < 0x7F:
                return chr(vk).lower()  # X11 keysym of a Latin key
        if key.char:
            ch = key.char
            if len(ch) == 1 and ord(ch) < 0x20:  # control character: Ctrl+letter
                return chr(ord(ch) + 0x60)
            return ch.lower()
    return None


class HotkeyListener:
    """Calls ``callback`` when exactly the configured modifiers plus the key are pressed (pynput).

    ``held_modifiers`` asks the OS what is down now. Counting presses and releases ourselves goes
    wrong: keys released on the Windows lock screen never reach us, and X11 gives Alt another
    name while Shift is down.
    """

    def __init__(self, spec: str, callback: Callable[[], None], held_modifiers: Callable[[], set[str]]):
        self.mods, self.main = parse_hotkey(spec)
        self.callback = callback
        self.held_modifiers = held_modifiers
        self._fired = False  # a held key repeats, and a second trigger would cancel the first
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
            self._fired = False
        elif ident == self.main and not self._fired:
            try:
                if self.held_modifiers() == self.mods:
                    self._fired = True
                    self.callback()
            except Exception:
                log.exception("hotkey callback failed")

    def _on_release(self, key: Any) -> None:
        if key_identity(key) in MODIFIER_NAMES:
            self._fired = False
