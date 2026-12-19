"""Linux X11 platform (development stand-in). Wayland is not supported."""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Hashable

from .base import BasePlatform, Clipboard, autostart_command, rounded_rect_rows

_MODIFIER_KEYSYMS = {
    "ctrl": ("Control_L", "Control_R"),
    "alt": ("Alt_L", "Alt_R", "Meta_L", "Meta_R", "ISO_Level3_Shift"),
    "shift": ("Shift_L", "Shift_R"),
    "cmd": ("Super_L", "Super_R"),
}


class XTestKeys:
    """Ctrl+<key> through the XTest extension with the keyboard's own keycodes.

    pynput's X11 controller changes the keyboard mapping to send keys; GTK4 apps
    (gnome-text-editor, ...) then drop the events. Plain XTest works everywhere.
    """

    def __init__(self, display: Any, lock: threading.Lock, key_delay: float):
        from Xlib import XK

        self._d = display
        self._lock = lock
        self._delay = key_delay
        self._ctrl = display.keysym_to_keycode(XK.XK_Control_L)

    def combo(self, char: str) -> None:
        from Xlib import X, XK
        from Xlib.ext import xtest

        code = self._d.keysym_to_keycode(XK.string_to_keysym(char))
        if not code or not self._ctrl:
            raise RuntimeError(f"no keycode for Ctrl+{char}")
        for event, keycode, pause in (
            (X.KeyPress, self._ctrl, self._delay),
            (X.KeyPress, code, 0.0),
            (X.KeyRelease, code, self._delay),
            (X.KeyRelease, self._ctrl, self._delay),
        ):
            with self._lock:
                xtest.fake_input(self._d, event, keycode)
                self._d.sync()
            if pause:
                time.sleep(pause)


class LinuxX11Platform(BasePlatform):
    def __init__(self, clipboard: Clipboard, key_delay: float):
        from Xlib import XK, display

        self._display = display.Display()
        self._lock = threading.Lock()  # Xlib displays aren't thread-safe
        super().__init__(clipboard, XTestKeys(self._display, self._lock, key_delay))
        self._root = self._display.screen().root
        self._active_atom = self._display.intern_atom("_NET_ACTIVE_WINDOW")
        self._modifier_codes = {
            name: {code for keysym in keysyms if (value := XK.string_to_keysym(keysym))
                   for code, _ in self._display.keysym_to_keycodes(value)}
            for name, keysyms in _MODIFIER_KEYSYMS.items()}

    def foreground_window(self) -> Hashable:
        from Xlib import X

        with self._lock:
            prop = self._root.get_full_property(self._active_atom, X.AnyPropertyType)
        return int(prop.value[0]) if prop and len(prop.value) else None

    def held_modifiers(self) -> set[str]:
        with self._lock:
            keymap = self._display.query_keymap()
        return {name for name, codes in self._modifier_codes.items()
                if any(keymap[code // 8] & (1 << (code % 8)) for code in codes)}

    def is_foreground(self, tk_window: Any) -> bool:
        active = self.foreground_window()
        if not active:
            return False
        with self._lock:
            win = self._display.create_resource_object("window", tk_window.winfo_id())
            root_id = self._root.id
            while win.id != root_id:
                if win.id == active:
                    return True
                win = win.query_tree().parent
        return False

    def _outer_window(self, tk_window: Any) -> Any:
        """The X window that is a direct child of the root (Tk adds a wrapper).

        Call with ``self._lock`` held.
        """
        win = self._display.create_resource_object("window", tk_window.winfo_id())
        root_id = self._root.id
        while True:
            parent = win.query_tree().parent
            if parent is None or parent.id == root_id or parent.id == 0:
                return win
            win = parent

    def make_focus_free(self, window: Any) -> None:
        """Tell the window manager never to give the button keyboard focus.

        The Tk window is already override-redirect, which keeps most window
        managers away; WM_HINTS.input = False covers the rest.
        """
        from Xlib import Xutil

        window.update_idletasks()
        with self._lock:
            win = self._outer_window(window)
            hints = win.get_wm_hints() or {}
            flags = getattr(hints, "flags", 0) | Xutil.InputHint
            win.set_wm_hints(flags=flags, input=0)
            self._display.flush()


    def monitor_area(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        """The monitor under a point, from RandR (1.5) monitor list."""
        try:
            with self._lock:
                monitors = [(m.x, m.y, m.width_in_pixels, m.height_in_pixels)
                            for m in self._root.xrandr_get_monitors().monitors]
        except Exception:
            monitors = []
        screen = self._display.screen()  # all monitors together, when RandR can't list them
        for mx, my, mw, mh in monitors or [(0, 0, screen.width_in_pixels, screen.height_in_pixels)]:
            if mx <= x < mx + mw and my <= y < my + mh:
                return (mx, my, mw, mh)
        return None

    def round_corners(self, window: Any, radius: int) -> None:
        """Cut the window to a rounded rectangle with the X11 Shape extension."""
        from Xlib.ext import shape

        window.update_idletasks()
        # The requested size, not winfo_width: that lags until the X server
        # confirms a resize, and borderless windows always get what they ask for.
        w, h = window.winfo_reqwidth(), window.winfo_reqheight()
        with self._lock:
            if not self._display.has_extension("SHAPE"):
                return
            win = self._outer_window(window)
            win.shape_rectangles(shape.SO.Set, shape.SK.Bounding, 0, 0, 0,
                                 rounded_rect_rows(w, h, radius))
            self._display.flush()


def _desktop_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / "dictation-polish.desktop"


def autostart(enable: bool) -> str:
    path = _desktop_file()
    if not enable:
        path.unlink(missing_ok=True)
        return f"removed {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = " ".join(shlex.quote(a) for a in autostart_command())
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=dictation-polish\n"
        "Comment=Polish dictated text in any text box\n"
        f"Exec={cmd}\n"
        "X-GNOME-Autostart-enabled=true\n"
        "NoDisplay=true\n",
        encoding="utf-8",
    )
    return f"wrote {path}"


def autostart_enabled() -> bool:
    return _desktop_file().is_file()


def open_path(path: str) -> None:
    subprocess.Popen(["xdg-open", path])
