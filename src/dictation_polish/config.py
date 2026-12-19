"""Configuration: config folder, defaults, loading, and small in-place edits.

The config file is TOML. We read it with ``tomllib`` and never rewrite it
wholesale, so the user's comments survive. Settings changed from the UI
(backend, model, button position) are written with ``set_toml_value``, which
edits a single ``key = value`` line.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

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


# Written to config.toml on first run. It is also where every default comes from.
DEFAULT_CONFIG_TOML = """\
# dictation-polish 配置文件。修改后重启：dictation-polish stop && dictation-polish run
# API key 放在环境变量里，或同一文件夹的 .env 文件里（OPENAI_API_KEY=sk-... 或 DEEPSEEK_API_KEY=sk-...）。

backend = "openai"               # openai | deepseek；dummy 仅供测试，不请求模型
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

BACKENDS = ("openai", "deepseek", "dummy")  # each has a section of the same name
REMOVED_BACKENDS = ("codex-cli", "claude-cli")


class ConfigError(Exception):
    pass


@dataclass
class Timing:
    copy_wait: float
    select_all_copy_wait: float
    paste_restore_delay: float
    key_delay: float
    modifier_release_timeout: float

    @classmethod
    def from_ms(cls, d: dict[str, Any]) -> "Timing":
        return cls(**{k: float(d[k]) / 1000.0 for k in cls.__dataclass_fields__})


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
        return self.sections[backend or self.backend]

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


def read_text(path: Path) -> str:
    """A text file from the config folder. Windows editors may put a BOM in front."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not UTF-8 text; save it again with the encoding UTF-8") from None


def _default_toml() -> str:
    return DEFAULT_CONFIG_TOML.format(hotkey=default_hotkey())


def ensure_config_file() -> Path:
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_default_toml(), encoding="utf-8")
    return path


def from_dict(data: dict[str, Any], path: Path | None = None) -> Config:
    merged = _deep_merge(tomllib.loads(_default_toml()), data)
    if merged["backend"] in REMOVED_BACKENDS:
        log.warning("the backend %s was removed; using openai instead", merged["backend"])
        merged["backend"] = "openai"
    backend = str(merged["backend"])
    if backend not in BACKENDS:
        raise ConfigError(
            f"unknown backend {backend!r}; choose one of {', '.join(BACKENDS)}"
        )
    sections = {name: merged.setdefault(name, {}) for name in BACKENDS}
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
        data = tomllib.loads(read_text(path))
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
        if value[:1] in ("'", '"') and (end := value.find(value[0], 1)) > 0:
            value = value[1:end]  # what follows can only be a comment
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key.replace("_", "").isalnum():
            out[key] = value
    return out


def saved_key(name: str) -> str:
    """The value from the .env file(s), or ""."""
    for path in env_file_candidates():
        if path.is_file() and (value := parse_env_file(read_text(path)).get(name)):
            return value
    return ""


def api_key(name: str) -> str:
    """The environment first, then .env: the app started at login doesn't see shell exports."""
    return os.environ.get(name, "").strip() or saved_key(name)


def write_env_key(name: str, value: str | None) -> None:
    """Set ``name`` in the config folder's .env, or with None remove it from every .env we read.

    Other lines stay as they are. The file is readable only by the user.
    """
    for path in env_file_candidates() if value is None else [env_file_path()]:
        if value is None and not path.is_file():
            continue
        lines = read_text(path).splitlines() if path.is_file() else []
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

    Replaces the existing assignment, keeping a trailing comment, or appends the
    key to the section (creating the section if needed).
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
                last = _last_line_of_value(lines, i)
                comment = _trailing_comment(km.group(2) if last == i else lines[last])
                pad = "  " if comment else ""
                lines[i:last + 1] = [f"{km.group(1)}{key} = {new_value}{pad}{comment}\n"]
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


def _last_line_of_value(lines: list[str], first: int) -> int:
    """An array may continue over several lines: the value ends where the TOML is complete."""
    for last in range(first, len(lines)):
        try:
            tomllib.loads("".join(lines[first:last + 1]))
            return last
        except tomllib.TOMLDecodeError:
            pass
    return first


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
    path = path.resolve()  # keep a symlinked config.toml a symlink
    new_text = set_toml_value(read_text(path) if path.exists() else "", section, key, value)
    try:
        tomllib.loads(new_text)  # never write a file we can't read back
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"could not change {key} in {path} ({e}); please edit it by hand") from e
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, path)
