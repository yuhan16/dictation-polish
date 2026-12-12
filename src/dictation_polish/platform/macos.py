"""macOS platform (pyobjc). Milestone M5: written ahead, not yet run on a Mac.

The clipboard is ``NSPasteboard`` (no Tk on macOS). Sending keys needs the
Accessibility permission; the hotkey listener needs Input Monitoring.
"""

from __future__ import annotations

import plistlib
from pathlib import Path
from typing import Any, Hashable

from .base import BasePlatform, autostart_command

LAUNCH_AGENT_LABEL = "com.github.dictation-polish"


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


class MacPlatform(BasePlatform):
    def __init__(self, clipboard: Any = None, key_delay: float = 0.03):
        super().__init__(clipboard or NSPasteboardClipboard(), key_delay)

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

    def accessibility_granted(self) -> bool:
        import Quartz

        try:
            return bool(Quartz.AXIsProcessTrusted())
        except AttributeError:
            from ApplicationServices import AXIsProcessTrusted  # type: ignore

            return bool(AXIsProcessTrusted())

    def input_monitoring_granted(self) -> bool | None:
        import Quartz

        fn = getattr(Quartz, "CGPreflightListenEventAccess", None)
        return bool(fn()) if fn else None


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
