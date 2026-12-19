"""GUI self-test for ``doctor`` (Windows/Linux, Tk): clipboard, end-to-end cycle, focus-free button.

It opens its own test text box, so it exercises the real keys, clipboard and
foreground-window code without touching any other app.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from typing import Any

from .config import Config
from .core.cycle import Outcome, PolishCycle

DRAFT = "um so this is is a test draft"


class NotOurWindow(Exception):
    pass


class _Guarded:
    """Wraps the platform so synthetic keys are only sent while the test box is in front."""

    def __init__(self, platform, win):
        self._p = platform
        self._is_front = lambda: platform.is_foreground(win)

    def _check(self) -> None:
        if not self._is_front():
            raise NotOurWindow("the self-test window is not in front; no keys were sent")

    def send_copy(self):
        self._check()
        self._p.send_copy()

    def send_select_all(self):
        self._check()
        self._p.send_select_all()

    def send_paste(self):
        self._check()
        self._p.send_paste()

    def __getattr__(self, name):
        return getattr(self._p, name)


class _Upper:
    name = "selftest"

    def polish(self, text: str, cancel: threading.Event) -> str:
        time.sleep(0.2)
        return text.upper()


def _make_test_box(app) -> tuple[tk.Toplevel, tk.Text]:
    win = tk.Toplevel(app.root)
    win.title("dictation-polish self-test")
    win.attributes("-topmost", True)
    tk.Label(win, text="dictation-polish self-test: please don't type while it runs.",
             padx=10, pady=6).pack(fill="x")
    text = tk.Text(win, width=60, height=6, wrap="word")
    text.pack(padx=10, pady=(0, 10), fill="both", expand=True)

    def select_all(e: Any) -> str:
        text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def paste(e: Any) -> str:
        # Tk on X11 doesn't replace the selection on paste; real apps do.
        try:
            text.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        try:
            text.insert("insert", app.root.clipboard_get())
        except tk.TclError:
            pass
        return "break"

    text.bind("<Control-a>", select_all)
    text.bind("<<Paste>>", paste)
    win.update_idletasks()
    win.geometry(f"+{win.winfo_screenwidth() // 3}+{win.winfo_screenheight() // 3}")
    return win, text


def run(report, cfg: Config, interactive: bool = False) -> None:
    from .platform import create as create_platform
    from .ui.tk_ui import TkApp, TkClipboard

    PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
    app = TkApp()
    platform = create_platform(TkClipboard(app), cfg.timing.key_delay, app.call_in_main)
    timing = cfg.timing
    win, text = _make_test_box(app)
    guarded = _Guarded(platform, win)
    results: list[tuple[str, str, str, str]] = []

    def add(*row: str) -> None:
        results.append(tuple(row) + ("",) * (4 - len(row)))  # type: ignore[arg-type]

    def ui(fn):
        return app.call_in_main(fn)

    def focus_box() -> None:
        def f():
            win.deiconify()
            win.lift()
            win.focus_force()
            text.focus_set()
        ui(f)
        time.sleep(0.4)

    def set_text(value: str, select: tuple[str, str] | None = None) -> None:
        def f():
            text.delete("1.0", "end")
            text.insert("1.0", value)
            text.tag_remove("sel", "1.0", "end")
            if select:
                text.tag_add("sel", *select)
                text.mark_set("insert", select[1])
        ui(f)

    def get_text() -> str:
        return ui(lambda: text.get("1.0", "end-1c"))

    def steps() -> None:
        try:
            saved = platform.clipboard_get_text()
            probe = "dictation-polish 剪贴板 test ✓"
            platform.clipboard_set_text(probe)
            got = platform.clipboard_get_text()
            platform.clipboard_set_text(saved if saved is not None else "")
            add(PASS if got == probe else FAIL, "clipboard round trip", "" if got == probe else f"got {got!r}")

            focus_box()
            set_text(DRAFT)
            r = PolishCycle(guarded, _Upper(), timing).run(threading.Event())
            ok = r.outcome is Outcome.PASTED and get_text() == DRAFT.upper()
            add(PASS if ok else FAIL, "end-to-end (whole box)",
                f"{r.outcome.name}, box now {get_text()!r}",
                "if keys never arrived: check Accessibility (macOS) or try larger [timing] values")

            focus_box()
            set_text("keep this. um fix this. keep that.", select=("1.11", "1.23"))
            r = PolishCycle(guarded, _Upper(), timing).run(threading.Event())
            expected = "keep this. UM FIX THIS. keep that."
            ok = r.outcome is Outcome.PASTED and get_text() == expected
            add(PASS if ok else FAIL, "end-to-end (selection)", f"{r.outcome.name}, box now {get_text()!r}")

            if interactive:
                _interactive_button(app, guarded, timing, win, focus_box, set_text, get_text, add)
            else:
                add(SKIP, "focus-free button", "run `doctor --interactive` to click-test it")
        except NotOurWindow as e:
            add(FAIL, "self-test", str(e), "keep the self-test window in front while it runs")
        except Exception as e:
            add(FAIL, "self-test", f"{type(e).__name__}: {e}")
        finally:
            app.quit()

    threading.Thread(target=steps, daemon=True).start()
    app.mainloop()
    try:
        app.root.destroy()
    except tk.TclError:
        pass
    for status, name, detail, hint in results:
        report.add(status, name, detail, hint)


def _interactive_button(app, platform, timing, win, focus_box, set_text, get_text, add) -> None:
    from .ui.tk_ui import FloatingButton

    clicked = threading.Event()
    outcome: dict[str, Any] = {}

    def on_click() -> None:
        def work():
            try:
                outcome["r"] = PolishCycle(platform, _Upper(), timing).run(threading.Event())
            except NotOurWindow:
                pass  # the click moved the focus away: exactly what we test for
            finally:
                clicked.set()
        threading.Thread(target=work, daemon=True).start()

    def make_button():
        x = win.winfo_rootx() + win.winfo_width() + 12
        y = win.winfo_rooty() + 20
        return FloatingButton(app, on_click, lambda m: None, lambda x, y: None, (x, y),
                              platform.make_focus_free)

    set_text(DRAFT)
    focus_box()
    button = app.call_in_main(make_button)
    app.call_in_main(lambda: button.set_state("note", "Click me"))
    print("Click the 'Click me' button next to the test window (60 s)...", flush=True)
    if not clicked.wait(60):
        add("FAIL", "focus-free button", "no click within 60 s")
        return
    r = outcome.get("r")
    ok = r is not None and r.outcome is Outcome.PASTED and get_text() == DRAFT.upper()
    add("PASS" if ok else "FAIL", "focus-free button",
        f"{r.outcome.name}, box now {get_text()!r}" if r else "the test window was no longer in front after the click",
        "the button took focus: on this OS use the hotkey only")
    app.call_in_main(button.win.destroy)
