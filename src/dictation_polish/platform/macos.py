"""macOS platform (pyobjc + Carbon). Not testable on the Linux dev machine: see docs/manual-test.md.

Sending keys needs the Accessibility permission. The hotkey needs none: it uses
Carbon's RegisterEventHotKey, which also keeps the keys away from the app in
front (Cmd+Option+J would otherwise open Chrome's console). pynput is not used
here: its macOS listener reads the keyboard layout off the main thread, which
can crash a process that runs an AppKit event loop.
"""

from __future__ import annotations

import ctypes
import logging
import plistlib
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Hashable

from .base import _MAC_KEYCODES, BasePlatform, autostart_command, parse_hotkey

log = logging.getLogger(__name__)

LAUNCH_AGENT_LABEL = "com.github.dictation-polish"

# Virtual key codes are positions on a US keyboard.
KEYCODES = {name: code for code, name in _MAC_KEYCODES.items()} | {
    "space": 49, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98,
    "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}

PERMISSION_HELP = (
    "Accessibility permission is missing: turn on your terminal (or Python) in System Settings > "
    "Privacy & Security > Accessibility, then restart dictation-polish"
)


class NSPasteboardClipboard:
    def get_text(self) -> str | None:
        from AppKit import NSPasteboard, NSPasteboardTypeString

        value = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
        return None if value is None else str(value)

    def set_text(self, text: str) -> None:
        from AppKit import NSPasteboard, NSPasteboardTypeString

        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)


class QuartzKeys:
    """Cmd+<key> as Quartz events."""

    def __init__(self, key_delay: float):
        self._delay = key_delay
        self._lock = threading.Lock()

    def combo(self, char: str) -> None:
        import Quartz

        with self._lock:
            for down in (True, False):
                event = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[char], down)
                Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
                time.sleep(self._delay)


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


_CARBON_MODS = {"cmd": 0x0100, "shift": 0x0200, "alt": 0x0800, "ctrl": 0x1000}
_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_EVENT_HOTKEY_PRESSED = 5


def carbon_hotkey(spec: str) -> tuple[int, int]:
    """``"<cmd>+<alt>+j"`` -> (key code, Carbon modifier mask)."""
    mods, main = parse_hotkey(spec)
    if main not in KEYCODES:
        raise ValueError(f"hotkey {spec!r}: key {main!r} is not supported on macOS")
    return KEYCODES[main], sum(_CARBON_MODS[m] for m in mods)


class CarbonHotkey:
    """A system-wide hotkey. ``start`` on the main thread; the callback runs there too."""

    def __init__(self, spec: str, callback: Callable[[], None]):
        self.keycode, self.mods = carbon_hotkey(spec)
        self.callback = callback
        self._refs: list[tuple[Any, ctypes.c_void_p]] = []

    def start(self) -> None:
        carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        ptr = ctypes.c_void_p
        handler_type = ctypes.CFUNCTYPE(ctypes.c_int32, ptr, ptr, ptr)
        carbon.GetApplicationEventTarget.argtypes = []
        carbon.GetApplicationEventTarget.restype = ptr
        carbon.InstallEventHandler.argtypes = [
            ptr, handler_type, ctypes.c_ulong, ctypes.POINTER(_EventTypeSpec), ptr, ctypes.POINTER(ptr)]
        carbon.InstallEventHandler.restype = ctypes.c_int32
        carbon.RegisterEventHotKey.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID, ptr, ctypes.c_uint32, ctypes.POINTER(ptr)]
        carbon.RegisterEventHotKey.restype = ctypes.c_int32
        carbon.UnregisterEventHotKey.argtypes = [ptr]
        carbon.RemoveEventHandler.argtypes = [ptr]

        def on_event(_call: Any, _event: Any, _data: Any) -> int:
            try:
                self.callback()
            except Exception:
                log.exception("hotkey callback failed")
            return 0

        self._handler = handler_type(on_event)  # kept on self: Carbon holds only the pointer
        target = carbon.GetApplicationEventTarget()
        spec = _EventTypeSpec(_EVENT_CLASS_KEYBOARD, _EVENT_HOTKEY_PRESSED)
        handler_ref, hotkey_ref = ptr(), ptr()
        status = carbon.InstallEventHandler(target, self._handler, 1, ctypes.byref(spec), None,
                                            ctypes.byref(handler_ref))
        if status:
            raise OSError(f"InstallEventHandler failed ({status})")
        self._refs.append((carbon.RemoveEventHandler, handler_ref))
        hotkey_id = _EventHotKeyID(int.from_bytes(b"dcpl", "big"), 1)
        status = carbon.RegisterEventHotKey(self.keycode, self.mods, hotkey_id, target, 0,
                                            ctypes.byref(hotkey_ref))
        if status:
            self.stop()
            raise OSError(f"the hotkey is taken by another app or not allowed ({status})")
        self._refs.append((carbon.UnregisterEventHotKey, hotkey_ref))

    def stop(self) -> None:
        while self._refs:
            release, ref = self._refs.pop()
            release(ref)


class MacPlatform(BasePlatform):
    def __init__(self, clipboard: Any = None, key_delay: float = 0.03):
        super().__init__(clipboard or NSPasteboardClipboard(), key_delay, keys=QuartzKeys(key_delay))

    def make_hotkey(self, spec: str, callback: Callable[[], None]) -> CarbonHotkey:
        return CarbonHotkey(spec, callback)

    def foreground_window(self) -> Hashable:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else None

    def modifiers_down(self) -> bool:
        import Quartz

        flags = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
        mask = (Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskAlternate
                | Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskShift)
        return bool(flags & mask)

    def accessibility_granted(self, prompt: bool = False) -> bool:
        """``prompt`` lets macOS show its "wants to control this computer" dialog."""
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

        return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: prompt}))

    def missing_permission(self) -> str | None:
        # Without it macOS drops our keys silently, which would look like "No text".
        return None if self.accessibility_granted(prompt=True) else PERMISSION_HELP


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def autostart(enable: bool) -> str:
    """A LaunchAgent that runs the app at login."""
    path = _plist_path()
    if not enable:
        path.unlink(missing_ok=True)
        return f"removed {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump({
            "Label": LAUNCH_AGENT_LABEL,
            "ProgramArguments": autostart_command(),
            "RunAtLoad": True,
            "ProcessType": "Interactive",
        }, f)
    return f"wrote {path}"


def autostart_enabled() -> bool:
    return _plist_path().is_file()


def open_path(path: str) -> None:
    subprocess.Popen(["open", path])
