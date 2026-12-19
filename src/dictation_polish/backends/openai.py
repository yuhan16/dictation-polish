"""OpenAI and DeepSeek: the same Chat Completions request over plain HTTP (standard library only)."""

from __future__ import annotations

import http.client
import json
import logging
import os
import threading
import urllib.error
import urllib.request
from typing import Any

from ..config import env_file_path
from .base import BackendError, run_cancellable

log = logging.getLogger(__name__)


class OpenAIBackend:
    name = "openai"
    label = "OpenAI"
    default_key_env = "OPENAI_API_KEY"
    default_base_url = "https://api.openai.com/v1"
    max_tokens_param = "max_completion_tokens"

    def __init__(self, section: dict[str, Any], timeout: float, build: Any, key: str | None = None):
        self._key = key  # None: read the environment at each call
        self.model = section.get("model") or ""
        self.api_key_env = section.get("api_key_env") or self.default_key_env
        self.base_url = (section.get("base_url") or self.default_base_url).rstrip("/")
        # Reasoning models (gpt-5 and later) think before answering; a low effort
        # keeps polishing fast. Empty = don't send it (older models reject it).
        self.reasoning_effort = section.get("reasoning_effort") or ""
        self.timeout = timeout
        self._build = build

    def _call(self, system: str, user: str, max_tokens: int) -> str:
        if not self.model:
            raise BackendError(f"{self.label}: set [{self.name}] model in config.toml")
        key = (self._key or os.environ.get(self.api_key_env) or "").strip()
        if not key:
            raise BackendError(f"{self.label}: {self.api_key_env} is not set. "
                               f"Put {self.api_key_env}=... in {env_file_path()}")
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            self.max_tokens_param: max_tokens,
        }
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if not self.base_url.startswith(("https://", "http://")):
            raise BackendError(f"{self.label}: [{self.name}] base_url must start with https://")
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
                detail = str(json.loads(e.read().decode("utf-8"))["error"]["message"] or "")
            except Exception:
                pass
            if e.code == 400 and "reasoning_effort" in body and "reasoning_effort" in detail:
                # Older models such as gpt-4.1 don't take it: go on without, also next time.
                log.warning("%s: %s doesn't accept reasoning_effort=%s; sending none",
                            self.label, self.model, self.reasoning_effort)
                self.reasoning_effort = ""
                return self._call(system, user, max_tokens)
            raise BackendError(f"{self.label}: HTTP {e.code} {detail}".strip()) from e
        except (OSError, http.client.HTTPException) as e:  # URLError, timeouts, dropped connections
            raise BackendError(f"{self.label}: network error ({e})") from e
        except ValueError as e:  # not JSON. Without the details: they could hold the key.
            raise BackendError(f"{self.label}: the reply can't be read; a proxy or a Wi-Fi login page "
                               "may be in the way") from e
        try:
            choice = data["choices"][0]
            reason = choice.get("finish_reason")
            if reason not in ("stop", None):  # length, content_filter, ...: the text may be incomplete
                raise BackendError(f"{self.label}: result was cut off ({reason})")
            return choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise BackendError(f"{self.label}: unexpected response") from e

    def call(self, r: Any) -> str:
        """Send one ``prompt.build.Request`` and wait for the answer."""
        return self._call(r.system, r.user, r.max_tokens)

    def polish(self, text: str, cancel: threading.Event) -> str:
        r = self._build(text)
        return run_cancellable(lambda: self.call(r), cancel, self.timeout + 5)


class DeepSeekBackend(OpenAIBackend):
    """Same request format. ``reasoning_effort = "none"`` turns DeepSeek's thinking off;
    leaving it out would turn thinking on at high effort, which is slow."""

    name = "deepseek"
    label = "DeepSeek"
    default_key_env = "DEEPSEEK_API_KEY"
    default_base_url = "https://api.deepseek.com"
    max_tokens_param = "max_tokens"
