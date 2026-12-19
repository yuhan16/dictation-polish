"""Command line: run / stop / show / hide / trigger / polish / bench / doctor / autostart / config."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__, config as cfgmod, instance

START_WAIT_S = 10.0


def _out(msg: str = "") -> None:
    # pythonw (Windows GUI entry point) has no stdout.
    if sys.stdout is not None:
        print(msg, flush=True)


def _err(msg: str) -> None:
    if sys.stderr is not None:
        print(msg, file=sys.stderr, flush=True)


def cmd_run(args: argparse.Namespace) -> int:
    if instance.is_running():
        _out("dictation-polish is already running")
        return 0
    if args.foreground:
        from .app import run_foreground

        return run_foreground(verbose=args.verbose)
    # Start a detached copy of ourselves and return.
    argv = [sys.executable, "-m", "dictation_polish", "run", "--foreground"]
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            argv[0] = str(pythonw)
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(argv, **kwargs)
    # Its output is hidden, so wait until it answers: a crash at startup must not look like success.
    deadline = time.monotonic() + START_WAIT_S
    while time.monotonic() < deadline:
        if instance.is_running():
            _out("dictation-polish started in the background (stop with: dictation-polish stop)")
            return 0
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    else:
        _out("dictation-polish is still starting; if no button appears, run: dictation-polish run --foreground -v")
        return 0
    _err("dictation-polish failed to start. See why with: dictation-polish run --foreground -v\n"
         f"log folder: {cfgmod.config_dir() / 'logs'}")
    return 1


def cmd_simple(args: argparse.Namespace) -> int:
    reply = instance.send_command(args.command)
    if reply is None:
        _err("dictation-polish is not running")
        return 1
    _out(reply)
    return 0


def _load_cfg(args: argparse.Namespace) -> cfgmod.Config:
    cfg = cfgmod.load()
    backend = getattr(args, "backend", None)
    if backend:
        if backend not in cfgmod.BACKEND_SECTIONS:
            raise cfgmod.ConfigError(f"unknown backend {backend!r}")
        cfg.backend = backend
    model = getattr(args, "model", None)
    if model:
        cfg.backend_section()["model"] = model
    return cfg


def cmd_polish(args: argparse.Namespace) -> int:
    from . import backends
    from .prompt import sanitize

    cfg = _load_cfg(args)
    draft = sys.stdin.read().replace("\r\n", "\n").strip()
    if not draft:
        _err("nothing to polish (stdin was empty)")
        return 1
    if len(draft) > cfg.max_chars:
        _err(f"text is longer than max_chars ({cfg.max_chars})")
        return 1
    try:
        raw = backends.create(cfg.backend, cfg).polish(draft, threading.Event())
        checked = sanitize.check(raw, draft)
    except (backends.BackendError, sanitize.EmptyResult) as e:
        _err(f"error: {e}")
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # unexpected; still no traceback for a CLI user
        _err(f"error: {type(e).__name__}: {e}")
        return 1
    if checked.suspicious:
        _err(f"warning: {checked.suspicious} (the app would show this instead of pasting)")
    _out(checked.text)
    return 2 if checked.suspicious else 0


def cmd_bench(args: argparse.Namespace) -> int:
    from . import bench

    cfg = cfgmod.load()
    names = [n.strip() for n in (args.backends or cfg.backend).split(",") if n.strip()]
    bad = [n for n in names if n not in cfgmod.BACKEND_SECTIONS]
    if bad:
        _err(f"unknown backend(s): {', '.join(bad)}")
        return 1
    out = Path(args.out) if args.out else Path("bench-out")
    return bench.run(Path(args.samples_dir), names, args.runs, out, cfg, echo=_out)


def cmd_doctor(args: argparse.Namespace) -> int:
    from . import doctor

    return doctor.run(call=not args.no_call, interactive=args.interactive, echo=_out)


def cmd_autostart(args: argparse.Namespace) -> int:
    if sys.platform == "win32":
        from .platform.windows import autostart
    elif sys.platform == "darwin":
        from .platform.macos import autostart
    else:
        from .platform.linux_x11 import autostart
    _out(autostart(args.state == "on"))
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    path = cfgmod.ensure_config_file()
    _out(f"config file:   {path}")
    _out(f"config folder: {cfgmod.config_dir()}")
    for env in cfgmod.env_file_candidates():
        names = ", ".join(cfgmod.parse_env_file(env.read_text("utf-8-sig"))) if env.is_file() else "not found"
        _out(f"API key file:  {env} ({names or 'no keys in it'})")
    custom = cfgmod.config_dir() / "polish.md"
    if custom.is_file():
        _out(f"polish rules:  {custom} (custom)")
    else:
        from importlib import resources
        _out(f"polish rules:  {resources.files('dictation_polish.prompt') / 'polish.md'} (built-in)")
    try:
        cfg = cfgmod.load(path)
    except cfgmod.ConfigError as e:
        _err(f"error: {e}")
        return 1
    _out(json.dumps(cfg.raw, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dictation-polish",
                                description="Polish dictated text in any text box.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="start in the background (default)")
    run.add_argument("--foreground", action="store_true", help="don't detach")
    run.add_argument("-v", "--verbose", action="store_true", help="also log to stderr")
    run.set_defaults(func=cmd_run)

    for name, help_ in (("stop", "stop the running instance"), ("show", "show the floating button"),
                        ("hide", "hide the floating button"),
                        ("trigger", "polish now, as if the hotkey was pressed")):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(func=cmd_simple)

    pol = sub.add_parser("polish", help="stdin -> stdout, no UI")
    pol.add_argument("--backend", help="override the configured backend")
    pol.add_argument("--model", help="override the backend's model")
    pol.set_defaults(func=cmd_polish)

    b = sub.add_parser("bench", help="compare backends on sample dictations")
    b.add_argument("samples_dir")
    b.add_argument("--backends", help="comma-separated, default: the configured backend")
    b.add_argument("--runs", type=int, default=3)
    b.add_argument("--out", help="output folder (default ./bench-out)")
    b.set_defaults(func=cmd_bench)

    d = sub.add_parser("doctor", help="check the environment")
    d.add_argument("--no-call", action="store_true", help="skip the test model call")
    d.add_argument("--interactive", action="store_true", help="also click-test the floating button")
    d.set_defaults(func=cmd_doctor)

    a = sub.add_parser("autostart", help="start at login")
    a.add_argument("state", choices=["on", "off"])
    a.set_defaults(func=cmd_autostart)

    c = sub.add_parser("config", help="print config path and effective settings")
    c.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    cfgmod.load_env_file()  # API keys for apps started at login
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["run", *(argv or [])])
    try:
        return args.func(args)
    except cfgmod.ConfigError as e:
        _err(f"config error: {e}")
        return 1
