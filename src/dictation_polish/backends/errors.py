"""Short labels for backend errors, for the button and the settings."""

from __future__ import annotations

ERROR_LABELS = ("No API key", "Bad API key", "No quota", "Timed out", "Rate limited", "Offline",
                "Bad model", "Not installed", "No permission", "Failed")


def short_error(message: str) -> str:
    """A few words for the button; the full message goes to the menu and log."""
    m = message.lower()
    if "is not set" in m or "no credentials" in m:
        return "No API key"
    if "http 401" in m or "api key" in m:
        return "Bad API key"
    if "permission" in m:
        return "No permission"
    if "quota" in m or "http 402" in m:  # 402: DeepSeek's "insufficient balance"
        return "No quota"
    if "timed out" in m or "timeout" in m:
        return "Timed out"
    if "http 429" in m or "rate limit" in m:
        return "Rate limited"
    if "network error" in m or "connection" in m:
        return "Offline"
    if "model" in m and any(k in m for k in ("not found", "not exist", "not supported", "set [")):
        return "Bad model"
    if "command not found" in m:
        return "Not installed"
    return "Failed"
