"""Tk UI for Windows and Linux: floating button, right-click menu, result window.

Tk is not thread-safe. Other threads go through ``call_soon`` (fire and
forget) or ``call_in_main`` (blocks until done); both are served by a short
``after`` poll on the main thread.
"""

from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Callable

from . import icons
from .theme import LABELS, SIZES, STATE_ICONS, THEME

log = logging.getLogger(__name__)

POLL_MS = 10

# First installed family wins; Tk falls back to its default font.
FONT_FAMILIES = ("Segoe UI", "SF Pro Text", "Inter", "Noto Sans", "Ubuntu", "Cantarell",
                 "DejaVu Sans")


def ui_scale(widget: tk.Misc) -> float:
    """Pixels per 96-dpi pixel (2.0 on a typical HiDPI screen)."""
    try:
        return max(1.0, widget.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        return 1.0


Rect = tuple[int, int, int, int]  # x, y, width, height


def place_menu(size: tuple[int, int], anchor: Rect, area: Rect, gap: int = 6,
               margin: int = 8) -> tuple[int, int]:
    """Where to put a menu of ``size`` next to the ``anchor`` button.

    It opens away from the nearer screen edges, one of four directions:
    button in the lower half of its monitor -> above the button, upper half ->
    below; right half -> the menu's right edge lines up with the button's and it
    extends left, left half -> left edges line up and it extends right. If that
    side has no room it flips, and the result is always kept inside ``area``.
    """
    w, h = size
    ax, ay, aw, ah = anchor
    x0, y0, x1, y1 = area[0] + margin, area[1] + margin, area[0] + area[2] - margin, area[1] + area[3] - margin
    above, below = ay - gap - h, ay + ah + gap
    room_above, room_below = above >= y0, below + h <= y1
    up = ay + ah / 2 > (area[1] + area[3] / 2)
    if up and not room_above and room_below:
        up = False
    elif not up and not room_below and room_above:
        up = True
    y = above if up else below
    left = ax + aw / 2 > (area[0] + area[2] / 2)  # extend to the left
    x = ax + aw - w if left else ax
    x = max(x0, min(x, x1 - w))
    y = max(y0, min(y, y1 - h))
    return round(x), round(y)


_family_cache: dict[str, str | None] = {}
_photos: dict[tuple, tk.PhotoImage] = {}


def icon_photo(widget: tk.Misc, name: str, size: int, bg: str, fg: str, frame: int = 0) -> tk.PhotoImage:
    """An icon drawn on a solid background colour (cached)."""
    key = (id(widget.tk), name, size, bg, fg, frame)
    photo = _photos.get(key)
    if photo is None:
        photo = tk.PhotoImage(master=widget, width=size, height=size)
        rows = icons.mask(name, size, frame)
        photo.put(" ".join("{" + " ".join(icons.blend(bg, fg, c) for c in row) + "}" for row in rows))
        _photos[key] = photo
    return photo


_glyphs: dict[str, bool] = {}


def display_text(widget: tk.Misc, text: str) -> str:
    """Drop ✓ ✕ … where Tk can't draw them.

    A Tk built without Xft (for example uv's managed Python on Linux) only has
    core X11 fonts, which lack these characters and draw garbage instead.
    """
    if "ok" not in _glyphs:
        try:
            ok = not (widget.tk.call("tk", "windowingsystem") == "x11"
                      and widget.tk.call("::tk::pkgconfig", "get", "fontsystem") == "x11")
        except tk.TclError:
            ok = True
        _glyphs["ok"] = ok
    if _glyphs["ok"]:
        return text
    return text.replace("…", "...").replace("✓ ", "").replace("✕ ", "").replace("✓", "").replace("✕", "")


def ui_font(widget: tk.Misc, size: int, weight: str = "normal") -> tkfont.Font:
    if "family" not in _family_cache:
        installed = {f.lower(): f for f in tkfont.families(widget)}
        _family_cache["family"] = next(
            (installed[f.lower()] for f in FONT_FAMILIES if f.lower() in installed), None)
    f = tkfont.nametofont("TkDefaultFont", root=widget).copy()
    f.configure(size=size, weight=weight)
    if _family_cache["family"]:
        f.configure(family=_family_cache["family"])
    return f


class TkApp:
    """Owns the Tk root (hidden), the main-thread call queue and the clipboard."""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("dictation-polish")
        # Tk prints errors in event handlers to stderr, which goes nowhere in the background.
        self.root.report_callback_exception = lambda *exc: log.error("UI callback failed", exc_info=exc)
        self._main_thread = threading.get_ident()
        self._queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self.root.after(POLL_MS, self._drain)

    def _drain(self) -> None:
        try:
            while True:
                fn = self._queue.get_nowait()
                try:
                    fn()
                except Exception:
                    log.exception("UI callback failed")
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._drain)

    def call_soon(self, fn: Callable[[], None]) -> None:
        if threading.get_ident() == self._main_thread:
            fn()
        else:
            self._queue.put(fn)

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

        self._queue.put(run)
        if not done.wait(timeout):
            raise TimeoutError("UI thread did not respond")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def screen_key(self) -> str:
        """Names the screen layout; the button position is saved per layout."""
        return f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}"

    def mainloop(self) -> None:
        self.root.mainloop()

    def destroy(self) -> None:
        self.root.destroy()

    def quit(self) -> None:
        self.call_soon(self.root.quit)


