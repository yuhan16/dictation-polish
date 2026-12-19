"""Command line: run / stop / show / hide / trigger / polish / bench / doctor / autostart / config."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import __version__, config as cfgmod, instance, launch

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
    proc = launch.spawn("run", "--foreground")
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
        if backend not in cfgmod.BACKENDS:
            raise cfgmod.ConfigError(f"unknown backend {backend!r}")
        cfg.backend = backend
    model = getattr(args, "model", None)
    if model:
        if not backend:
            from . import settings

            cfg.backend = settings.backend_for_model(cfg, model)
        cfg.backend_section()["model"] = model
    return cfg


def _read_stdin() -> str:
    """Piped text is normally UTF-8, but Windows may use its own code page. Answer in the same encoding."""
    if sys.stdin.isatty() or not hasattr(sys.stdin, "buffer"):
        return sys.stdin.read()
    data, encoding = sys.stdin.buffer.read(), "utf-8"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = sys.stdin.encoding
        text = data.decode(encoding)
    if sys.stdout is not None and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding=encoding)  # type: ignore[union-attr]
    return text


def cmd_polish(args: argparse.Namespace) -> int:
    from . import backends
    from .prompt import sanitize

    cfg = _load_cfg(args)
    try:
        draft = _read_stdin().replace("\r\n", "\n").strip()
    except UnicodeDecodeError:
        _err("error: can't read the text; send it as UTF-8")
        return 1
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
    bad = [n for n in names if n not in cfgmod.BACKENDS]
    if bad:
        _err(f"unknown backend(s): {', '.join(bad)}")
        return 1
    out = Path(args.out) if args.out else Path("bench-out")
    return bench.run(Path(args.samples_dir), names, args.runs, out, cfg, echo=_out)


def cmd_doctor(args: argparse.Namespace) -> int:
    from . import doctor

    return doctor.run(call=not args.no_call, interactive=args.interactive, echo=_out)


def cmd_autostart(args: argparse.Namespace) -> int:
    from .platform import os_module

    _out(os_module().autostart(args.state == "on"))
    return 0


def cmd_settings(args: argparse.Namespace) -> int:
    try:
        import tkinter

        from .ui import settings_window
    except ImportError as e:
        _err(f"error: the settings window needs tkinter ({e}). "
             "Use the commands instead: dictation-polish config --help")
        return 1
    try:
        return settings_window.run()
    except tkinter.TclError as e:
        _err(f"error: can't open a window: {e}")
        return 1


# --- config ... -------------------------------------------------------------------

def cmd_config(args: argparse.Namespace) -> int:
    from . import settings

    cfg = cfgmod.load()
    custom = cfgmod.config_dir() / "polish.md"
    is_custom = custom.is_file() and cfgmod.read_text(custom).strip()
    p = settings.PROVIDERS.get(cfg.backend)
    _out(f"Provider       {p.title if p else cfg.backend + ' (test)'}")
    _out(f"Model          {cfg.backend_model() or '-'}")
    for i, (name, prov) in enumerate(settings.PROVIDERS.items()):
        _out(f"{'API keys' if i == 0 else '':<14} {prov.title:<9} {_describe_key(cfg, name)}")
    _out(f"Hotkey         {settings.pretty_hotkey(cfg.hotkey)}")
    _out(f"Polish rules   {'custom (' + str(custom) + ')' if is_custom else 'built-in'}")
    _out(f"Config folder  {cfgmod.config_dir()}")
    if args.all:
        _out("\nAll settings, including defaults:")
        _out(json.dumps(cfg.raw, indent=2, ensure_ascii=False))
    elif p and not settings.key_info(cfg, cfg.backend):
        _out(f"\nAdd a key with: dictation-polish config set-api {cfg.backend}")
    return 0


def _describe_key(cfg: cfgmod.Config, name: str) -> str:
    from . import settings

    info = settings.key_info(cfg, name)
    if info.source == "none":
        return "no key"
    return f"{info.hint or 'set'} ({'saved' if info.source == 'file' else 'from the system environment'})"


def _changed(message: str) -> int:
    """Print what was done and pass it on to a running app."""
    from . import settings

    _out(message)
    reply = settings.apply()
    if reply not in (None, "ok"):
        _err(f"warning: {reply}")
    return 0


def cmd_set_api(args: argparse.Namespace) -> int:
    from . import settings

    cfg, p = cfgmod.load(), settings.provider(args.provider)
    if sys.stdin.isatty():
        import getpass

        _out(f"Get a key at {p.key_url}")
        key = getpass.getpass(f"Paste your {p.title} API key (it stays hidden): ")
    else:
        key = sys.stdin.readline()
    key = settings.clean_key(key)
    if not args.no_check:
        _out("Testing the key...")
        result = settings.check(cfg, p.name, key=key)
        if not result.key_accepted:
            _err(f"{p.title}: {result.message}. Nothing was changed. To save it anyway, add --no-check")
            return 1
        if not result.ok:
            _err(f"warning: {result.message}")
    switched = settings.set_key(cfg, p.name, key)
    if settings.key_info(cfg, p.name).source == "environment":
        _err(f"note: {settings.environment_note(cfg, p.name)}")
    also = f" and {p.title} is now used for polishing" if switched else ""
    return _changed(f"{p.title} key saved{also}.")


def cmd_remove_api(args: argparse.Namespace) -> int:
    from . import settings

    cfg, p = cfgmod.load(), settings.provider(args.provider)
    settings.remove_key(cfg, p.name)
    return _changed(f"{p.title} key removed.")


def cmd_check_api(args: argparse.Namespace) -> int:
    from . import settings

    cfg = cfgmod.load()
    names = [settings.provider(args.provider).name] if args.provider else list(settings.PROVIDERS)
    working = 0
    for name in names:
        if not settings.key_info(cfg, name):
            _out(f"{settings.PROVIDERS[name].title:<9} no key")
            continue
        result = settings.check(cfg, name)
        working += result.ok
        _out(f"{settings.PROVIDERS[name].title:<9} {result.message} ({cfg.backend_model(name)})")
    if not working:
        _err("no usable API key. Add one with: dictation-polish config set-api openai")
    return 0 if working else 1


def cmd_models(args: argparse.Namespace) -> int:
    from . import settings

    cfg = cfgmod.load()
    for name, p in settings.PROVIDERS.items():
        _out(p.title + ("" if settings.key_info(cfg, name) else " (no key)"))
        for m in settings.models(cfg, name):
            notes = ["built-in" if m.builtin else "added"] + (["hidden"] if m.hidden else [])
            _out(f"  {'*' if m.active else ' '} {m.name:<22} {', '.join(notes)}")
    return 0


def cmd_set_model(args: argparse.Namespace) -> int:
    from . import settings

    cfg = cfgmod.load()
    name = settings.find_model(cfg, args.model)
    settings.set_model(cfg, name, args.model)
    if not settings.key_info(cfg, name):
        _err(f"warning: no {settings.PROVIDERS[name].title} key yet. Add one with: "
             f"dictation-polish config set-api {name}")
    return _changed(f"Now using {args.model} ({settings.PROVIDERS[name].title}).")


def cmd_add_model(args: argparse.Namespace) -> int:
    from . import settings

    cfg, p = cfgmod.load(), settings.provider(args.provider)
    if not args.no_check:
        result = settings.check(cfg, p.name, model=args.model)
        if not result.ok:
            _err(f"{args.model}: {result.message}. Nothing was changed. To add it anyway, add --no-check")
            return 1
    settings.add_model(cfg, p.name, args.model)
    return _changed(f"{args.model} added. Use it with: dictation-polish config set-model {args.model}")


def cmd_remove_model(args: argparse.Namespace) -> int:
    from . import settings

    cfg = cfgmod.load()
    name = settings.find_model(cfg, args.model)
    done = settings.remove_model(cfg, name, args.model)
    back = f" Show it again with: dictation-polish config add-model {name} {args.model}" if done == "hidden" else ""
    return _changed(f"{args.model} {done}.{back}")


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
    pol.add_argument("--backend", help="openai or deepseek, instead of the configured one")
    pol.add_argument("--model", help="use this model once (a listed model also selects its provider)")
    pol.set_defaults(func=cmd_polish)

    b = sub.add_parser("bench", help="compare the APIs on sample dictations")
    b.add_argument("samples_dir")
    b.add_argument("--backends", help="comma-separated, for example openai,deepseek")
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

    s = sub.add_parser("settings", help="open the settings window")
    s.set_defaults(func=cmd_settings)

    c = sub.add_parser("config", help="show or change settings: API keys and models")
    c.add_argument("--all", action="store_true", help="also print every setting")
    c.set_defaults(func=cmd_config)
    csub = c.add_subparsers(dest="config_command", metavar="COMMAND")

    def add(name: str, func, help_: str, *positional: str) -> argparse.ArgumentParser:
        sp = csub.add_parser(name, help=help_, description=help_)
        for arg in positional:
            sp.add_argument(arg, help="openai or deepseek" if arg == "provider" else None)
        sp.set_defaults(func=func)
        return sp

    add("set-api", cmd_set_api, "save or replace an API key (asks for it)", "provider").add_argument(
        "--no-check", action="store_true", help="save without testing the key")
    add("remove-api", cmd_remove_api, "delete a saved API key", "provider")
    add("check-api", cmd_check_api, "test the saved API keys with one tiny request each").add_argument(
        "provider", nargs="?", help="only this one")
    add("models", cmd_models, "list the models")
    add("set-model", cmd_set_model, "choose the model used for polishing", "model")
    add("add-model", cmd_add_model, "add a model, or show a hidden one again", "provider", "model").add_argument(
        "--no-check", action="store_true", help="add without testing the model")
    add("remove-model", cmd_remove_model, "remove an added model or hide a built-in one", "model")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["run", *(argv or [])])
    from .settings import SettingsError

    try:
        cfgmod.load_env_file()  # API keys for apps started at login
        return args.func(args)
    except cfgmod.ConfigError as e:
        _err(f"config error: {e}")
        return 1
    except SettingsError as e:
        _err(f"error: {e}")
        return 1
    except KeyboardInterrupt:
        return 130
