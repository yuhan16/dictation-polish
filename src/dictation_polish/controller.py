"""Wires hotkey and button -> polish cycle -> UI. One cycle at a time; a trigger while busy cancels."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from typing import Any, Callable

from . import backends, config as cfgmod
from .core.cycle import CycleResult, Outcome, PolishCycle
from .platform.base import BasePlatform

log = logging.getLogger(__name__)

# Models offered in the menu per backend, besides whatever config.toml sets.
# The test-only backends (codex-cli, claude-cli, dummy) are set in config.toml.
MENU_MODELS = {
    "openai": ["gpt-6.2-sol", "gpt-6.3-astra"],
    "deepseek": ["deepseek-flash"],
}
MENU_TITLES = {"openai": "OpenAI", "deepseek": "DeepSeek"}

FLASH_MS = 1200
NOTE_MS = 2500
ERROR_MS = 5000


NOTE_LABELS = {
    Outcome.UNCHANGED: "Already clean",
    Outcome.CANCELLED: "Cancelled",
    Outcome.NOTHING: "No text",
    Outcome.TOO_LONG: "Too long",
    Outcome.MODIFIERS_HELD: "Keys held",
}


ERROR_LABELS = ("No API key", "Bad API key", "No quota", "Timed out", "Rate limited", "Offline",
                "Bad model", "Not installed", "No permission", "Failed")

# Every text the button can show besides its own labels; its width fits them all.
BUTTON_TEXTS = (*NOTE_LABELS.values(), "Not pasted", *ERROR_LABELS)


def short_error(message: str) -> str:
    """A few words for the button; the full message goes to the menu and log."""
    m = message.lower()
    if "is not set" in m or "no credentials" in m:
        return "No API key"
    if "http 401" in m or "api key" in m:
        return "Bad API key"
    if "permission" in m:
        return "No permission"
    if "quota" in m or "http 402" in m:  # 402: DeepSeek's "insufficient balance"
        return "No quota"
    if "timed out" in m or "timeout" in m:
        return "Timed out"
    if "http 429" in m or "rate limit" in m:
        return "Rate limited"
    if "network error" in m or "connection" in m:
        return "Offline"
    if "model" in m and any(k in m for k in ("not found", "not exist", "not supported", "set [")):
        return "Bad model"
    if "command not found" in m:
        return "Not installed"
    return "Failed"


class Controller:
    def __init__(self, cfg: cfgmod.Config, app: Any, platform: BasePlatform,
                 result_window: Callable[..., Any], log_dir: str):
        self.cfg = cfg
        self.app = app
        self.platform = platform
        self.result_window = result_window
        self.log_dir = log_dir
        self.button: Any = None
        self.hotkey: Any = None
        self._lock = threading.Lock()
        self._cancel: threading.Event | None = None
        self._backend: backends.Backend | None = None
        self._backend_key: tuple[str, str] | None = None
        self.last_draft: str | None = None
        self.last_result: str | None = None
        self.last_message: str = ""

    # -- setup ----------------------------------------------------------------

    def start_hotkey(self) -> None:
        try:
            self.hotkey = self.platform.make_hotkey(self.cfg.hotkey, lambda: self.trigger("hotkey"))
            self.hotkey.start()
            log.info("hotkey %s registered", self.cfg.hotkey)
        except Exception:
            log.exception("could not register hotkey %s", self.cfg.hotkey)

    def stop(self) -> None:
        if self.hotkey:
            self.hotkey.stop()
        with self._lock:
            if self._cancel:
                self._cancel.set()

    def backend(self) -> backends.Backend:
        key = (self.cfg.backend, self.cfg.backend_model())
        if self._backend is None or self._backend_key != key:
            self._backend = backends.create(self.cfg.backend, self.cfg)
            self._backend_key = key
        return self._backend

    # -- the trigger ----------------------------------------------------------

    def trigger(self, source: str) -> None:
        """Called from the button (UI thread) or the hotkey (listener thread)."""
        with self._lock:
            if self._cancel is not None:
                log.info("trigger (%s) while busy: cancel", source)
                self._cancel.set()
                self._set_button("busy", "cancel…")
                return
            cancel = self._cancel = threading.Event()
        self._set_button("busy")
        threading.Thread(target=self._run, args=(source, cancel), name="polish-cycle",
                         daemon=True).start()

    def _run(self, source: str, cancel: threading.Event) -> None:
        try:
            problem = self.platform.missing_permission()
            if problem:
                result = CycleResult(Outcome.ERROR, message=problem)
            else:
                cycle = PolishCycle(self.platform, self.backend(), self.cfg.timing, self.cfg.max_chars)
                result = cycle.run(cancel)
        except Exception as e:
            log.exception("cycle crashed")
            result = CycleResult(Outcome.ERROR, message=f"{type(e).__name__}: {e}")
        finally:
            with self._lock:
                self._cancel = None
        self._log_cycle(source, result)
        self.app.call_soon(lambda: self._finish(result))

    def _log_cycle(self, source: str, r: CycleResult) -> None:
        t = r.timings
        log.info(
            "cycle source=%s mode=%s draft_len=%s result_len=%s backend=%s model=%s "
            "read=%.2fs model_time=%.2fs total=%.2fs outcome=%s%s",
            source, r.mode.value if r.mode else "-", len(r.draft) if r.draft else 0,
            len(r.result) if r.result else 0, self.cfg.backend, self.cfg.backend_model(),
            t.get("read", 0), t.get("model", 0), t.get("total", 0), r.outcome.name,
            f" message={r.message!r}" if r.message else "",
        )
        if self.cfg.log_include_text:
            log.info("draft=%r", r.draft)
            log.info("result=%r", r.result)

    def _finish(self, r: CycleResult) -> None:
        if r.draft is not None and r.result is not None:
            self.last_draft, self.last_result = r.draft, r.result
        elif r.draft is not None:
            self.last_draft = r.draft
        o = r.outcome
        self.last_message = "" if o in (Outcome.PASTED, Outcome.UNCHANGED) else r.reason
        # The button has a fixed width: short words only. The full reason is in
        # the menu's "Last: …" line and the log.
        if o is Outcome.PASTED:
            self._set_button("ok", flash_ms=FLASH_MS)
        elif o in NOTE_LABELS:
            self._set_button("note", NOTE_LABELS[o], flash_ms=FLASH_MS if o is Outcome.CANCELLED else NOTE_MS)
        elif o.shows_result and r.result is not None:
            self._set_button("note", "Not pasted", flash_ms=NOTE_MS)
            self.result_window(r.reason, r.result, r.draft)
        else:  # ERROR
            self._set_button("fail", short_error(r.reason), flash_ms=ERROR_MS)

    def _set_button(self, state: str, text: str | None = None, flash_ms: int = 0) -> None:
        if self.button is not None:
            self.button.set_state(state, text, flash_ms)

    # -- menu -----------------------------------------------------------------

    def build_menu(self, menu: Any) -> None:
        """Fill a ``tk_ui.PopupMenu`` or a ``macos_ui.PopupMenu``."""
        current = (self.cfg.backend, self.cfg.backend_model())
        for title, choices in self._menu_choices():
            menu.add_command(label=title, state="disabled")
            for name, model in choices:
                menu.add_radiobutton(label=model or name, checked=(name, model) == current,
                                     command=lambda n=name, m=model: self.select_backend(n, m))
        menu.add_separator()

        def command(label: str, action: Callable[[], None], icon: str, enabled: bool = True) -> None:
            menu.add_command(label=label, command=action, state="normal" if enabled else "disabled",
                             icon=icon)

        command("Copy last original", lambda: self._copy(self.last_draft), "copy", bool(self.last_draft))
        command("Copy last result", lambda: self._copy(self.last_result), "copy", bool(self.last_result))
        if self.last_message:
            menu.add_command(label=f"Last: {self.last_message[:80]}", state="disabled")
        command("Open log folder", self.open_log_folder, "folder")
        menu.add_separator()
        command("Hide button (hotkey still works)", self.hide_button, "eye-off")
        command("Quit", self.app.quit, "power")

    def _menu_choices(self) -> list[tuple[str, list[tuple[str, str]]]]:
        """(section title, [(backend, model), ...]) for the menu."""
        out = []
        if self.cfg.backend not in MENU_MODELS:  # a test backend set in config.toml
            out.append((f"{self.cfg.backend} (test)", [(self.cfg.backend, self.cfg.backend_model())]))
        for name, known in MENU_MODELS.items():
            models = list(known)
            configured = self.cfg.backend_model(name)
            if configured and configured not in models:
                models.insert(0, configured)
            out.append((MENU_TITLES[name], [(name, m) for m in models]))
        return out

    def select_backend(self, name: str, model: str) -> None:
        section = cfgmod.BACKEND_SECTIONS[name]
        self.cfg.backend = name
        if model:
            self.cfg.sections[section]["model"] = model
        if self.cfg.path:
            try:
                cfgmod.update_config_file(self.cfg.path, None, "backend", name)
                if model and name != "dummy":
                    cfgmod.update_config_file(self.cfg.path, section, "model", model)
            except Exception:
                log.exception("could not save backend choice")
        log.info("backend set to %s %s", name, model)

    def _copy(self, text: str | None) -> None:
        if text is not None:
            self.platform.clipboard_set_text(text)

    def open_log_folder(self) -> None:
        path = self.log_dir
        try:
            if sys.platform == "win32":
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:
            log.exception("could not open %s", path)

    def hide_button(self) -> None:
        if self.button:
            self.button.hide()

    def show_button(self) -> None:
        if self.button:
            self.button.show()

    def save_button_position(self, x: int, y: int) -> None:
        if not self.button:
            return
        positions = dict(self.cfg.ui.get("button_position") or {})
        positions[self.app.screen_key()] = [x, y]
        self.cfg.ui["button_position"] = positions
        if self.cfg.path:
            try:
                cfgmod.update_config_file(self.cfg.path, "ui", "button_position", positions)
            except Exception:
                log.exception("could not save button position")

    # -- control commands from other invocations -------------------------------

    def handle_command(self, cmd: str) -> str:
        if cmd == "ping":
            return "pong"
        if cmd == "stop":
            self.app.quit()
            return "stopping"
        if cmd == "show":
            self.show_button()
            return "button shown"
        if cmd == "hide":
            self.hide_button()
            return "button hidden"
        if cmd == "trigger":
            self.trigger("command")
            return "triggered"
        return f"unknown command {cmd!r}"
