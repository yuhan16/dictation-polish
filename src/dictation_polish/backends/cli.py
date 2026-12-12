"""Backends that run an agent CLI with its own subscription login.

Never read a CLI's stored token and call an API with it: subscription logins
are used only through the CLIs themselves.
"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any

from .base import BackendError, clean_env, run_subprocess, tail, temp_workdir


def _resolve(command: str) -> str:
    found = shutil.which(command)
    if not found:
        raise BackendError(f"command not found: {command}")
    return found


class CodexCliBackend:
    name = "codex-cli"

    def __init__(self, section: dict[str, Any], timeout: float, build: Any):
        self.command = section.get("command") or "codex"
        self.model = section.get("model") or ""
        self.reasoning_effort = section.get("reasoning_effort") or "low"
        self.timeout = timeout
        self._build = build

    def argv(self, workdir: str, out_file: str) -> list[str]:
        argv = [
            _resolve(self.command), "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox", "read-only",
            "--color", "never",
            "-C", workdir,
            "-c", f'model_reasoning_effort="{self.reasoning_effort}"',
            "-o", out_file,
        ]
        if self.model:
            argv += ["-m", self.model]
        argv.append("-")  # prompt from stdin
        return argv

    def polish(self, text: str, cancel: threading.Event) -> str:
        req = self._build(text)
        with temp_workdir() as workdir:
            out_file = str(Path(workdir) / "last-message.txt")
            code, stdout, stderr = run_subprocess(
                self.argv(workdir, out_file), req.combined(), cancel, self.timeout,
                env=clean_env(), cwd=workdir,
            )
            if code != 0:
                detail = stderr or stdout
                if "model_not_found" in detail or "model is not supported" in detail:
                    raise BackendError(
                        "codex: this login can't use the configured model; set [codex_cli] model "
                        "(see `codex debug models` for the ones it can use)"
                    )
                raise BackendError(f"codex exited with {code}: {tail(detail)}")
            try:
                return Path(out_file).read_text(encoding="utf-8")
            except FileNotFoundError:
                return stdout


class ClaudeCliBackend:
    name = "claude-cli"

    def __init__(self, section: dict[str, Any], timeout: float, build: Any):
        self.command = section.get("command") or "claude"
        self.model = section.get("model") or "haiku"
        self.timeout = timeout
        self._build = build

    def argv(self, system: str) -> list[str]:
        return [
            _resolve(self.command), "-p",
            "--model", self.model,
            "--tools", "",                 # no tools at all
            "--system-prompt", system,     # replaces Claude Code's agent prompt
            "--no-session-persistence",
            "--strict-mcp-config",         # no MCP servers
            "--disable-slash-commands",
            "--output-format", "text",
        ]

    def polish(self, text: str, cancel: threading.Event) -> str:
        req = self._build(text)
        # CLAUDECODE is set when we run inside a Claude Code session; drop it so
        # the child behaves like a normal top-level run.
        env = clean_env(("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"))
        with temp_workdir() as workdir:
            code, stdout, stderr = run_subprocess(
                self.argv(req.system), req.user, cancel, self.timeout, env=env, cwd=workdir,
            )
        if code != 0:
            raise BackendError(f"claude exited with {code}: {tail(stderr or stdout)}")
        return stdout
