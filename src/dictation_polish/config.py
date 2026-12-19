"""Configuration: config folder, defaults, loading, and small in-place edits.

The config file is TOML. We read it with ``tomllib`` and never rewrite it
wholesale, so the user's comments survive. Settings changed from the UI
(backend, model, button position) are written with ``set_toml_value``, which
edits a single ``key = value`` line.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "dictation-polish"


def config_dir() -> Path:
    """Per-OS config folder. ``DICTATION_POLISH_HOME`` overrides it (tests, portable use)."""
    override = os.environ.get("DICTATION_POLISH_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_NAME


def default_hotkey() -> str:
    return "<cmd>+<alt>+j" if sys.platform == "darwin" else "<ctrl>+<alt>+j"


# Written to config.toml on first run. Keep it in sync with DEFAULTS below.
DEFAULT_CONFIG_TOML = """\
# dictation-polish 配置文件。修改后重启：dictation-polish stop && dictation-polish run
# API key 放在环境变量里，或同一文件夹的 .env 文件里（OPENAI_API_KEY=sk-... 或 DEEPSEEK_API_KEY=sk-...）。

backend = "openai"               # openai | deepseek；仅供测试：codex-cli | claude-cli | dummy
hotkey = "{hotkey}"
max_chars = 8000
timeout_s = 30

[openai]
model = "gpt-6.2-sol"
reasoning_effort = "low"         # low 对润色足够且最快；空 = 不发送（旧模型如 gpt-4.1）
api_key_env = "OPENAI_API_KEY"   # 也可以写在配置文件夹的 .env 里
base_url = "https://api.openai.com/v1"

[deepseek]
model = "deepseek-flash"         # 或 deepseek-v4-pro
reasoning_effort = "none"        # none = 关闭思考，最快；可选 low | high | max
api_key_env = "DEEPSEEK_API_KEY"
base_url = "https://api.deepseek.com"

# 以下两个后端仅供测试对比（dictation-polish polish --backend / bench）

[codex_cli]
command = "codex"
model = ""                       # 空 = codex 默认模型
reasoning_effort = "low"

[claude_cli]
command = "claude"
model = "haiku"

[ui]
show_button = true
button_position = {{}}             # 自动保存，按屏幕布局区分

[timing]                         # 毫秒；某个应用反应慢时调大
copy_wait = 300
select_all_copy_wait = 1000
paste_restore_delay = 400
key_delay = 30
modifier_release_timeout = 1000

