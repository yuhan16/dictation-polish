"""OpenAI Chat Completions over plain HTTP (standard library only)."""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from typing import Any

from .base import BackendError, run_cancellable


class OpenAIBackend:
    name = "openai"

    def __init__(self, section: dict[str, Any], timeout: float, build: Any):
        self.model = section.get("model") or ""
        self.api_key_env = section.get("api_key_env") or "OPENAI_API_KEY"
        self.base_url = (section.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        # Reasoning models (gpt-5 and later) think before answering; a low effort
        # keeps polishing fast. Empty = don't send it (older models reject it).
        self.reasoning_effort = section.get("reasoning_effort") or ""
        self.timeout = timeout
        self._build = build

    def _call(self, system: str, user: str, max_tokens: int) -> str:
        if not self.model:
            raise BackendError("OpenAI: set [openai] model in config.toml")
        key = os.environ.get(self.api_key_env)
        if not key:
            raise BackendError(f"OpenAI: environment variable {self.api_key_env} is not set")
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_completion_tokens": max_tokens,
        }
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
            except Exception:
                pass
            raise BackendError(f"OpenAI: HTTP {e.code} {detail}".strip()) from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise BackendError(f"OpenAI: network error ({e})") from e
        try:
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise BackendError("OpenAI: result was cut off (length)")
            return choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise BackendError("OpenAI: unexpected response") from e

    def polish(self, text: str, cancel: threading.Event) -> str:
        r = self._build(text)
        return run_cancellable(lambda: self._call(r.system, r.user, r.max_tokens), cancel, self.timeout + 5)
