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
    if name in ("openai", "deepseek"):
        env = section.get("api_key_env") or f"{name.upper()}_API_KEY"
        found = [str(p) for p in cfgmod.env_file_candidates() if p.is_file()]
        r.add(OK, ".env file", ", ".join(found) or f"none at {cfgmod.env_file_path()}")
        r.add(OK if section.get("model") else FAIL, f"{name} model", section.get("model") or "(empty)",
              f"set [{name}] model in config.toml")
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

    make = HotkeyListener
    if sys.platform == "darwin":
        from .platform.macos import CarbonHotkey as make
    try:
        listener = make(cfg.hotkey, lambda: None)
        listener.start()
        time.sleep(0.2)
        listener.stop()
        r.add(OK, "hotkey", cfg.hotkey)
    except Exception as e:
        r.add(FAIL, "hotkey", f"{cfg.hotkey}: {e}",
              "another app may use it, or check the syntax, e.g. <ctrl>+<alt>+j")


def _check_mac_permissions(r: Report) -> None:
    from .platform.macos import MacPlatform

    r.add(OK if MacPlatform().accessibility_granted() else FAIL, "Accessibility permission", "",
          "System Settings > Privacy & Security > Accessibility: turn on the terminal you start this from, "
          "then restart dictation-polish")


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
        r.add(SKIP, "clipboard / button / end-to-end", "not automated on macOS: see docs/manual-test.md")
    elif r.failed == 0:
        from . import selftest

        selftest.run(r, cfg, interactive=interactive)
    echo("")
    echo("all checks passed" if r.failed == 0 else f"{r.failed} check(s) failed")
    return 0 if r.failed == 0 else 1
