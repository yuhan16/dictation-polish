"""macOS prototype: a non-activating NSPanel button that leaves the text box focused.

Needs pyobjc:  pip install pyobjc-framework-Cocoa   (or: uv run --with pyobjc-framework-Cocoa ...)
Run:           python scripts/proto_focus_free_macos.py

1. Click into a text box in another app (Notes, ChatGPT, Codex).
2. Click the floating "Click me" panel.
3. The panel shows the frontmost app after the click. If it names the other
   app and you can keep typing there without clicking it again, it works.
Quit with Ctrl+C in the terminal.
"""

import os
import sys

if sys.platform != "darwin":
    sys.exit("macOS only")

import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSButton,
    NSColor, NSFloatingWindowLevel, NSMakeRect, NSPanel, NSScreen, NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowStyleMaskNonactivatingPanel, NSWindowStyleMaskBorderless, NSWorkspace,
)
from Foundation import NSObject  # noqa: E402
from PyObjCTools import AppHelper  # noqa: E402


class Handler(NSObject):
    button = objc.ivar()

    def clicked_(self, sender):
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        name = app.localizedName() if app else "?"
        ours = app is not None and app.processIdentifier() == os.getpid()
        sender.setTitle_(("FAIL: took focus" if ours else f"OK: {name}")[:40])
        print("frontmost after click:", name)


class Panel(NSPanel):
    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


def main():
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon
    frame = NSScreen.mainScreen().visibleFrame()
    w, h = 220, 36
    rect = NSMakeRect(frame.origin.x + frame.size.width - w - 40, frame.origin.y + 60, w, h)
    panel = Panel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False)
    panel.setLevel_(NSFloatingWindowLevel)
    panel.setHidesOnDeactivate_(False)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces)
    panel.setBackgroundColor_(NSColor.clearColor())
    button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    button.setTitle_("Click me")
    button.setBezelStyle_(1)
    handler = Handler.alloc().init()
    button.setTarget_(handler)
    button.setAction_("clicked:")
    panel.contentView().addSubview_(button)
    panel.orderFrontRegardless()
    print("Panel shown. Ctrl+C to quit.")
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()
