"""The settings window: API keys, models and general options in one window with a sidebar.

It runs as its own process (``dictation-polish settings``) in Tk on every OS.
Only the floating button needs AppKit on macOS, and Tk can't share a process
with that. All changes go through ``settings.py``; a running app is told to
reload after each one.
"""

from __future__ import annotations

import logging
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from typing import Any, Callable

from .. import config as cfgmod, instance, settings
from ..platform import os_module
from ..settings import PROVIDERS, SettingsError
from .theme import THEME
from .tk_ui import TkApp, display_text, icon_photo, ui_font, ui_scale

log = logging.getLogger(__name__)

C = {
    "bg": "#ffffff", "side": "#f8fafc", "fg": "#1f2937", "muted": "#6b7280", "line": "#e5e7eb",
    "field": "#ffffff", "field_line": "#cbd5e1", "focus": "#15803d",
    "ok": "#15803d", "bad": "#b91c1c", "warn": "#b45309", "link": "#1d4ed8",
}
BUTTONS = {  # bg, hover, text
    "primary": (THEME["button"]["idle"]["bg"], THEME["button"]["idle"]["hover"], "#ffffff"),
    "plain": ("#f1f5f9", "#e2e8f0", "#1f2937"),
    "danger": ("#fee2e2", "#fecaca", "#991b1b"),
}
SECTIONS = ("API keys", "Models", "General")
WIDTH, HEIGHT = 720, 500  # px at 96 dpi


def _raise_file() -> Path:
    """Touched by a second ``settings`` command to bring the open window to the front."""
    return cfgmod.config_dir() / "settings.raise"


