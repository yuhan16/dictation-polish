"""macOS UI in AppKit: floating button, native menu, result window.

Same classes and methods as ``tk_ui``, so ``app`` and ``controller`` don't care
which one runs. Tk can't make a window whose clicks leave the other app active;
a non-activating NSPanel can.

Not testable on the Linux dev machine: see docs/manual-test.md.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from AppKit import (
    NSAlert, NSApplication, NSApplicationActivateIgnoringOtherApps,
    NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSBezierPath, NSColor, NSEvent,
    NSEventModifierFlagControl, NSEventTypeApplicationDefined, NSFloatingWindowLevel, NSFont,
    NSFontAttributeName, NSForegroundColorAttributeName, NSLineCapStyleRound, NSLineJoinStyleRound,
    NSMenu, NSMenuItem, NSPanel, NSScreen, NSScrollView, NSTextView, NSTrackingActiveAlways,
    NSTrackingArea, NSTrackingInVisibleRect, NSTrackingMouseEnteredAndExited, NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel, NSWorkspace,
)
from Foundation import NSMakePoint, NSMakeRect, NSObject, NSString
from PyObjCTools import AppHelper

from ..platform.macos import NSPasteboardClipboard
from . import icons
from .theme import LABELS, SIZES, STATE_ICONS, THEME

log = logging.getLogger(__name__)

BUTTON_FONT_PT = 14  # AppKit points are px at 1x, unlike the Tk points in SIZES


def ns_color(hex_color: str) -> Any:
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1.0)


class MacApp:
    """Owns the NSApplication and the calls into the main thread."""

    def __init__(self) -> None:
        self._main_thread = threading.get_ident()
        self.quitting = False
        self.ns = NSApplication.sharedApplication()
        self.ns.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon

    def call_soon(self, fn: Callable[[], Any]) -> None:
        def run() -> None:
            try:
                fn()
            except Exception:
                log.exception("UI callback failed")

        if threading.get_ident() == self._main_thread:
            run()
        else:
            AppHelper.callAfter(run)

    def call_in_main(self, fn: Callable[[], Any], timeout: float = 5.0) -> Any:
        if threading.get_ident() == self._main_thread:
            return fn()
        box: dict[str, Any] = {}
        done = threading.Event()

        def run() -> None:
            try:
                box["value"] = fn()
            except BaseException as e:
                box["error"] = e
            finally:
                done.set()

        AppHelper.callAfter(run)
        if not done.wait(timeout):
            raise TimeoutError("UI thread did not respond")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def screen_key(self) -> str:
        """Names the screen layout; the button position is saved per layout."""
        size = NSScreen.screens()[0].frame().size
        return f"{int(size.width)}x{int(size.height)}"

    def mainloop(self) -> None:
        self._heartbeat()
        self.ns.run()

    def _heartbeat(self) -> None:
        # Python only handles Ctrl+C / SIGTERM while Python code runs; Cocoa's loop alone never would.
        AppHelper.callLater(0.5, self._heartbeat)

    def quit(self) -> None:
        def stop() -> None:
            self.quitting = True
            self.ns.stop_(None)
            # stop_ takes effect after the next event, so send one. (terminate_ would
            # exit the process without running our cleanup.)
            event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                NSEventTypeApplicationDefined, NSMakePoint(0, 0), 0, 0, 0, None, 0, 0, 0)
            self.ns.postEvent_atStart_(event, True)

        self.call_soon(stop)

    def destroy(self) -> None:
        pass


class MacClipboard:
    """Text clipboard, always on the UI thread."""

    def __init__(self, app: MacApp):
        self.app = app
        self._pb = NSPasteboardClipboard()

    def get_text(self) -> str | None:
        return self.app.call_in_main(self._pb.get_text)

    def set_text(self, text: str) -> None:
        self.app.call_in_main(lambda: self._pb.set_text(text))


class DictationPolishPanel(NSPanel):
    """Never takes the keyboard, so the text box keeps it."""

    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


class DictationPolishButtonView(NSView):
    """Forwards drawing and mouse events to its ``owner`` (a FloatingButton)."""

    owner = None

    def isFlipped(self):  # y grows downwards, like the icon grid
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def drawRect_(self, rect):
        if self.owner is not None:
            self.owner.draw()

    def mouseEntered_(self, event):
        self.owner.set_hover(True)

    def mouseExited_(self, event):
        self.owner.set_hover(False)

    def mouseDown_(self, event):
        if event.modifierFlags() & NSEventModifierFlagControl:  # Ctrl+click = right click
            self.owner.open_menu()
        else:
            self.owner.press()

    def mouseDragged_(self, event):
        self.owner.drag()

    def mouseUp_(self, event):
        self.owner.release()

    def rightMouseDown_(self, event):
        self.owner.open_menu()


class FloatingButton:
    """A fixed-width rounded button (icon + short text) that never takes keyboard focus.

    ``make_focus_free``, ``round_corners``, ``monitor_area`` and ``mouse_down`` are for the
    Tk version; the panel and the native menu handle those things themselves.
    """

    SPIN_S = 0.08

    def __init__(
        self,
        app: MacApp,
        on_click: Callable[[], None],
        build_menu: Callable[[Any], None],
        on_moved: Callable[[int, int], None],
        position: tuple[int, int] | None,
        make_focus_free: Any = None,
        round_corners: Any = None,
        fit_texts: tuple[str, ...] = (),
        monitor_area: Any = None,
        mouse_down: Any = None,
    ):
        self.app = app
        self.on_click = on_click
        self.build_menu = build_menu
        self.on_moved = on_moved
        self._state = "idle"
        self._text = LABELS["idle"]
        self._generation = 0  # a new state cancels the older state's timers
        self._frame = 0
        self._hover = self._pressed = self._moved = False
        self._press_at: tuple[float, float, float, float] | None = None
        self._text_attrs = {
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(BUTTON_FONT_PT),
            NSForegroundColorAttributeName: NSColor.whiteColor(),
        }
        self.icon_px, self.gap, self.padx = SIZES["icon"], 7, 14
        widest = max(self._measure(t)[0] for t in (*LABELS.values(), *fit_texts))
        self.width = round(self.padx * 2 + self.icon_px + self.gap + widest + 1)
        self.height = SIZES["button_height"]

        x, y = position if position and self._on_screen(*position) else self._default_position()
        panel = self.panel = DictationPolishPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, self.width, self.height),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        panel.setReleasedWhenClosed_(False)
        panel.setLevel_(NSFloatingWindowLevel)
        panel.setHidesOnDeactivate_(False)
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | NSWindowCollectionBehaviorFullScreenAuxiliary)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        view = self.view = DictationPolishButtonView.alloc().initWithFrame_(
            NSMakeRect(0, 0, self.width, self.height))
        view.owner = self
        view.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            view.bounds(),
            NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
            view, None))
        panel.setContentView_(view)
        panel.orderFrontRegardless()

    # -- geometry (screen coordinates; y grows upwards) -------------------------

    def _default_position(self) -> tuple[int, int]:
        area = NSScreen.screens()[0].visibleFrame()
        return (round(area.origin.x + area.size.width - self.width - 40), round(area.origin.y + 60))

    def _on_screen(self, x: float, y: float) -> bool:
        cx, cy = x + self.width / 2, y + self.height / 2
        for screen in NSScreen.screens():
            f = screen.frame()
            if (f.origin.x <= cx < f.origin.x + f.size.width
                    and f.origin.y <= cy < f.origin.y + f.size.height):
                return True
        return False

    # -- painting -----------------------------------------------------------------

    def _measure(self, text: str) -> tuple[float, float]:
        size = NSString.stringWithString_(text).sizeWithAttributes_(self._text_attrs)
        return size.width, size.height

    def _fit(self, text: str, room: float) -> str:
        if self._measure(text)[0] <= room:
            return text
        while text and self._measure(text + "…")[0] > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def draw(self) -> None:
        colors = THEME["button"][self._state]
        bg = colors["pressed"] if self._pressed else colors["hover"] if self._hover else colors["bg"]
        radius = SIZES["radius"]
        ns_color(bg).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, self.width, self.height), radius, radius).fill()
        text = self._fit(self._text, self.width - 2 * self.padx - self.icon_px - self.gap)
        text_w, text_h = self._measure(text)
        x = (self.width - (self.icon_px + self.gap + text_w)) / 2
        self._draw_icon(STATE_ICONS[self._state], x, (self.height - self.icon_px) / 2)
        NSString.stringWithString_(text).drawAtPoint_withAttributes_(
            NSMakePoint(x + self.icon_px + self.gap, (self.height - text_h) / 2), self._text_attrs)

    def _draw_icon(self, name: str, left: float, top: float) -> None:
        k = self.icon_px / 24.0
        NSColor.whiteColor().set()
        for kind, points in icons.shapes(name, self._frame if name == "spinner" else 0):
            path = NSBezierPath.bezierPath()
            for i, (px, py) in enumerate(points):
                point = NSMakePoint(left + px * k, top + py * k)
                if i == 0:
                    path.moveToPoint_(point)
                else:
                    path.lineToPoint_(point)
            if kind == "fill":
                path.closePath()
                path.fill()
            else:
                path.setLineWidth_(2 * k)
                path.setLineCapStyle_(NSLineCapStyleRound)
                path.setLineJoinStyle_(NSLineJoinStyleRound)
                path.stroke()

    def _redraw(self) -> None:
        self.view.setNeedsDisplay_(True)

    # -- mouse --------------------------------------------------------------------

    def set_hover(self, on: bool) -> None:
        self._hover = on
        self._redraw()

    def press(self) -> None:
        mouse, origin = NSEvent.mouseLocation(), self.panel.frame().origin
        self._press_at = (mouse.x, mouse.y, origin.x, origin.y)
        self._moved = False
        self._pressed = True
        self._redraw()

    def drag(self) -> None:
        if not self._press_at:
            return
        mouse = NSEvent.mouseLocation()
        x0, y0, wx, wy = self._press_at
        dx, dy = mouse.x - x0, mouse.y - y0
        if abs(dx) + abs(dy) > 4:
            self._moved = True
        if self._moved:
            self.panel.setFrameOrigin_(NSMakePoint(wx + dx, wy + dy))

    def release(self) -> None:
        pressed, self._press_at = self._press_at, None
        self._pressed = False
        self._redraw()
        if not pressed:
            return
        if self._moved:
            origin = self.panel.frame().origin
            self.on_moved(round(origin.x), round(origin.y))
        else:
            self.on_click()

    def open_menu(self) -> None:
        self._press_at = None
        menu = PopupMenu()
        self.build_menu(menu)
        menu.popup(self.view, self.panel)

    # -- state (call from any thread) -------------------------------------------

    def set_state(self, state: str, text: str | None = None, flash_ms: int = 0) -> None:
        def apply() -> None:
            self._generation += 1
            generation = self._generation
            self._state = state if state in THEME["button"] else "idle"
            self._text = text or LABELS.get(state, LABELS["idle"])
            self._frame = 0
            self._redraw()
            if self._state == "busy":
                AppHelper.callLater(self.SPIN_S, self._spin, generation)
            if flash_ms:
                AppHelper.callLater(flash_ms / 1000, self._end_flash, generation)

        self.app.call_soon(apply)

    def _spin(self, generation: int) -> None:
        if generation == self._generation:
            self._frame = (self._frame + 1) % icons.SPINNER_FRAMES
            self._redraw()
            AppHelper.callLater(self.SPIN_S, self._spin, generation)

    def _end_flash(self, generation: int) -> None:
        if generation == self._generation:
            self.set_state("idle")

    def show(self) -> None:
        self.app.call_soon(self.panel.orderFrontRegardless)

    def hide(self) -> None:
        self.app.call_soon(lambda: self.panel.orderOut_(None))


class DictationPolishMenuTarget(NSObject):
    """Receives the clicks of one menu's items; ``commands`` is indexed by the item's tag."""

    commands = None

    def choose_(self, sender):
        try:
            self.commands[sender.tag()]()
        except Exception:
            log.exception("menu command failed")


class PopupMenu:
    """The native menu, filled with the same calls as ``tk_ui.PopupMenu``."""

    def __init__(self) -> None:
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.target = DictationPolishMenuTarget.alloc().init()
        self.target.commands = []

    def _add(self, label: str, command: Callable[[], None] | None, enabled: bool) -> Any:
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            label, "choose:" if command else None, "")
        if command:
            item.setTarget_(self.target)
            item.setTag_(len(self.target.commands))
            self.target.commands.append(command)
        item.setEnabled_(enabled)
        self.menu.addItem_(item)
        return item

    def add_command(self, label: str, command: Callable[[], None] | None = None,
                    state: str = "normal", icon: str | None = None) -> None:
        self._add(label, command, state != "disabled" and command is not None)

    def add_radiobutton(self, label: str, checked: bool, command: Callable[[], None]) -> None:
        self._add(label, command, True).setState_(1 if checked else 0)

    def add_separator(self) -> None:
        self.menu.addItem_(NSMenuItem.separatorItem())

    def popup(self, view: Any, panel: Any) -> None:
        """Above the button when it sits in the lower half of its screen, else below.

        macOS itself keeps the menu on the screen. Returns when the menu closes.
        """
        frame = panel.frame()
        screen = (panel.screen() or NSScreen.screens()[0]).visibleFrame()
        low = frame.origin.y + frame.size.height / 2 < screen.origin.y + screen.size.height / 2
        # The view is flipped: 0 is the button's top edge, and the point is the menu's top left.
        y = -6 - self.menu.size().height if low else frame.size.height + 6
        self.menu.popUpMenuPositioningItem_atLocation_inView_(None, NSMakePoint(0, y), view)


class ResultWindow:
    """The polished text in an alert; shown when nothing was pasted. Returns when it is closed."""

    def __init__(self, app: MacApp, reason: str, result: str, original: str | None,
                 copy: Callable[[str], None]):
        previous = NSWorkspace.sharedWorkspace().frontmostApplication()
        rect = NSMakeRect(0, 0, 460, 220)
        scroll = NSScrollView.alloc().initWithFrame_(rect)
        scroll.setHasVerticalScroller_(True)
        text = NSTextView.alloc().initWithFrame_(rect)
        text.setFont_(NSFont.systemFontOfSize_(13))
        text.setString_(result)
        text.setEditable_(False)
        scroll.setDocumentView_(text)

        alert = NSAlert.alloc().init()
        alert.setMessageText_("Not pasted")
        alert.setInformativeText_(reason)
        alert.setAccessoryView_(scroll)
        choices: list[str | None] = [result]
        alert.addButtonWithTitle_("Copy")
        if original is not None:
            alert.addButtonWithTitle_("Copy original")
            choices.append(original)
        alert.addButtonWithTitle_("Close").setKeyEquivalent_("\x1b")
        choices.append(None)
        alert.window().setLevel_(NSFloatingWindowLevel)
        app.ns.activateIgnoringOtherApps_(True)
        index = alert.runModal() - 1000  # NSAlertFirstButtonReturn
        if app.quitting:  # stop_ only ended this alert's own event loop
            app.quit()
            return
        chosen = choices[index] if 0 <= index < len(choices) else None
        if chosen is not None:
            copy(chosen)
        if previous is not None:  # back to the app the user was in
            previous.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
