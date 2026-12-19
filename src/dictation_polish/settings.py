"""What the settings can do: API keys, models, hotkey, start at login.

The CLI (``dictation-polish config ...``), the settings window and the
right-click menu all go through this module, so they can't behave differently.
Functions that change something write it to disk and update ``cfg``; call
``apply()`` afterwards so a running app picks it up.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from . import config as cfgmod, instance
from .backends.base import BackendError
from .backends.errors import short_error
from .backends.openai import DeepSeekBackend, OpenAIBackend
from .config import Config
from .platform import os_module
from .platform.base import NAMED_KEYS, parse_hotkey
from .prompt.build import Request

CHECK_TIMEOUT_S = 20


class SettingsError(Exception):
    """The change isn't possible; the message is shown to the user."""


@dataclass(frozen=True)
class Provider:
    name: str
    title: str
    backend: type[OpenAIBackend]
    models: tuple[str, ...]  # built in: can be hidden, not removed
    key_url: str


PROVIDERS = {p.name: p for p in (
    Provider("openai", "OpenAI", OpenAIBackend, ("gpt-6.2-sol", "gpt-6.3-astra"),
             "https://platform.openai.com/api-keys"),
    Provider("deepseek", "DeepSeek", DeepSeekBackend, ("deepseek-flash",),
             "https://platform.deepseek.com/api_keys"),
)}


def provider(name: str) -> Provider:
    try:
        return PROVIDERS[name.lower()]
    except KeyError:
        raise SettingsError(f"unknown provider {name!r}; choose {' or '.join(PROVIDERS)}") from None


def apply() -> str | None:
    """Tell a running app to read its settings again. None if it isn't running."""
    return instance.send_command("reload")


def _save(cfg: Config, section: str | None, key: str, value: object) -> None:
    path = cfg.path or cfgmod.ensure_config_file()
    cfgmod.update_config_file(path, section, key, value)


# --- API keys -------------------------------------------------------------------

@dataclass(frozen=True)
class KeyInfo:
    source: str  # "none", "file" (our .env) or "environment"
    hint: str = ""  # the last characters, never the whole key
    saved: bool = False  # in our .env, even if the environment comes first

    def __bool__(self) -> bool:
        return self.source != "none"


def key_name(cfg: Config, name: str) -> str:
    return cfg.sections[name].get("api_key_env") or PROVIDERS[name].backend.default_key_env


def key_info(cfg: Config, name: str) -> KeyInfo:
    env = key_name(cfg, name)
    value = os.environ.get(env)
    if not value:
        return KeyInfo("none")
    hint = "…" + value[-4:] if len(value) >= 12 else ""
    if cfgmod.key_is_from_file(env):
        return KeyInfo("file", hint, saved=True)
    return KeyInfo("environment", hint, saved=cfgmod.env_file_has(env))


def environment_note(cfg: Config, name: str) -> str:
    return (f"{key_name(cfg, name)} is also set in the environment and comes first there. The saved key is used "
            "where it isn't set, for example when the app starts at login.")


def clean_key(text: str) -> str:
    key = text.strip().strip("\"'")
    if not key:
        raise SettingsError("the key is empty")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise SettingsError("that doesn't look like an API key: it has spaces or unusual characters")
    return key


def set_key(cfg: Config, name: str, key: str) -> bool:
    """Save a key. Returns True if this provider was also made the active one, because the
    active one has no key.

    A variable in the environment is no reason to refuse: one exported in a shell
    doesn't exist for the app when it starts at login."""
    cfgmod.write_env_key(key_name(cfg, name), clean_key(key))
    if cfg.backend in PROVIDERS and not key_info(cfg, cfg.backend):
        set_model(cfg, name, cfg.backend_model(name))
        return True
    return False


def remove_key(cfg: Config, name: str) -> None:
    info = key_info(cfg, name)
    if not info.saved:
        if info:
            raise SettingsError(f"{key_name(cfg, name)} is set in your system environment; remove it there")
        raise SettingsError(f"no {PROVIDERS[name].title} key is saved")
    cfgmod.write_env_key(key_name(cfg, name), None)


@dataclass(frozen=True)
class Check:
    label: str  # "" when it works, else one of backends.errors.ERROR_LABELS
    message: str

    @property
    def ok(self) -> bool:
        return not self.label

    @property
    def key_accepted(self) -> bool:
        """The service knows the key, even if this request didn't go through."""
        return self.ok or self.label in ("No quota", "Rate limited", "Bad model")


_MESSAGES = {
    "No API key": "no key is saved",
    "Bad API key": "the key was rejected",
    "No quota": "the key is valid, but the account has no credit left",
    "Rate limited": "the key is valid, but there were too many requests; try again in a minute",
    "Bad model": "this model doesn't exist, or your key can't use it",
    "Timed out": "no answer in time",
    "Offline": "can't connect; check your internet connection",
}


def check(cfg: Config, name: str, model: str | None = None, key: str | None = None) -> Check:
    """One tiny real request. ``key`` tests a key that isn't saved yet. Blocks for a few seconds."""
    section = {**cfg.sections[name], "model": model or cfg.backend_model(name)}
    backend = PROVIDERS[name].backend(section, CHECK_TIMEOUT_S, None, key=key)
    request = Request(system="Reply with the single word OK.", user="OK", max_tokens=256)
    try:
        backend.call(request)
    except BackendError as e:
        if "cut off (length)" in str(e):  # it answered, just at length
            return Check("", "works")
        label = short_error(str(e))
        return Check(label, _MESSAGES.get(label, str(e)))
    return Check("", "works")


# --- models ---------------------------------------------------------------------

