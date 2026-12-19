"""The background app: single instance, UI, hotkey, controller."""

from __future__ import annotations

import logging
import signal
import sys

from . import config as cfgmod, instance, logsetup, settings
from .platform import create as create_platform

log = logging.getLogger(__name__)


def run_foreground(verbose: bool = False) -> int:
    cfg = cfgmod.load()
    logsetup.setup(cfg.log_level, to_stderr=verbose)
    log.info("starting (backend=%s, hotkey=%s, config=%s)", cfg.backend, cfg.hotkey, cfg.path)
    try:
        return _run(cfg)
    except Exception:
        log.exception("crashed")  # started in the background, stderr goes nowhere
        raise


def _run(cfg: cfgmod.Config) -> int:
    from .controller import BUTTON_TEXTS, Controller

    # Both UI modules offer the same four classes.
    if sys.platform == "darwin":
        from .ui.macos_ui import FloatingButton, MacApp as App, MacClipboard as Clipboard, ResultWindow
    else:
        from .ui.tk_ui import FloatingButton, ResultWindow, TkApp as App, TkClipboard as Clipboard

    app = App()
    platform = create_platform(Clipboard(app), cfg.timing.key_delay, app.call_in_main)

    controller = Controller(
        cfg, app, platform,
        result_window=lambda reason, result, original: ResultWindow(
            app, reason, result, original, copy=platform.clipboard_set_text),
        log_dir=str(logsetup.log_dir()),
    )

    server = instance.InstanceServer(controller.handle_command)
    try:
        server.start()
    except instance.AlreadyRunning:
        print("dictation-polish is already running", file=sys.stderr)
        app.destroy()
        return 1

    try:
        positions = cfg.ui.get("button_position") or {}
        pos = positions.get(app.screen_key())
        controller.button = FloatingButton(
            app,
            on_click=lambda: controller.trigger("button"),
            build_menu=controller.build_menu,
            on_moved=controller.save_button_position,
            position=tuple(pos) if pos else None,
            make_focus_free=platform.make_focus_free,
            round_corners=platform.round_corners,
            fit_texts=BUTTON_TEXTS,
            monitor_area=platform.monitor_area,
            mouse_down=platform.mouse_down,
        )
        if not cfg.ui.get("show_button", True):
            controller.button.hide()
        controller.start_hotkey()
        if cfg.backend in settings.PROVIDERS and not any(settings.key_info(cfg, n) for n in settings.PROVIDERS):
            controller.open_settings()  # nothing works without a key, so ask for one
        problem = platform.missing_permission()
        if problem:
            log.warning("%s", problem)

        # Ctrl+C in a terminal (foreground runs) quits cleanly.
        signal.signal(signal.SIGINT, lambda *a: app.quit())
        signal.signal(signal.SIGTERM, lambda *a: app.quit())
        app.mainloop()
    finally:
        controller.stop()
        server.close()
        log.info("stopped")
    return 0