[log]
level = "info"
include_text = false             # 除非开启，否则日志里不写草稿和结果文本
"""

DEFAULTS: dict[str, Any] = {
    "backend": "openai",
    "hotkey": None,  # filled by default_hotkey()
    "max_chars": 8000,
    "timeout_s": 30,
    "openai": {
        "model": "gpt-6.2-sol",
        "reasoning_effort": "low",
        "api_key_env": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1",
    },
    "deepseek": {
        "model": "deepseek-flash",
        "reasoning_effort": "none",
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com",
    },
    "codex_cli": {"command": "codex", "model": "", "reasoning_effort": "low"},
    "claude_cli": {"command": "claude", "model": "haiku"},
    "dummy": {"delay_s": 1.0},
    "ui": {"show_button": True, "button_position": {}},
    "timing": {
        "copy_wait": 300,
        "select_all_copy_wait": 1000,
        "paste_restore_delay": 400,
        "key_delay": 30,
        "modifier_release_timeout": 1000,
    },
    "log": {"level": "info", "include_text": False},
}

BACKEND_SECTIONS = {
    "openai": "openai",
    "deepseek": "deepseek",
    "codex-cli": "codex_cli",
    "claude-cli": "claude_cli",
    "dummy": "dummy",
}

class ConfigError(Exception):
    pass


@dataclass
class Timing:
    copy_wait: float = 0.300
    select_all_copy_wait: float = 1.000
    paste_restore_delay: float = 0.400
    key_delay: float = 0.030
    modifier_release_timeout: float = 1.000

    @classmethod
    def from_ms(cls, d: dict[str, Any]) -> "Timing":
        return cls(**{k: float(d[k]) / 1000.0 for k in cls.__dataclass_fields__ if k in d})


@dataclass
class Config:
    backend: str
    hotkey: str
    max_chars: int
    timeout_s: float
    sections: dict[str, dict[str, Any]]
    ui: dict[str, Any]
    timing: Timing
    log_level: str = "info"
    log_include_text: bool = False
    path: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def backend_section(self, backend: str | None = None) -> dict[str, Any]:
        name = backend or self.backend
        return self.sections.get(BACKEND_SECTIONS.get(name, name), {})

    def backend_model(self, backend: str | None = None) -> str:
        return str(self.backend_section(backend).get("model", "") or "")


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def config_path() -> Path:
    return config_dir() / "config.toml"


def ensure_config_file() -> Path:
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG_TOML.format(hotkey=default_hotkey()), encoding="utf-8")
    return path


def from_dict(data: dict[str, Any], path: Path | None = None) -> Config:
    defaults = copy.deepcopy(DEFAULTS)
    defaults["hotkey"] = default_hotkey()
    merged = _deep_merge(defaults, data)
    backend = str(merged["backend"])
    if backend not in BACKEND_SECTIONS:
        raise ConfigError(
            f"unknown backend {backend!r}; choose one of {', '.join(BACKEND_SECTIONS)}"
        )
    sections = {name: merged[name] for name in BACKEND_SECTIONS.values()}
    try:
        return Config(
            backend=backend,
            hotkey=str(merged["hotkey"]),
            max_chars=int(merged["max_chars"]),
            timeout_s=float(merged["timeout_s"]),
            sections=sections,
            ui=merged["ui"],
            timing=Timing.from_ms(merged["timing"]),
            log_level=str(merged["log"]["level"]),
            log_include_text=bool(merged["log"]["include_text"]),
            path=path,
            raw=merged,
        )
    except (TypeError, ValueError) as e:
        raise ConfigError(f"bad value in config: {e}") from e


def load(path: Path | None = None) -> Config:
    path = path or ensure_config_file()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e
    return from_dict(data, path)


# --- API keys from a .env file -------------------------------------------------

def env_file_path() -> Path:
    return config_dir() / ".env"


def env_file_candidates() -> list[Path]:
    """Where keys may live, first match per key wins. On a Mac ``~/.config`` counts too:
    it is where command-line tools usually look, so people put the file there."""
    paths = [env_file_path()]
    if sys.platform == "darwin" and not os.environ.get("DICTATION_POLISH_HOME"):
        paths.append(Path.home() / ".config" / APP_NAME / ".env")
    return paths


def parse_env_file(text: str) -> dict[str, str]:
    """``KEY=value`` lines; ``#`` comments, ``export`` prefixes and quotes allowed."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key.replace("_", "").isalnum():
            out[key] = value
    return out


# Keys this process took from a .env file, so we can tell them from real
# environment variables, reload them, and not pass them on to child processes.
_from_env_file: dict[str, str] = {}


def load_env_file(path: Path | None = None) -> list[str]:
    """Put keys from the .env file(s) into os.environ, unless already set.

    The app usually starts at login, where shell exports don't apply, so API
    keys can live here instead. Returns the names loaded (never the values).
    """
    loaded = []
    for p in [path] if path else env_file_candidates():
        if not p.is_file():
            continue
        # utf-8-sig: Windows editors may put a BOM before the first key.
        for key, value in parse_env_file(p.read_text(encoding="utf-8-sig")).items():
            if value and not os.environ.get(key):
                os.environ[key] = value
                _from_env_file[key] = value
                loaded.append(key)
    return loaded


def key_is_from_file(name: str) -> bool:
    return name in _from_env_file and os.environ.get(name) == _from_env_file[name]