class TkClipboard:
    """Text clipboard through Tk, always on the UI thread."""

    def __init__(self, app: TkApp):
        self.app = app

    def _get(self) -> str | None:
        for kind in ("UTF8_STRING", "STRING"):
            try:
                return self.app.root.clipboard_get(type=kind)
            except tk.TclError:
                continue
        return None

    def _set(self, text: str) -> None:
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)

    def get_text(self) -> str | None:
        return self.app.call_in_main(self._get)

    def set_text(self, text: str) -> None:
        self.app.call_in_main(lambda: self._set(text))


class FloatingButton:
    """A fixed-width rounded button (icon + short text) that never takes keyboard focus.

    The width is fitted once to the widest of its labels and ``fit_texts`` (the
    controller's short status words), so the button never changes size between
    states; any other text is cut with "…".
    """

    SPIN_MS = 80

    def __init__(
        self,
        app: TkApp,
        on_click: Callable[[], None],
        build_menu: Callable[[Any], None],
        on_moved: Callable[[int, int], None],
        position: tuple[int, int] | None,
        make_focus_free: Callable[[tk.Misc], None],
        round_corners: Callable[[tk.Misc, int], None] | None = None,
        fit_texts: tuple[str, ...] = (),
        monitor_area: Callable[[int, int], Rect | None] | None = None,
        mouse_down: Callable[[], bool] | None = None,
    ):
        self.app = app
        self.mouse_down = mouse_down
        self.monitor_area = monitor_area
        self.on_click = on_click
        self.build_menu = build_menu
        self.on_moved = on_moved
        self.make_focus_free = make_focus_free
        self.round_corners = round_corners
        self._flash_job: str | None = None
        self._spin_job: str | None = None
        self._frame = 0
        self._state = "idle"
        self._text = LABELS["idle"]
        self._hover = False
        self._pressed = False
        self._shaped_size = (0, 0)

        win = self.win = tk.Toplevel(app.root)
        s = self.scale = ui_scale(win)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        self.font = ui_font(win, SIZES["button_font"], "bold")
        self.icon_px = round(SIZES["icon"] * s)
        self.gap = round(7 * s)
        self.padx = round(14 * s)
        widest = max(self.font.measure(display_text(win, t)) for t in (*LABELS.values(), *fit_texts))
        self.width = self.padx * 2 + self.icon_px + self.gap + widest
        self.height = round(SIZES["button_height"] * s)
        c = self.canvas = tk.Canvas(win, width=self.width, height=self.height, bd=0,
                                    highlightthickness=0, cursor="hand2", takefocus=0)
        c.pack()
        self._icon_item = c.create_image(0, self.height // 2, anchor="w")
        self._text_item = c.create_text(0, self.height // 2, anchor="w", font=self.font)
        self._render()

        for w in (win, c):
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<B1-Motion>", self._drag)
            w.bind("<ButtonRelease-1>", self._release)
            w.bind("<ButtonPress-3>", self._menu)
            w.bind("<ButtonPress-2>", self._menu)  # macOS-style right click, harmless elsewhere
        win.bind("<Enter>", lambda e: self._set_hover(True))
        win.bind("<Leave>", lambda e: self._set_hover(False))

        win.update_idletasks()
        x, y = position if position and self._area(*position) else self._default_position()
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.update_idletasks()
        try:
            make_focus_free(win)
        except Exception:
            log.exception("could not make the button focus-free")
        self._reshape()
        self._press_at: tuple[int, int, int, int] | None = None
        self._moved = False

    def _area(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        """The monitor that shows a button at this position; None if none does."""
        return self._monitor(x + self.width // 2, y + self.height // 2)

    def _monitor(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        if self.monitor_area:
            try:
                return self.monitor_area(x, y)
            except Exception:
                log.exception("could not list the monitors")
        return (0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight())

    def _default_position(self) -> tuple[int, int]:
        """Bottom right of the monitor with the pointer: the whole screen's corner may be on none."""
        x, y, w, h = (self._monitor(*self.win.winfo_pointerxy())
                      or (0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight()))
        return x + w - self.width - 40, y + h - self.height - 90

    def _reshape(self) -> None:
        """Cut the rounded corners (the size is fixed, so normally once)."""
        if not self.round_corners:
            return
        self.win.update_idletasks()
        size = (self.win.winfo_reqwidth(), self.win.winfo_reqheight())
        if size == self._shaped_size:
            return
        self._shaped_size = size
        try:
            self.round_corners(self.win, round(SIZES["radius"] * self.scale))
        except Exception:
            log.exception("could not round the button corners")

    # -- painting ---------------------------------------------------------------

    def _fit(self, text: str, room: int) -> str:
        if self.font.measure(text) <= room:
            return text
        while text and self.font.measure(text + "…") > room:
            text = text[:-1]
        return display_text(self.win, text.rstrip() + "…")

    def _render(self) -> None:
        colors = THEME["button"].get(self._state, THEME["button"]["idle"])
        bg = colors["pressed"] if self._pressed else colors["hover"] if self._hover else colors["bg"]
        fg = colors["fg"]
        c = self.canvas
        c.configure(bg=bg)
        self.win.configure(bg=bg)
        icon = STATE_ICONS.get(self._state, "sparkles")
        photo = icon_photo(c, icon, self.icon_px, bg, fg, self._frame if icon == "spinner" else 0)
        room = self.width - 2 * self.padx - self.icon_px - self.gap
        text = self._fit(display_text(self.win, self._text), room)
        group = self.icon_px + self.gap + self.font.measure(text)
        x = (self.width - group) // 2
        c.itemconfigure(self._icon_item, image=photo)
        c.coords(self._icon_item, x, self.height // 2)
        c.itemconfigure(self._text_item, text=text, fill=fg)
        c.coords(self._text_item, x + self.icon_px + self.gap, self.height // 2)

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        if not on:
            self._pressed = False
        self._render()

    def _spin(self) -> None:
        self._frame = (self._frame + 1) % icons.SPINNER_FRAMES
        self._render()
        self._spin_job = self.win.after(self.SPIN_MS, self._spin)

    # -- mouse ------------------------------------------------------------------

    def _press(self, e: tk.Event) -> str:
        self._press_at = (e.x_root, e.y_root, self.win.winfo_x(), self.win.winfo_y())
        self._moved = False
        self._pressed = True
        self._render()
        return "break"

    def _drag(self, e: tk.Event) -> str:
        if not self._press_at:
            return "break"
        x0, y0, wx, wy = self._press_at
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 4:
            self._moved = True
        if self._moved:
            self.win.geometry(f"+{wx + dx}+{wy + dy}")
        return "break"

    def _release(self, e: tk.Event) -> str:
        self._pressed = False
        self._render()
        if self._moved:
            self.on_moved(self.win.winfo_x(), self.win.winfo_y())
        elif self._press_at:
            self.on_click()
        self._press_at = None
        self._moved = False
        return "break"

    def _menu(self, e: tk.Event) -> str:
        # Tk's own menus look dated (Motif style on X11, classic Win32 on Windows), so draw one.
        menu = PopupMenu(self.app.root, self.make_focus_free, self.round_corners, self.mouse_down)
        self.build_menu(menu)
        anchor = (self.win.winfo_rootx(), self.win.winfo_rooty(), self.width, self.height)
        menu.popup(anchor, self._area(*anchor[:2]))
        return "break"

    # -- state (call from any thread) -----------------------------------------

    def set_state(self, state: str, text: str | None = None, flash_ms: int = 0) -> None:
        def apply() -> None:
            for job in (self._flash_job, self._spin_job):
                if job:
                    self.win.after_cancel(job)
            self._flash_job = self._spin_job = None
            self._state = state if state in THEME["button"] else "idle"
            self._text = text or LABELS.get(state, LABELS["idle"])
            self._frame = 0
            self._render()
            if self._state == "busy":
                self._spin_job = self.win.after(self.SPIN_MS, self._spin)
            if flash_ms:
                self._flash_job = self.win.after(flash_ms, lambda: self.set_state("idle"))

        self.app.call_soon(apply)

    def show(self) -> None:
        def apply() -> None:
            if not self._area(self.win.winfo_x(), self.win.winfo_y()):
                self.win.geometry("+{}+{}".format(*self._default_position()))
                self.win.update_idletasks()  # the first lift() drops a move that is still pending
            self.win.deiconify()
            self.win.lift()

        self.app.call_soon(apply)

    def hide(self) -> None:
        self.app.call_soon(self.win.withdraw)


class PopupMenu:
    """A small rounded popup menu drawn with plain Tk widgets (Windows and Linux).

    The controller fills it with ``add_command``, ``add_radiobutton`` and
    ``add_separator``; macOS has a class with the same methods. A disabled
    command without an icon is drawn as a muted line: a section header.

    Like a native menu it closes on a click anywhere outside. On X11 a global
    grab delivers those clicks. Windows has no such grab for clicks in other
    apps, so there ``mouse_down`` (the physical button state) is polled.
    The menu never takes keyboard focus (the text box must keep it), which is
    also why Escape can't close it.
    """

    POLL_MS = 30
    AUTO_CLOSE_MS = 60_000  # never leave a grab behind

    def __init__(self, root: tk.Misc, make_focus_free: Callable[[tk.Misc], None] | None = None,
                 round_corners: Callable[[tk.Misc, int], None] | None = None,
                 mouse_down: Callable[[], bool] | None = None):
        self.root = root
        self.mouse_down = mouse_down
        self.make_focus_free = make_focus_free
        self.round_corners = round_corners
        self.items: list[dict[str, Any]] = []
        self.win: tk.Toplevel | None = None
        self._auto_close: str | None = None
        self._poll_job: str | None = None

    # -- filling ----------------------------------------------------------------

    def add_command(self, label: str, command: Callable[[], None] | None = None,
                    state: str = "normal", icon: str | None = None) -> None:
        self.items.append({"kind": "command", "label": label, "command": command, "icon": icon,
                           "enabled": state != "disabled" and command is not None})

    def add_radiobutton(self, label: str, checked: bool, command: Callable[[], None]) -> None:
        self.items.append({"kind": "radio", "label": label, "command": command, "enabled": True,
                           "checked": checked})

    def add_separator(self) -> None:
        self.items.append({"kind": "separator"})

    # -- showing ------------------------------------------------------------------

    def popup(self, anchor: Rect, area: Rect | None = None, grab: bool = True) -> None:
        """Show the menu next to ``anchor`` (the button), inside ``area`` (its monitor)."""
        t = THEME["menu"]
        s = ui_scale(self.root)
        win = self.win = tk.Toplevel(self.root, bg=t["border"])
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        body = tk.Frame(win, bg=t["bg"], padx=round(4 * s), pady=round(4 * s))
        body.pack(padx=1, pady=1)
        font = ui_font(win, SIZES["menu_font"])
        small = ui_font(win, SIZES["menu_small_font"])
        for item in self.items:
            self._add_row(body, item, t, s, font, small)

        win.update_idletasks()
        size = (win.winfo_reqwidth(), win.winfo_reqheight())
        area = area or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
        x, y = place_menu(size, anchor, area, gap=round(6 * s), margin=round(8 * s))
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.update_idletasks()
        for fn, arg in ((self.make_focus_free, None), (self.round_corners, round(SIZES["radius"] * s))):
            if fn:
                try:
                    fn(win) if arg is None else fn(win, arg)
                except Exception:
                    log.exception("menu window setup failed")
        win.bind("<ButtonPress>", self._press_anywhere)
        if grab:
            try:
                if self.mouse_down:
                    win.grab_set()  # keeps clicks off our own button; the poll sees the rest
                else:
                    win.grab_set_global()
            except tk.TclError:
                log.warning("menu could not grab the pointer; it closes after a choice or a minute")
        if self.mouse_down:
            self._poll_job = win.after(self.POLL_MS, self._poll_mouse, False)
        self._auto_close = win.after(self.AUTO_CLOSE_MS, self.close)

    def _add_row(self, body: tk.Frame, item: dict[str, Any], t: dict[str, str], s: float,
                 font: Any, small: Any) -> None:
        if item["kind"] == "separator":
            tk.Frame(body, bg=t["separator"], height=1).pack(fill="x", padx=round(8 * s),
                                                            pady=round(4 * s))
            return
        enabled = item["enabled"]
        icon = "check" if item.get("checked") else item.get("icon")
        left = round(8 * s)
        pady = round(SIZES["menu_row_pad"] * s)
        if not enabled and item["kind"] == "command" and not icon:
            # A header or an information line: small, muted, no icon column.
            tk.Label(body, text=display_text(body, item["label"]), anchor="w", justify="left",
                     bg=t["bg"], fg=t["muted"], font=small, padx=left, pady=round(pady * 0.6),
                     wraplength=round(280 * s)).pack(fill="x")
            return
        selected = bool(item.get("checked"))
        rest = t["selected"] if selected else t["bg"]
        lit = t["selected_hover"] if selected else t["hover"]
        icon_fg = t["check"] if selected else t["icon"] if enabled else t["muted"]
        px = round(SIZES["icon"] * s)

        row = tk.Frame(body, bg=rest, cursor="hand2" if enabled else "")
        row.pack(fill="x")
        mark = tk.Label(row, bg=rest, bd=0, width=px, height=px)
        text = tk.Label(row, text=display_text(body, item["label"]), anchor="w", bg=rest,
                        fg=t["fg"] if enabled else t["muted"], font=font,
                        padx=round(10 * s), pady=pady)
        mark.pack(side="left", padx=(left, 0))
        text.pack(side="left", fill="x", expand=True, ipadx=round(8 * s))

        def paint(bg: str) -> None:
            for p in (row, mark, text):
                p.configure(bg=bg)
            if icon:
                mark.configure(image=icon_photo(mark, icon, px, bg, icon_fg))
            else:  # an empty cell keeps its size only with some image
                mark.configure(image=icon_photo(mark, "minus", px, bg, bg))

        paint(rest)
        if not enabled:
            return
        for p in (row, mark, text):
            p.bind("<Enter>", lambda e: paint(lit))
            p.bind("<Leave>", lambda e: paint(rest))
            p.bind("<ButtonRelease-1>", lambda e, c=item["command"]: self._choose(c))

    def _press_anywhere(self, e: tk.Event) -> None:
        if not self._inside(e.x_root, e.y_root):
            self.close()

    def _inside(self, x: int, y: int) -> bool:
        win = self.win
        return (win is not None and win.winfo_rootx() <= x < win.winfo_rootx() + win.winfo_width()
                and win.winfo_rooty() <= y < win.winfo_rooty() + win.winfo_height())

    def _poll_mouse(self, armed: bool) -> None:
        """Close on a press outside. ``armed`` once the click that opened the menu is released."""
        win = self.win
        if win is None or self.mouse_down is None:
            return
        down = self.mouse_down()
        if armed and down and not self._inside(*win.winfo_pointerxy()):
            self.close()
            return
        self._poll_job = win.after(self.POLL_MS, self._poll_mouse, armed or not down)

    def _choose(self, command: Callable[[], None] | None) -> None:
        self.close()
        if command:
            try:
                command()
            except Exception:
                log.exception("menu command failed")

    def close(self) -> None:
        win, self.win = self.win, None
        if win is None:
            return
        try:
            for job in (self._auto_close, self._poll_job):
                if job:
                    win.after_cancel(job)
            win.grab_release()
        finally:
            win.destroy()


class ResultWindow:
    """Ordinary window with the polished text; shown when nothing was pasted."""

    def __init__(self, app: TkApp, reason: str, result: str, original: str | None,
                 copy: Callable[[str], None]):
        win = self.win = tk.Toplevel(app.root)
        win.title("dictation-polish: not pasted")
        win.attributes("-topmost", True)
        win.minsize(420, 220)

        tk.Label(win, text=f"Not pasted: {reason}", anchor="w", justify="left",
                 wraplength=520, padx=10, pady=8).pack(fill="x")
        frame = tk.Frame(win)
        frame.pack(fill="both", expand=True, padx=10)
        text = tk.Text(frame, wrap="word", height=12, width=64, undo=False)
        scroll = tk.Scrollbar(frame, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", result)
        text.configure(state="disabled")

        buttons = tk.Frame(win, pady=8)
        buttons.pack(fill="x", padx=10)

        def do_copy(value: str) -> None:
            copy(value)
            win.destroy()

        tk.Button(buttons, text="Copy", width=10, command=lambda: do_copy(result)).pack(side="left")
        if original is not None:
            tk.Button(buttons, text="Copy original", width=12,
                      command=lambda: do_copy(original)).pack(side="left", padx=6)
        tk.Button(buttons, text="Close", width=10, command=win.destroy).pack(side="right")
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        x = (win.winfo_screenwidth() - w) // 2
        y = (win.winfo_screenheight() - h) // 3
        win.geometry(f"+{x}+{y}")
        win.lift()
        win.focus_force()
