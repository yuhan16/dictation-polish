import sys
import textwrap
import threading
import time

import pytest

from dictation_polish import backends, config
from dictation_polish.backends.base import BackendError, Cancelled, run_cancellable

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake CLIs are POSIX scripts")


def fake_cli(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def make(name, **section):
    data = {}
    if section:
        data[config.BACKEND_SECTIONS[name]] = section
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


def test_codex_cli_reads_last_message_file_and_scrubs_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    cmd = fake_cli(tmp_path, "codex", """
        import os, sys
        args = sys.argv[1:]
        prompt = sys.stdin.read()
        assert args[0] == "exec" and args[-1] == "-"
        assert "--sandbox" in args and args[args.index("--sandbox") + 1] == "read-only"
        assert "OPENAI_API_KEY" not in os.environ
        assert "<draft>" in prompt and "Output only the polished text." in prompt
        out = args[args.index("-o") + 1]
        open(out, "w").write("Polished by codex.")
        print("lots of agent log noise", file=sys.stderr)
    """)
    b = make("codex-cli", command=cmd)
    assert b.polish("um draft", threading.Event()) == "Polished by codex."


def test_claude_cli_passes_system_prompt_and_stdin(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("CLAUDECODE", "1")
    cmd = fake_cli(tmp_path, "claude", """
        import os, sys
        args = sys.argv[1:]
        assert args[0] == "-p"
        assert args[args.index("--tools") + 1] == ""
        assert "Output only the polished text." in args[args.index("--system-prompt") + 1]
        assert "ANTHROPIC_API_KEY" not in os.environ and "CLAUDECODE" not in os.environ
        data = sys.stdin.read()
        assert data.startswith("Polish the dictated text")
        print("Polished by claude.")
    """)
    b = make("claude-cli", command=cmd)
    assert b.polish("um draft", threading.Event()).strip() == "Polished by claude."


def test_cli_failure_reports_stderr(tmp_path):
    cmd = fake_cli(tmp_path, "claude", """
        import sys
        sys.stdin.read()
        print("not logged in", file=sys.stderr)
        sys.exit(3)
    """)
    with pytest.raises(BackendError, match="exited with 3: not logged in"):
        make("claude-cli", command=cmd).polish("x", threading.Event())


def test_cli_cancel_kills_process(tmp_path):
    marker = tmp_path / "still-running"
    cmd = fake_cli(tmp_path, "claude", f"""
        import sys, time
        sys.stdin.read()
        time.sleep(1.5)
        open({str(marker)!r}, "w").write("x")
    """)
    ev = threading.Event()
    threading.Timer(0.2, ev.set).start()
    with pytest.raises(Cancelled):
        make("claude-cli", command=cmd).polish("x", ev)
    time.sleep(2)
    assert not marker.exists()


def test_missing_command():
    with pytest.raises(BackendError, match="command not found"):
        make("codex-cli", command="definitely-not-a-command-xyz").polish("x", threading.Event())


def test_openai_needs_model_and_key(monkeypatch):
    with pytest.raises(BackendError, match="model"):
        make("openai", model="").polish("x", threading.Event())
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(BackendError, match="OPENAI_API_KEY"):
        make("openai", model="some-model").polish("x", threading.Event())


def test_codex_model_not_found_hint(tmp_path):
    cmd = fake_cli(tmp_path, "codex", """
        import sys
        sys.stdin.read()
        print('ERROR: {"error":{"code":"model_not_found"}}', file=sys.stderr)
        sys.exit(1)
    """)
    with pytest.raises(BackendError, match=r"set \[codex_cli\] model"):
        make("codex-cli", command=cmd).polish("x", threading.Event())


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