def reload_env_file() -> None:
    """Read the .env file(s) again after a change; real environment variables stay."""
    for name in list(_from_env_file):
        if key_is_from_file(name):
            del os.environ[name]
    _from_env_file.clear()
    load_env_file()


def child_env() -> dict[str, str]:
    """The environment for another copy of ourselves: it reads the .env file itself."""
    return {k: v for k, v in os.environ.items() if not key_is_from_file(k)}


def write_env_key(name: str, value: str | None) -> None:
    """Set ``name`` in the config folder's .env, or with None remove it from every .env we read.

    Other lines stay as they are. The file is readable only by the user.
    """
    for path in env_file_candidates() if value is None else [env_file_path()]:
        if value is None and not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
        new = None if value is None else f"{name}={value}"
        out: list[str] = []
        for line in lines:
            if name not in parse_env_file(line):
                out.append(line)
            elif new is not None:  # the first occurrence is replaced, later ones are dropped
                out.append(new)
                new = None
        if new is not None:
            out.append(new)
        path.parent.mkdir(parents=True, exist_ok=True)
        path = path.resolve()  # keep a symlinked .env a symlink
        tmp = path.with_name(path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in out))
        os.replace(tmp, path)
    reload_env_file()


# --- small in-place TOML edits ------------------------------------------------

_SECTION_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")


def toml_value(value: Any) -> str:
    """Serialize the few value types we write: str, bool, int/float, list, flat/nested dict."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        items = ", ".join(f"{json.dumps(str(k))} = {toml_value(v)}" for k, v in value.items())
        return "{ " + items + " }"
    raise TypeError(f"can't write {type(value).__name__} to TOML")


def set_toml_value(text: str, section: str | None, key: str, value: Any) -> str:
    """Return ``text`` with ``key`` in ``[section]`` (or top level) set to ``value``.

    Replaces the existing single-line assignment, keeping a trailing comment, or
    appends the key to the section (creating the section if needed).
    """
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    current: str | None = None
    section_end: int | None = None  # index after the last line of the target section
    key_re = re.compile(rf"^(\s*){re.escape(key)}\s*=\s*(.*?)\s*$")
    new_value = toml_value(value)
    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line)
        if m:
            current = m.group(1).strip()
            continue
        if current == section:
            if line.strip():
                section_end = i + 1
            km = key_re.match(line.rstrip("\n"))
            if km:
                comment = _trailing_comment(km.group(2))
                pad = "  " if comment else ""
                lines[i] = f"{km.group(1)}{key} = {new_value}{pad}{comment}\n"
                return "".join(lines)
    assignment = f"{key} = {new_value}\n"
    if section is None:
        # Top-level keys must come before the first section header.
        first_header = next((i for i, l in enumerate(lines) if _SECTION_RE.match(l)), len(lines))
        lines.insert(first_header, assignment)
        return "".join(lines)
    if section_end is None:
        header_idx = next(
            (i for i, l in enumerate(lines)
             if (m := _SECTION_RE.match(l)) and m.group(1).strip() == section),
            None,
        )
        if header_idx is None:
            if lines and lines[-1].strip():
                lines.append("\n")
            lines += [f"[{section}]\n", assignment]
            return "".join(lines)
        section_end = header_idx + 1
    lines.insert(section_end, assignment)
    return "".join(lines)


def _trailing_comment(value_part: str) -> str:
    """Find a ``# comment`` after a value, ignoring ``#`` inside strings."""
    in_str: str | None = None
    escaped = False
    for i, ch in enumerate(value_part):
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\" and in_str == '"':
                escaped = True
            elif ch == in_str:
                in_str = None
        elif ch in "\"'":
            in_str = ch
        elif ch == "#":
            return value_part[i:].rstrip()
    return ""


def update_config_file(path: Path, section: str | None, key: str, value: Any) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    new_text = set_toml_value(text, section, key, value)
    tomllib.loads(new_text)  # never write a file we can't read back
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, path)
