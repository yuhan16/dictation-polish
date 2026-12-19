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

from .base import BasePlatform, autostart_command, parse_hotkey

log = logging.getLogger(__name__)

LAUNCH_AGENT_LABEL = "com.github.dictation-polish"

# Virtual key codes are positions on the keyboard, named here by the US layout.
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31,
    "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "insert": 114, "home": 115,
    "page_up": 116, "delete": 117, "end": 119, "page_down": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98,
    "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}

MODIFIER_KEYCODES = {"cmd": (55, 54), "alt": (58, 61), "ctrl": (59, 62), "shift": (56, 60)}  # left, right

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


def _translate_layout() -> dict[str, int]:
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, u16, u32 = ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint32
    carbon.TISCopyCurrentKeyboardLayoutInputSource.argtypes = []
    carbon.TISCopyCurrentKeyboardLayoutInputSource.restype = ptr
    carbon.TISGetInputSourceProperty.argtypes = [ptr, ptr]
    carbon.TISGetInputSourceProperty.restype = ptr
    carbon.LMGetKbdType.argtypes = []
    carbon.LMGetKbdType.restype = ctypes.c_uint8
    carbon.UCKeyTranslate.argtypes = [ptr, u16, u16, u32, u32, u32, ctypes.POINTER(u32), ctypes.c_ulong,
                                      ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(u16)]
    carbon.UCKeyTranslate.restype = ctypes.c_int32
    cf.CFDataGetBytePtr.argtypes = [ptr]
    cf.CFDataGetBytePtr.restype = ptr
    cf.CFRelease.argtypes = [ptr]
    source = carbon.TISCopyCurrentKeyboardLayoutInputSource()
    if not source:
        return {}
    codes: dict[str, int] = {}
    try:
        data = carbon.TISGetInputSourceProperty(source, ptr.in_dll(carbon, "kTISPropertyUnicodeKeyLayoutData"))
        if not data:
            return {}
        layout, kind = cf.CFDataGetBytePtr(data), carbon.LMGetKbdType()
        for code in range(51):  # the letter and digit block
            dead, length, chars = u32(0), ctypes.c_ulong(0), (u16 * 4)()
            # 3: the character shown on the key; 1: with Cmd held; 1: no dead keys
            status = carbon.UCKeyTranslate(layout, code, 3, 1, kind, 1, ctypes.byref(dead), 4,
                                           ctypes.byref(length), chars)
            if status == 0 and length.value == 1:
                char = chr(chars[0]).lower()
                if char.isascii() and char.isalnum():
                    codes.setdefault(char, code)
    finally:
        cf.CFRelease(source)
    return codes


def layout_keycodes() -> dict[str, int]:
    """KEYCODES for the keyboard layout in use. Only on the main thread.

    With US positions, Cmd+A would be Cmd+Q on a French keyboard, and quit the app in front.
    """
    try:
        return KEYCODES | _translate_layout()
    except Exception:
        log.exception("could not read the keyboard layout; using US key positions")
        return KEYCODES


class QuartzKeys:
    """Cmd+<key> as Quartz events. ``keycodes`` is asked every time: the layout can change."""

    def __init__(self, key_delay: float, keycodes: Callable[[], dict[str, int]]):
        self._delay = key_delay
        self._keycodes = keycodes
        self._lock = threading.Lock()

    def combo(self, char: str) -> None:
        import Quartz

        code, cmd = self._keycodes()[char], MODIFIER_KEYCODES["cmd"][0]
        held = Quartz.kCGEventFlagMaskCommand
        with self._lock:
            # Press and release Cmd too, like a keyboard: with only the letter marked "Cmd is
            # down", macOS goes on reporting Cmd as held afterwards.
            for keycode, down, flags in ((cmd, True, held), (code, True, held), (code, False, held), (cmd, False, 0)):
                event = Quartz.CGEventCreateKeyboardEvent(None, keycode, down)
                Quartz.CGEventSetFlags(event, flags)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
                time.sleep(self._delay)


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


_CARBON_MODS = {"cmd": 0x0100, "shift": 0x0200, "alt": 0x0800, "ctrl": 0x1000}
_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_EVENT_HOTKEY_PRESSED = 5


def carbon_hotkey(spec: str, keycodes: dict[str, int]) -> tuple[int, int]:
    """``"<cmd>+<alt>+j"`` -> (key code, Carbon modifier mask)."""
    mods, main = parse_hotkey(spec)
    if main not in keycodes:
        raise ValueError(f"hotkey {spec!r}: key {main!r} is not supported on macOS")
    return keycodes[main], sum(_CARBON_MODS[m] for m in mods)


class CarbonHotkey:
    """A system-wide hotkey. Create and start it on the main thread; the callback runs there too."""

    def __init__(self, spec: str, callback: Callable[[], None]):
        self.keycode, self.mods = carbon_hotkey(spec, layout_keycodes())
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
    def __init__(self, clipboard: Any = None, key_delay: float = 0.03,
                 call_in_main: Callable[[Callable[[], Any]], Any] = lambda fn: fn()):
        super().__init__(clipboard or NSPasteboardClipboard(),
                         QuartzKeys(key_delay, lambda: call_in_main(layout_keycodes)))

    def make_hotkey(self, spec: str, callback: Callable[[], None]) -> CarbonHotkey:
        return CarbonHotkey(spec, callback)

    def foreground_window(self) -> Hashable:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else None

    def held_modifiers(self) -> set[str]:
        import Quartz

        # The keys themselves, not CGEventSourceFlagsState: those flags also remember events we sent.
        return {name for name, codes in MODIFIER_KEYCODES.items()
                if any(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, c) for c in codes)}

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
