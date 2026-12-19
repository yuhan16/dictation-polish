import http.client
import io
import threading
import time

import pytest

from dictation_polish import backends, config
from dictation_polish.backends.base import BackendError, Cancelled, run_cancellable

def make(name, **section):
    data = {}
    if section:
        data[name] = section
    cfg = config.from_dict({"backend": name, "timeout_s": 5, **data})
    return backends.create(name, cfg)


def test_run_cancellable_returns_value_and_errors():
    ev = threading.Event()
    assert run_cancellable(lambda: 42, ev, 1) == 42
    with pytest.raises(ValueError):
        run_cancellable(lambda: (_ for _ in ()).throw(ValueError("x")), ev, 1)


def test_run_cancellable_cancel_and_timeout():
    ev = threading.Event()
    threading.Timer(0.1, ev.set).start()
    t = time.monotonic()
    with pytest.raises(Cancelled):
        run_cancellable(lambda: time.sleep(3), ev, 5)
    assert time.monotonic() - t < 1
    with pytest.raises(BackendError, match="timed out"):
        run_cancellable(lambda: time.sleep(3), threading.Event(), 0.2)


def test_dummy_backend():
    b = make("dummy", delay_s=0)
    assert b.polish("um  hello, 嗯，世界", threading.Event()) == "hello, 世界"


def test_openai_needs_model_and_key(monkeypatch):
    with pytest.raises(BackendError, match="model"):
        make("openai", model="").polish("x", threading.Event())
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(BackendError, match="OPENAI_API_KEY"):
        make("openai", model="some-model").polish("x", threading.Event())


class _FakeHTTP:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        import json
        return json.dumps(self.payload).encode()


def test_openai_request_body(monkeypatch):
    import json
    from dictation_polish.backends import openai as oa

    seen = {}

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data)
        seen["auth"] = req.get_header("Authorization")
        return _FakeHTTP({"choices": [{"finish_reason": "stop", "message": {"content": "Polished."}}]})

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(oa.urllib.request, "urlopen", fake_urlopen)
    assert make("openai").polish("um draft", threading.Event()) == "Polished."
    body = seen["body"]
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert body["model"] == "gpt-6.2-sol"
    assert body["reasoning_effort"] == "low"
    assert "temperature" not in body
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["content"].endswith("<draft>\num draft\n</draft>")

    make("openai", model="gpt-4.1-mini", reasoning_effort="").polish("x", threading.Event())
    assert "reasoning_effort" not in seen["body"]


def test_deepseek_request_body(monkeypatch):
    import json
    from dictation_polish.backends import openai as oa

    seen = {}
    reply = {"choices": [{"finish_reason": "stop", "message": {"content": "Polished."}}]}

    def fake_urlopen(req, timeout):
        seen.update(url=req.full_url, body=json.loads(req.data), auth=req.get_header("Authorization"))
        return _FakeHTTP(reply)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    monkeypatch.setattr(oa.urllib.request, "urlopen", fake_urlopen)
    assert make("deepseek").polish("um draft", threading.Event()) == "Polished."
    assert seen["url"] == "https://api.deepseek.com/chat/completions"
    assert seen["auth"] == "Bearer sk-ds"
    assert seen["body"]["model"] == "deepseek-flash"
    assert seen["body"]["reasoning_effort"] == "none"  # thinking off
    assert seen["body"]["max_tokens"] > 0 and "max_completion_tokens" not in seen["body"]

    reply["choices"][0]["finish_reason"] = "insufficient_system_resource"
    with pytest.raises(BackendError, match="DeepSeek: result was cut off"):
        make("deepseek").polish("um draft", threading.Event())


def test_missing_key_names_the_file_to_edit(isolated_config_dir, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(BackendError) as e:
        make("deepseek").polish("x", threading.Event())
    assert "DEEPSEEK_API_KEY is not set" in str(e.value)
    assert str(isolated_config_dir / ".env") in str(e.value)


@pytest.mark.parametrize("error, shown", [
    (b"<html>Please log in</html>", "login page"),  # a Wi-Fi login page answers with 200
    (b"\xff\xfe", "login page"),
    (http.client.RemoteDisconnected("closed"), "network error"),
    (http.client.IncompleteRead(b""), "network error"),
    (ConnectionResetError("reset"), "network error"),
    (ValueError("Invalid header value b'Bearer sk-secret'"), "login page"),
])
def test_broken_replies_are_backend_errors(monkeypatch, error, shown):
    from dictation_polish.backends import openai as oa

    def fake_urlopen(req, timeout):
        if isinstance(error, Exception):
            raise error
        return io.BytesIO(error)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setattr(oa.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(BackendError, match=shown) as e:
        make("openai").polish("x", threading.Event())
    assert "sk-secret" not in str(e.value)


def test_bad_base_url(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with pytest.raises(BackendError, match="base_url"):
        make("openai", base_url="api.openai.com/v1").polish("x", threading.Event())


def test_unknown_deepseek_model_is_named():
    from dictation_polish.backends.errors import short_error

    assert short_error("DeepSeek: HTTP 400 The supported API model names are deepseek-flash, "
                       "deepseek-v4-pro, but you passed old.") == "Bad model"