class SettingsWindow:
    def __init__(self, app: TkApp):
        self.app = app
        self.cfg: cfgmod.Config  # read again by every render()
        self.section = SECTIONS[0]
        self.replacing: str | None = None  # provider whose key is being replaced
        self.confirming: str | None = None  # provider whose Remove was clicked once
        self.busy: set[str] = set()  # providers with a test running
        self.failed: set[str] = set()  # providers whose new key failed its test
        self.drafts: dict[str, str] = {}  # box -> text typed there; drawing the page again must not lose it
        self.entries: dict[str, tk.Entry] = {}  # the boxes on the page
        self.notes: dict[str, tuple[str, str]] = {}  # where -> (kind, text)

        win = self.win = tk.Toplevel(app.root, bg=C["bg"])
        win.title("dictation-polish settings")
        s = self.s = ui_scale(win)
        win.geometry(f"{round(WIDTH * s)}x{round(HEIGHT * s)}")
        win.minsize(round(560 * s), round(360 * s))
        win.protocol("WM_DELETE_WINDOW", app.quit)
        win.bind("<Escape>", lambda e: app.quit())
        self.f_title = ui_font(win, 15, "bold")
        self.f_head = ui_font(win, 11, "bold")
        self.f = ui_font(win, 11)
        self.f_small = ui_font(win, 10)

        self.side = tk.Frame(win, bg=C["side"], padx=self.px(10), pady=self.px(16))
        self.side.pack(side="left", fill="y")
        tk.Frame(win, bg=C["line"], width=1).pack(side="left", fill="y")
        self.canvas = tk.Canvas(win, bg=C["bg"], highlightthickness=0, bd=0)
        self.scroll = tk.Scrollbar(win, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=C["bg"], padx=self.px(28), pady=self.px(22))
        self._body_id = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", lambda e: self._fit())
        self.body.bind("<Configure>", lambda e: self._fit())
        for event, step in (("<Button-4>", -1), ("<Button-5>", 1)):  # X11 before Tk 8.7
            win.bind(event, lambda e, n=step: self._scroll(n))
        win.bind("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        self.render()

    def px(self, n: float) -> int:
        return round(n * self.s)

    def _fit(self) -> None:
        self.canvas.itemconfigure(self._body_id, width=self.canvas.winfo_width())
        self.canvas.configure(scrollregion=(0, 0, 0, self.body.winfo_reqheight()))
        needed = self.body.winfo_reqheight() > self.canvas.winfo_height()
        if needed and not self.scroll.winfo_ismapped():
            self.scroll.pack(side="right", fill="y", before=self.canvas)
        elif not needed and self.scroll.winfo_ismapped():
            self.scroll.pack_forget()

    def _scroll(self, step: int) -> None:
        if self.scroll.winfo_ismapped():
            self.canvas.yview_scroll(step, "units")

    # -- small widgets --------------------------------------------------------------

    def label(self, parent: tk.Misc, text: str, color: str = "fg", font: Any = None, **kw: Any) -> tk.Label:
        return tk.Label(parent, text=display_text(parent, text), bg=kw.pop("bg", parent["bg"]), fg=C[color],
                        font=font or self.f, anchor="w", justify="left", bd=0, **kw)

    def button(self, parent: tk.Misc, text: str, action: Callable[[], None], kind: str = "plain",
               enabled: bool = True) -> tk.Label:
        """A flat button. A Label, because macOS ignores the colors of real Tk buttons."""
        bg, hover, fg = BUTTONS[kind]
        b = tk.Label(parent, text=display_text(parent, text), bg=bg, fg=fg if enabled else "#94a3b8",
                     font=self.f_small, padx=self.px(12), pady=self.px(5), bd=0,
                     highlightthickness=self.px(1.5), highlightbackground=parent["bg"], highlightcolor=C["focus"])
        if enabled:
            b.configure(cursor="hand2", takefocus=1)
            b.bind("<Enter>", lambda e: b.configure(bg=hover))
            b.bind("<Leave>", lambda e: b.configure(bg=bg))
            for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
                b.bind(event, lambda e: action())
        return b

    def link(self, parent: tk.Misc, text: str, action: Callable[[], None]) -> tk.Label:
        w = self.label(parent, text, "link", self.f_small, cursor="hand2", takefocus=1)
        for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
            w.bind(event, lambda e: action())
        return w

    def entry(self, parent: tk.Misc, box: str, hint: str, on_enter: Callable[[], None], secret: bool = False,
              text: str = "") -> tk.Entry:
        """A text box. ``box`` names it: what is typed there survives a ``render``."""
        text = self.drafts.get(box, text)
        e = tk.Entry(parent, font=self.f, show="*" if secret else "", bg=C["field"], fg=C["fg"], relief="flat",
                     insertbackground=C["fg"], highlightthickness=self.px(1), highlightbackground=C["field_line"],
                     highlightcolor=C["focus"], bd=self.px(5))
        ghost = self.label(e, hint, "muted", bg=C["field"], cursor="xterm")
        ghost.bind("<Button-1>", lambda ev: e.focus_set())

        def update(*changed: Any) -> None:
            if changed:
                self.drafts[box] = e.get()
            if e.get():
                ghost.place_forget()
            else:
                ghost.place(x=self.px(4), rely=0.5, anchor="w")

        var = tk.StringVar(e, value=text)
        e.configure(textvariable=var)
        e.var = var  # type: ignore[attr-defined]  # keeps the variable alive
        var.trace_add("write", update)
        update()
        e.bind("<Return>", lambda ev: on_enter())
        self.entries[box] = e
        return e

    def icon(self, parent: tk.Misc, name: str, color: str) -> tk.Label:
        size = self.px(16)
        return tk.Label(parent, image=icon_photo(parent, name, size, parent["bg"], color), bg=parent["bg"], bd=0)

    def row(self, parent: tk.Misc, top: float = 6) -> tk.Frame:
        f = tk.Frame(parent, bg=parent["bg"])
        f.pack(fill="x", pady=(self.px(top), 0))
        return f

    def note(self, where: str, parent: tk.Misc) -> None:
        if where in self.notes:
            kind, text = self.notes[where]
            self.label(self.row(parent), text, kind, self.f_small, wraplength=self.px(440)).pack(side="left")

    # -- drawing ------------------------------------------------------------------------

    def render(self) -> None:
        """Draw the page from the files as they are now: the menu and the CLI change them too."""
        typing_in = next((box for box, e in self.entries.items() if e.winfo_exists() and e == self.win.focus_get()), "")
        self.entries.clear()
        for w in (*self.side.winfo_children(), *self.body.winfo_children()):
            w.destroy()
        for name in SECTIONS:
            on = name == self.section
            bg = "#dcfce7" if on else C["side"]
            item = tk.Label(self.side, text=name, font=self.f_head if on else self.f, bg=bg, fg=C["fg"], anchor="w",
                            padx=self.px(12), pady=self.px(7), width=12, cursor="hand2", takefocus=1,
                            highlightthickness=self.px(1.5), highlightbackground=C["side"], highlightcolor=C["focus"])
            item.pack(fill="x", pady=self.px(1))
            for event in ("<Button-1>", "<Return>", "<space>"):
                item.bind(event, lambda e, n=name: self.go(n))
        self.label(self.body, self.section, font=self.f_title).pack(fill="x")
        try:
            self.cfg = cfgmod.load()
            {"API keys": self.draw_keys, "Models": self.draw_models, "General": self.draw_general}[self.section]()
        except cfgmod.ConfigError as e:
            self.draw_problem(str(e))
        if typing_in in self.entries:
            self.entries[typing_in].focus_set()
            self.entries[typing_in].icursor("end")

    def draw_problem(self, text: str) -> None:
        log.error("%s", text)
        self.label(self.row(self.body, 14), "The settings can't be read. Please fix the file, then try again.").pack(
            side="left")
        self.label(self.row(self.body), text, "bad", self.f_small, wraplength=self.px(460)).pack(side="left")
        r = self.row(self.body, 10)
        self.button(r, "Try again", self.render, "primary").pack(side="left")
        self.button(r, "Open config folder", lambda: os_module().open_path(str(cfgmod.config_dir()))).pack(
            side="left", padx=self.px(6))

    def go(self, section: str) -> None:
        self.section = section
        self.notes.clear()
        self.failed.clear()
        self.drafts.clear()
        self.replacing = self.confirming = None
        self.canvas.yview_moveto(0)
        self.render()

    def card(self, title: str) -> tuple[tk.Frame, tk.Frame]:
        """A provider's block: returns (the block, its title row)."""
        tk.Frame(self.body, bg=C["line"], height=1).pack(fill="x", pady=(self.px(16), self.px(6)))
        block = tk.Frame(self.body, bg=C["bg"])
        block.pack(fill="x")
        head = self.row(block)
        self.label(head, title, font=self.f_head).pack(side="left")
        return block, head

    # -- API keys --------------------------------------------------------------------------

    def draw_keys(self) -> None:
        if not any(settings.key_info(self.cfg, n) for n in PROVIDERS):
            text = "Welcome! Add an API key from one of these services to start polishing."
        else:
            text = "Keys are stored on this computer and sent only to their own service."
        self.label(self.row(self.body), text, "muted", self.f_small, wraplength=self.px(460)).pack(side="left")
        for name in PROVIDERS:
            self.draw_key(name)

    def draw_key(self, name: str) -> None:
        p, info = PROVIDERS[name], settings.key_info(self.cfg, name)
        block, head = self.card(p.title)
        busy = name in self.busy
        if busy:
            icon, color, status = "minus", "muted", "Testing…"
        elif info:
            icon, color, status = "check", "ok", f"Key saved  {info.hint}"
            if info.source == "environment":
                status = f"Key from your system environment  {info.hint}"
        else:
            icon, color, status = "minus", "muted", "No key"
        self.label(head, status, color, self.f_small).pack(side="right")
        self.icon(head, icon, C[color]).pack(side="right", padx=self.px(5))

        if info and self.replacing != name:
            r = self.row(block, 8)
            self.button(r, "Replace" if info.saved else "Save another key", lambda: self.start_replace(name),
                        enabled=not busy).pack(side="left")
            self.button(r, "Test", lambda: self.test(name), enabled=not busy).pack(side="left", padx=self.px(4))
            if info.saved:
                sure = self.confirming == name
                self.button(r, "Click again to remove" if sure else "Remove", lambda: self.remove(name),
                            "danger" if sure else "plain", enabled=not busy).pack(side="left")
            if info.source == "environment":
                text = (settings.environment_note(self.cfg, name) if info.saved else
                        f"{settings.key_name(self.cfg, name)} is set in the environment. If it is only set in your "
                        "terminal, save the key here too, so the app has it when it starts at login.")
                self.label(self.row(block), text, "muted", self.f_small, wraplength=self.px(440)).pack(side="left")
        elif not busy:
            r = self.row(block, 8)
            entry = self.entry(r, f"key-{name}", "Paste your new key here" if info else "Paste your key here",
                               lambda: self.save_key(name, entry.get()), secret=True)
            if info:
                self.button(r, "Cancel", self.cancel_replace).pack(side="right")
            self.button(r, "Save", lambda: self.save_key(name, entry.get()), "primary").pack(
                side="right", padx=(self.px(6), self.px(6) if info else 0))
            entry.pack(side="left", fill="x", expand=True)
            if info:
                entry.focus_set()
            below = self.row(block)
            self.link(below, f"Get a key from {p.title}", lambda: webbrowser.open(p.key_url)).pack(side="left")
            if name in self.failed:
                self.button(below, "Save anyway", lambda: self.store_key(name, entry.get())).pack(side="right")
        self.note(f"key-{name}", block)

    def start_replace(self, name: str) -> None:
        self.replacing, self.confirming = name, None
        self.notes.pop(f"key-{name}", None)
        self.render()

    def cancel_replace(self) -> None:
        if self.replacing:
            self.notes.pop(f"key-{self.replacing}", None)
            self.failed.discard(self.replacing)
            self.drafts.pop(f"key-{self.replacing}", None)
        self.replacing = None
        self.render()

    def save_key(self, name: str, text: str) -> None:
        """Test first: a bad paste must not replace a working key."""
        try:
            key = settings.clean_key(text)
        except SettingsError as e:
            return self.say(f"key-{name}", "bad", str(e))

        def done(result: settings.Check) -> None:
            if result.key_accepted:
                self.store_key(name, key, "" if result.ok else f" Note: {result.message}.")
            else:
                self.failed.add(name)
                self.say(f"key-{name}", "bad", f"Not saved: {result.message}.")

        self.run_check(name, done, key=key)

    def store_key(self, name: str, key: str, extra: str = "") -> None:
        def change() -> str:
            switched = settings.set_key(self.cfg, name, key)
            self.replacing = None
            self.failed.discard(name)
            self.drafts.pop(f"key-{name}", None)
            return ("Key saved." + (f" {PROVIDERS[name].title} is now used for polishing." if switched else "") + extra)

        self.change(f"key-{name}", change)

    def test(self, name: str) -> None:
        self.run_check(name, lambda r: self.say(f"key-{name}", "ok" if r.ok else "bad",
                                                f"{'It works' if r.ok else 'Problem: ' + r.message} "
                                                f"({self.cfg.backend_model(name)})."))

    def remove(self, name: str) -> None:
        if self.confirming != name:
            self.confirming = name
            return self.render()
        self.confirming = None
        self.change(f"key-{name}", lambda: (settings.remove_key(self.cfg, name), "Key removed.")[1])

    # -- models ------------------------------------------------------------------------------

    def draw_models(self) -> None:
        self.label(self.row(self.body), "Click a model to use it for polishing.", "muted",
                   self.f_small).pack(side="left")
        for name, p in PROVIDERS.items():
            block, head = self.card(p.title)
            has_key = bool(settings.key_info(self.cfg, name))
            if not has_key:
                self.link(head, "Add an API key first", lambda: self.go("API keys")).pack(side="right")
            for m in settings.models(self.cfg, name):
                self.draw_model(block, name, m, has_key)
            self.note(f"model-{name}", block)
            if has_key:
                r = self.row(block, 10)
                busy = name in self.busy
                entry = self.entry(r, f"model-{name}", "Model name, as the provider spells it",
                                   lambda n=name: self.add_model(n))
                self.button(r, "Testing…" if busy else "Add model", lambda n=name: self.add_model(n),
                            enabled=not busy).pack(side="right", padx=(self.px(6), 0))
                entry.pack(side="left", fill="x", expand=True)

    def draw_model(self, block: tk.Frame, name: str, m: settings.Model, has_key: bool) -> None:
        usable = has_key and not m.hidden
        bg = THEME["menu"]["selected"] if m.active else C["bg"]
        r = tk.Frame(block, bg=bg, pady=self.px(2))
        r.pack(fill="x", pady=(self.px(3), 0))
        mark = self.icon(r, "check", C["ok"] if m.active else bg)
        mark.pack(side="left", padx=self.px(8))
        title = self.label(r, m.name, "fg" if usable else "muted")
        title.pack(side="left", pady=self.px(4))
        tag = self.label(r, ("built-in" if m.builtin else "added") + (", hidden" if m.hidden else ""), "muted",
                         self.f_small)
        tag.pack(side="left", padx=self.px(10))
        if m.hidden:
            self.button(r, "Show", lambda: self.change(
                f"model-{name}", lambda: (settings.add_model(self.cfg, name, m.name), "")[1])).pack(side="right")
        elif not m.active:
            self.button(r, "Hide" if m.builtin else "Remove", lambda: self.change(
                f"model-{name}", lambda: (settings.remove_model(self.cfg, name, m.name), "")[1])).pack(side="right")
        if usable and not m.active:
            title.configure(takefocus=1, highlightthickness=self.px(1), highlightbackground=bg,
                            highlightcolor=C["focus"])
            for w in (r, mark, title, tag):
                w.configure(cursor="hand2")
                for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
                    w.bind(event, lambda e: self.change(
                        f"model-{name}", lambda: (settings.set_model(self.cfg, name, m.name), "")[1]))

    def add_model(self, name: str) -> None:
        where = f"model-{name}"
        model = self.drafts.get(where, "").strip()
        if not model:
            return self.say(where, "bad", "Type a model name first.")

        def add() -> str:
            settings.add_model(self.cfg, name, model)
            self.drafts.pop(where, None)
            return f"{model} added."

        if any(m.name == model for m in settings.models(self.cfg, name)):
            return self.change(where, add)  # listed or hidden: nothing to test

        def done(r: settings.Check) -> None:
            if r.ok:
                self.change(where, add)
            else:
                self.say(where, "bad", f"Not added: {r.message}.")

        self.run_check(name, done, model=model)

    # -- general ---------------------------------------------------------------------------------

    def draw_general(self) -> None:
        tk.Frame(self.body, bg=C["bg"], height=self.px(10)).pack()
        r = self.row(self.body, 10)
        self.label(r, "Hotkey", width=20).pack(side="left")
        entry = self.entry(r, "hotkey", "Ctrl+Alt+J", lambda: save(), text=settings.pretty_hotkey(self.cfg.hotkey))
        entry.configure(width=18)
        entry.pack(side="left")

        def save() -> None:
            text = entry.get()

            def change() -> str:
                settings.set_hotkey(self.cfg, text)
                self.drafts.pop("hotkey", None)
                return "Hotkey saved."

            self.change("hotkey", change)

        self.button(r, "Save", save).pack(side="left", padx=self.px(6))
        self.note("hotkey", self.body)
        self.draw_switch("Show the floating button", bool(self.cfg.ui.get("show_button", True)),
                         lambda on: settings.set_show_button(self.cfg, on), "button")
        self.draw_switch("Start at login", settings.start_at_login(), settings.set_start_at_login, "login")

    def draw_switch(self, text: str, on: bool, setter: Callable[[bool], None], where: str) -> None:
        r = self.row(self.body, 14)
        self.label(r, text, width=26).pack(side="left")
        self.button(r, "On" if on else "Off", lambda: self.change(where, lambda: (setter(not on), "")[1]),
                    "primary" if on else "plain").pack(side="left")
        self.note(where, self.body)

    # -- doing things ------------------------------------------------------------------------------

    def say(self, where: str, kind: str, text: str) -> None:
        self.notes[where] = (kind, text)
        self.render()

    def change(self, where: str, action: Callable[[], str]) -> None:
        """Run a settings change, tell the running app, and show the result."""
        self.notes.pop(where, None)
        try:
            self.cfg = cfgmod.load()  # the app or the CLI may have changed it meanwhile
            text = action()
            reply = settings.apply()
        except Exception as e:
            if not isinstance(e, SettingsError):
                log.exception("settings change failed")
            return self.say(where, "bad", f"{e}"[:1].upper() + f"{e}"[1:] + ".")
        if reply not in (None, "ok"):
            self.notes[where] = ("warn", f"Saved, but {reply}.")
        elif text:
            self.notes[where] = ("ok", text)
        self.render()

    def run_check(self, name: str, done: Callable[[settings.Check], None], **kw: Any) -> None:
        """``settings.check`` on a worker thread; ``done`` runs back on the UI thread."""
        if name in self.busy:
            return
        self.busy.add(name)
        self.notes.pop(f"key-{name}", None)
        self.render()
        cfg = self.cfg

        def work() -> None:
            try:
                result = settings.check(cfg, name, **kw)
            except Exception as e:
                log.exception("check failed")
                result = settings.Check("Failed", f"{type(e).__name__}: {e}")

            def finish() -> None:
                self.busy.discard(name)
                done(result)

            self.app.call_soon(finish)

        threading.Thread(target=work, name="check-api", daemon=True).start()

    def to_front(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        self.win.after(300, lambda: self.win.attributes("-topmost", False))
        self.win.focus_force()

    def watch_raise(self) -> None:
        if _raise_file().exists():
            _raise_file().unlink(missing_ok=True)
            self.render()
            self.to_front()
        self.win.after(400, self.watch_raise)


def run() -> int:
    cfgmod.ensure_config_file()
    lock = instance._FileLock(cfgmod.config_dir() / "settings.lock")
    if not lock.acquire():
        _raise_file().touch()
        return 0
    try:
        _raise_file().unlink(missing_ok=True)
        app = TkApp()
        window = SettingsWindow(app)
        window.to_front()
        window.watch_raise()
        app.mainloop()
        app.destroy()
    finally:
        lock.release()
    return 0
