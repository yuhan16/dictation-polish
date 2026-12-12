"""``doctor``: environment checks with a hint for each failure (design doc section 12)."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import threading
import time
from typing import Callable

from . import backends, config as cfgmod

OK, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"


class Report:
    def __init__(self, echo: Callable[[str], None] = print):
        self.echo = echo
        self.failed = 0

    def add(self, status: str, name: str, detail: str = "", hint: str = "") -> None:
        if status == FAIL:
            self.failed += 1
        line = f"[{status}] {name}"
        if detail:
            line += f": {detail}"
        self.echo(line)
        if hint and status in (FAIL, WARN):
            self.echo(f"       -> {hint}")


def _check_imports(r: Report) -> None:
    v = sys.version_info
    r.add(OK if v >= (3, 11) else FAIL, "Python", f"{v.major}.{v.minor}.{v.micro}",
          "Python 3.11 or newer is required")
    mods = ["pynput"]
    if sys.platform == "darwin":
        mods += ["AppKit", "Quartz"]
    else:
        mods.append("tkinter")
    if sys.platform.startswith("linux"):
        mods.append("Xlib")
    for mod in mods:
        try:
            importlib.import_module(mod)
            r.add(OK, f"import {mod}")
        except Exception as e:
            r.add(FAIL, f"import {mod}", str(e), "reinstall: uv tool install --reinstall .")


def _check_config(r: Report) -> cfgmod.Config | None:
    try:
        cfg = cfgmod.load()
    except cfgmod.ConfigError as e:
        r.add(FAIL, "config", str(e), f"fix or delete {cfgmod.config_path()}")
        return None
    r.add(OK, "config", str(cfg.path))
    name = cfg.backend
    section = cfg.backend_section()
    if name == "openai":
        env = section.get("api_key_env", "OPENAI_API_KEY")
        r.add(OK, ".env file", str(cfgmod.env_file_path()) if cfgmod.env_file_path().exists() else "none (optional)")
        r.add(OK if section.get("model") else FAIL, "openai model", section.get("model") or "(empty)",
              "set [openai] model in config.toml")
        r.add(OK if os.environ.get(env) else FAIL, "API key", f"{env} " + ("is set" if os.environ.get(env) else "is not set"),
              f"set {env}, or put {env}=... in {cfgmod.env_file_path()}")
    elif name in ("codex-cli", "claude-cli"):
        cmd = section.get("command")
        found = shutil.which(cmd or "")
        r.add(OK if found else FAIL, f"{name} command", found or f"{cmd} not found",
              f"install it, or set [{cfgmod.BACKEND_SECTIONS[name]}] command to its full path")
    r.add(OK, "backend", f"{name} {cfg.backend_model() or ''}".strip())
    return cfg


def _check_test_call(r: Report, cfg: cfgmod.Config) -> None:
    sample = "um so, can you, can you check the the config loader, no wait, the settings loader"
    try:
        backend = backends.create(cfg.backend, cfg)
        t = time.monotonic()
        out = backend.polish(sample, threading.Event())
        r.add(OK, "test polish", f"{time.monotonic() - t:.2f}s -> {out.strip()[:80]!r}")
    except Exception as e:
        r.add(FAIL, "test polish", str(e), "see the backend hints above")


def _check_hotkey(r: Report, cfg: cfgmod.Config) -> None:
    from .platform.base import HotkeyListener

    try:
        listener = HotkeyListener(cfg.hotkey, lambda: None)
        listener.start()
        time.sleep(0.2)
        listener.stop()
        r.add(OK, "hotkey", cfg.hotkey)
    except Exception as e:
        hint = "grant Input Monitoring in System Settings > Privacy & Security" if sys.platform == "darwin" \
            else "check the hotkey syntax, e.g. <ctrl>+<alt>+j"
        r.add(FAIL, "hotkey", f"{cfg.hotkey}: {e}", hint)


def _check_mac_permissions(r: Report) -> None:
    from .platform.macos import MacPlatform

    p = MacPlatform()
    r.add(OK if p.accessibility_granted() else FAIL, "Accessibility permission", "",
          "System Settings > Privacy & Security > Accessibility: add your terminal / Python")
    im = p.input_monitoring_granted()
    if im is None:
        r.add(SKIP, "Input Monitoring permission", "can't check on this macOS")
    else:
        r.add(OK if im else FAIL, "Input Monitoring permission", "",
              "System Settings > Privacy & Security > Input Monitoring: add your terminal / Python")


def run(call: bool = True, interactive: bool = False, echo: Callable[[str], None] = print) -> int:
    r = Report(echo)
    _check_imports(r)
    from .platform import UnsupportedPlatform, check_supported

    try:
        check_supported()
        r.add(OK, "platform", sys.platform)
    except UnsupportedPlatform as e:
        r.add(FAIL, "platform", str(e))
    cfg = _check_config(r)
    if cfg is not None:
        if call:
            _check_test_call(r, cfg)
        else:
            r.add(SKIP, "test polish", "--no-call")
        _check_hotkey(r, cfg)
    if sys.platform == "darwin":
        _check_mac_permissions(r)
        r.add(SKIP, "clipboard / button / end-to-end", "macOS UI is milestone M5")
    elif r.failed == 0:
        from . import selftest

        selftest.run(r, cfg, interactive=interactive)
    echo("")
    echo("all checks passed" if r.failed == 0 else f"{r.failed} check(s) failed")
    return 0 if r.failed == 0 else 1
