"""The background app: single instance, UI, hotkey, controller."""

from __future__ import annotations

import logging
import signal
import sys

from . import config as cfgmod, instance, logsetup
from .platform import create as create_platform

log = logging.getLogger(__name__)


def run_foreground(verbose: bool = False) -> int:
    cfg = cfgmod.load()
    logsetup.setup(cfg.log_level, to_stderr=verbose)
    log.info("starting (backend=%s, hotkey=%s, config=%s)", cfg.backend, cfg.hotkey, cfg.path)

    if sys.platform == "darwin":
        from .ui import macos_ui

        return macos_ui.run(cfg)

    from .controller import BUTTON_TEXTS, Controller
    from .ui.tk_ui import FloatingButton, ResultWindow, TkApp, TkClipboard

    app = TkApp()
    platform = create_platform(TkClipboard(app), cfg.timing.key_delay)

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
        app.root.destroy()
        return 1

    try:
        positions = cfg.ui.get("button_position") or {}
        screen = f"{app.root.winfo_screenwidth()}x{app.root.winfo_screenheight()}"
        pos = positions.get(screen)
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
        )
        if not cfg.ui.get("show_button", True):
            controller.button.hide()
        controller.start_hotkey()

        # Ctrl+C in a terminal (foreground runs) quits cleanly.
        signal.signal(signal.SIGINT, lambda *a: app.quit())
        signal.signal(signal.SIGTERM, lambda *a: app.quit())
        app.mainloop()
    finally:
        controller.stop()
        server.close()
        log.info("stopped")
    return 0
