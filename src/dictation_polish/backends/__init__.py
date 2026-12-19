"""Model backends. Each exposes ``polish(text, cancel) -> str``."""

from __future__ import annotations

from typing import Callable

from .. import config as cfg
from ..prompt.build import Request, build_request, load_glossary, polish_rules
from .base import Backend, BackendError, Cancelled

__all__ = ["Backend", "BackendError", "Cancelled", "create"]


def request_builder(config_dir=None) -> Callable[[str], Request]:
    """Returns draft -> Request. The glossary and a custom polish.md are re-read on each call,
    so edits apply at once."""
    directory = config_dir or cfg.config_dir()

    def build(draft: str) -> Request:
        return build_request(draft, load_glossary(directory), polish_rules(directory))

    return build


def create(name: str, config: cfg.Config) -> Backend:
    build = request_builder()
    section = config.backend_section(name)
    if name == "openai":
        from .openai import OpenAIBackend
        return OpenAIBackend(section, config.timeout_s, build)
    if name == "deepseek":
        from .openai import DeepSeekBackend
        return DeepSeekBackend(section, config.timeout_s, build)
    if name == "codex-cli":
        from .cli import CodexCliBackend
        return CodexCliBackend(section, config.timeout_s, build)
    if name == "claude-cli":
        from .cli import ClaudeCliBackend
        return ClaudeCliBackend(section, config.timeout_s, build)
    if name == "dummy":
        from .dummy import DummyBackend
        return DummyBackend(section, config.timeout_s, build)
    raise BackendError(f"unknown backend {name!r}")
