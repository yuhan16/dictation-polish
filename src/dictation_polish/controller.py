"""Wires hotkey and button -> polish cycle -> UI. One cycle at a time; a trigger while busy cancels."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from . import backends, config as cfgmod, launch, settings
from .backends.errors import ERROR_LABELS, short_error
from .core.cycle import CycleResult, Outcome, PolishCycle
from .platform import os_module
from .platform.base import BasePlatform

log = logging.getLogger(__name__)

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


# Every text the button can show besides its own labels; its width fits them all.
BUTTON_TEXTS = (*NOTE_LABELS.values(), "Not pasted", *ERROR_LABELS)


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

    def start_hotkey(self) -> bool:
        try:
            self.hotkey = self.platform.make_hotkey(self.cfg.hotkey, lambda: self.trigger("hotkey"))
            self.hotkey.start()
            log.info("hotkey %s registered", self.cfg.hotkey)
            return True
        except Exception:
            log.exception("could not register hotkey %s", self.cfg.hotkey)
            self.hotkey = None
            return False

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
        if self.cfg.backend not in settings.PROVIDERS:  # a test backend set in config.toml
            menu.add_command(label=f"{self.cfg.backend} (test)", state="disabled")
            menu.add_radiobutton(label=self.cfg.backend_model() or self.cfg.backend, checked=True,
                                 command=lambda: None)
        for name, p in settings.PROVIDERS.items():
            menu.add_command(label=p.title, state="disabled")
            if not self.has_key(name):
                menu.add_command(label="Add API key…", command=self.open_settings, icon="plus")
                continue
            for m in settings.models(self.cfg, name):
                if not m.hidden:
                    menu.add_radiobutton(label=m.name, checked=m.active,
                                         command=lambda n=name, m=m.name: self.select_model(n, m))
        menu.add_separator()

        def command(label: str, action: Callable[[], None], icon: str, enabled: bool = True) -> None:
            menu.add_command(label=label, command=action, state="normal" if enabled else "disabled",
                             icon=icon)

        command("Copy last original", lambda: self._copy(self.last_draft), "copy", bool(self.last_draft))
        command("Copy last result", lambda: self._copy(self.last_result), "copy", bool(self.last_result))
        if self.last_message:
            menu.add_command(label=f"Last: {self.last_message[:80]}", state="disabled")
        command("Settings…", self.open_settings, "sliders")
        command("Open log folder", self.open_log_folder, "folder")
        menu.add_separator()
        command("Hide button (hotkey still works)", self.hide_button, "eye-off")
        command("Quit", self.app.quit, "power")

    def has_key(self, name: str) -> bool:
        try:
            return bool(settings.key_info(self.cfg, name))
        except cfgmod.ConfigError as e:  # .env can't be read; the settings window says so
            log.error("%s", e)
            return False

    def select_model(self, name: str, model: str) -> None:
        try:
            settings.set_model(self.cfg, name, model)
        except Exception:
            log.exception("could not save the model choice")
            return
        log.info("model set to %s %s", name, model)

    def open_settings(self) -> None:
        """The window is its own process: one Tk window for every OS, also next to the AppKit button."""
        try:
            process = launch.spawn("settings")  # if it is open already, this brings it to the front
        except OSError:
            log.exception("could not start the settings window")
            return

        def watch() -> None:
            if process.wait():
                log.error("the settings window failed (exit code %s); see settings.log", process.returncode)
                self.last_message = "the settings window could not open; see settings.log in the log folder"
                self._set_button("fail", flash_ms=ERROR_MS)

        threading.Thread(target=watch, name="settings-watch", daemon=True).start()

    def reload(self) -> str:
        """Read config.toml and .env again after the settings changed. On the UI thread."""
        old, self.cfg = self.cfg, cfgmod.load(self.cfg.path)
        self._backend = None
        if self.button and self.cfg.ui.get("show_button", True) != old.ui.get("show_button", True):
            self.show_button() if self.cfg.ui.get("show_button", True) else self.hide_button()
        log.info("settings reloaded (backend=%s, model=%s)", self.cfg.backend, self.cfg.backend_model())
        if self.cfg.hotkey != old.hotkey or self.hotkey is None:  # None: the last one was taken; try again
            if self.hotkey:
                self.hotkey.stop()
            if not self.start_hotkey():
                return f"could not use the hotkey {self.cfg.hotkey}; another app may have it"
        return "ok"

    def _copy(self, text: str | None) -> None:
        if text is not None:
            self.platform.clipboard_set_text(text)

    def open_log_folder(self) -> None:
        try:
            os_module().open_path(self.log_dir)
        except Exception:
            log.exception("could not open %s", self.log_dir)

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
        if cmd == "reload":
            try:
                return self.app.call_in_main(self.reload)
            except Exception as e:
                log.exception("reload failed")
                return f"the running app could not read the new settings: {e}"
        return f"unknown command {cmd!r}"