@dataclass(frozen=True)
class Model:
    name: str
    builtin: bool
    hidden: bool
    active: bool  # used for polishing now


def models(cfg: Config, name: str) -> list[Model]:
    section = cfg.sections[name]
    names = list(dict.fromkeys([*PROVIDERS[name].models, *section.get("extra_models", []),
                                *filter(None, [cfg.backend_model(name)])]))
    hidden = set(section.get("hidden_models", [])) - {cfg.backend_model(name)}
    return [Model(m, m in PROVIDERS[name].models, m in hidden,
                  cfg.backend == name and m == cfg.backend_model(name)) for m in names]


def find_model(cfg: Config, model: str) -> str:
    """The provider that lists this model."""
    for name in PROVIDERS:
        if any(m.name == model for m in models(cfg, name)):
            return name
    raise SettingsError(f"unknown model {model!r}; add it first: dictation-polish config add-model PROVIDER {model}")


def backend_for_model(cfg: Config, model: str) -> str:
    """The backend to try a model on: the active one, unless only another provider lists the model."""
    if cfg.backend not in PROVIDERS or any(m.name == model for m in models(cfg, cfg.backend)):
        return cfg.backend
    try:
        return find_model(cfg, model)
    except SettingsError:
        return cfg.backend  # not in any list: may still be a model of the active provider


def _set_list(cfg: Config, name: str, key: str, values: list[str]) -> None:
    if values != cfg.sections[name].get(key, []):
        _save(cfg, name, key, values)
        cfg.sections[name][key] = values


def add_model(cfg: Config, name: str, model: str) -> None:
    """Add a model to the list, or show a hidden one again."""
    model = model.strip()
    if not model or any(ch.isspace() for ch in model):
        raise SettingsError("a model name can't be empty or contain spaces")
    section = cfg.sections[name]
    known = {m.name: m for m in models(cfg, name)}
    if model in known and not known[model].hidden:
        raise SettingsError(f"{model} is already in the list")
    _set_list(cfg, name, "hidden_models", [m for m in section.get("hidden_models", []) if m != model])
    if model not in known:
        _set_list(cfg, name, "extra_models", [*section.get("extra_models", []), model])


def remove_model(cfg: Config, name: str, model: str) -> str:
    """Remove an added model or hide a built-in one. Returns "removed" or "hidden"."""
    listed = models(cfg, name)
    found = next((m for m in listed if m.name == model and not m.hidden), None)
    if found is None:
        raise SettingsError(f"{model} is not in the {PROVIDERS[name].title} list")
    if found.active:
        raise SettingsError(f"{model} is in use; choose another model first")
    others = [m.name for m in listed if not m.hidden and m.name != model]
    if not others:
        raise SettingsError(f"{model} is the only {PROVIDERS[name].title} model left")
    if model == cfg.backend_model(name):  # the choice of a provider that isn't active
        _save(cfg, name, "model", others[0])
        cfg.sections[name]["model"] = others[0]
    section = cfg.sections[name]
    if found.builtin:
        _set_list(cfg, name, "hidden_models", [*section.get("hidden_models", []), model])
        return "hidden"
    _set_list(cfg, name, "extra_models", [m for m in section.get("extra_models", []) if m != model])
    return "removed"


def set_model(cfg: Config, name: str, model: str) -> None:
    """Use this provider and model for polishing."""
    old, extra = cfg.backend_model(name), cfg.sections[name].get("extra_models", [])
    if old and old != model and old not in (*PROVIDERS[name].models, *extra):
        _set_list(cfg, name, "extra_models", [*extra, old])  # set by hand in config.toml: keep it listed
    _save(cfg, None, "backend", name)
    _save(cfg, name, "model", model)
    cfg.backend = name
    cfg.sections[name]["model"] = model


# --- general ----------------------------------------------------------------------

_KEY_TITLES = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Cmd"}


def pretty_hotkey(spec: str) -> str:
    """``"<ctrl>+<alt>+j"`` -> ``"Ctrl+Alt+J"``. A bad hotkey from config.toml comes back as it is."""
    try:
        mods, main = parse_hotkey(spec)
    except ValueError:
        return spec
    return "+".join([t for m, t in _KEY_TITLES.items() if m in mods] + [main.title().replace("_", "")])


def set_hotkey(cfg: Config, text: str) -> None:
    """Accepts ``Ctrl+Alt+J`` as well as ``<ctrl>+<alt>+j``."""
    try:
        mods, main = parse_hotkey(text.replace(" ", ""))
    except ValueError:
        mods, main = frozenset(), ""
    if not mods - {"shift"}:  # Shift alone would fire while typing capitals
        raise SettingsError("use Ctrl, Alt or Cmd plus one key, for example Ctrl+Alt+J")
    if not (len(main) == 1 and main.isascii() and main.isalnum()) and main not in NAMED_KEYS:
        raise SettingsError(f"{main!r} can't be used; choose a letter, a digit, F1 to F12 or a key such as Space or Home")
    if "shift" in mods and main.isdigit():  # X11 reports Shift+1 as "!"
        raise SettingsError("Shift doesn't work together with a digit; choose a letter or F1 to F12")
    spec = "+".join([f"<{m}>" for m in _KEY_TITLES if m in mods] + [main if len(main) == 1 else f"<{main}>"])
    _save(cfg, None, "hotkey", spec)
    cfg.hotkey = spec


def set_show_button(cfg: Config, on: bool) -> None:
    _save(cfg, "ui", "show_button", on)
    cfg.ui["show_button"] = on


def start_at_login() -> bool:
    return os_module().autostart_enabled()


def set_start_at_login(on: bool) -> None:
    os_module().autostart(on)
