"""Keys, models and the CLI commands around them."""

import io
import os
import sys

import pytest

from dictation_polish import cli, config, settings
from dictation_polish.settings import Check, SettingsError


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(name, "")  # so monkeypatch restores whatever the test leaves behind
    monkeypatch.setattr(config, "_from_env_file", {})


@pytest.fixture
def cfg(isolated_config_dir):
    return config.load()


def test_key_is_saved_privately_and_other_lines_stay(cfg, isolated_config_dir):
    env = isolated_config_dir / ".env"
    env.write_text("# mine\nOTHER=1\nOPENAI_API_KEY=old\nOPENAI_API_KEY=older\n", encoding="utf-8")
    config.load_env_file()
    settings.set_key(cfg, "openai", "  sk-new-key-abcd\n")
    assert env.read_text("utf-8") == "# mine\nOTHER=1\nOPENAI_API_KEY=sk-new-key-abcd\n"
    assert os.environ["OPENAI_API_KEY"] == "sk-new-key-abcd"
    if sys.platform != "win32":
        assert env.stat().st_mode & 0o777 == 0o600
    info = settings.key_info(cfg, "openai")
    assert (info.source, info.hint) == ("file", "…abcd")
    settings.remove_key(cfg, "openai")
    assert env.read_text("utf-8") == "# mine\nOTHER=1\n"
    assert not settings.key_info(cfg, "openai")
    os.environ.pop("OTHER", None)


def test_environment_key_wins_and_is_left_alone(cfg, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-system")
    assert settings.key_info(cfg, "openai").source == "environment"
    with pytest.raises(SettingsError, match="system environment"):
        settings.set_key(cfg, "openai", "sk-other")
    with pytest.raises(SettingsError, match="system environment"):
        settings.remove_key(cfg, "openai")


def test_saved_keys_are_not_passed_to_child_processes(cfg, monkeypatch):
    # The child would take them for system environment variables.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-from-the-system")
    settings.set_key(cfg, "openai", "sk-saved-in-file")
    env = config.child_env()
    assert "OPENAI_API_KEY" not in env and env["DEEPSEEK_API_KEY"] == "sk-from-the-system"


@pytest.mark.parametrize("bad", ["", "  ", "two words", "sk-键"])
def test_bad_keys_are_refused(bad):
    with pytest.raises(SettingsError):
        settings.clean_key(bad)


def test_first_key_makes_its_provider_active(cfg):
    assert settings.set_key(cfg, "deepseek", "sk-deepseek-1234") is True
    assert config.load().backend == "deepseek"
    assert settings.set_key(cfg, "openai", "sk-openai-1234") is False
    assert config.load().backend == "deepseek"


def test_models_add_hide_show_remove(cfg):
    def names():
        return [(m.name, m.builtin, m.hidden, m.active) for m in settings.models(config.load(), "openai")]

    settings.add_model(cfg, "openai", "my-model")
    assert names() == [("gpt-6.2-sol", True, False, True), ("gpt-6.3-astra", True, False, False),
                       ("my-model", False, False, False)]
    with pytest.raises(SettingsError, match="already"):
        settings.add_model(cfg, "openai", "my-model")
    with pytest.raises(SettingsError, match="in use"):
        settings.remove_model(cfg, "openai", "gpt-6.2-sol")
    settings.set_model(cfg, "openai", "my-model")
    assert settings.remove_model(cfg, "openai", "gpt-6.2-sol") == "hidden"
    assert names()[0] == ("gpt-6.2-sol", True, True, False)
    settings.add_model(cfg, "openai", "gpt-6.2-sol")
    assert names()[0] == ("gpt-6.2-sol", True, False, False)
    settings.set_model(cfg, "openai", "gpt-6.2-sol")
    assert settings.remove_model(cfg, "openai", "my-model") == "removed"
    assert len(names()) == 2
    with pytest.raises(SettingsError, match="only DeepSeek model"):
        settings.remove_model(cfg, "deepseek", "deepseek-flash")


def test_choosing_a_model_works_on_an_old_config(tmp_path):
    """A config.toml written before DeepSeek existed has no [deepseek] section."""
    path = tmp_path / "config.toml"
    path.write_text('backend = "openai"\n\n[openai]\nmodel = "gpt-6.2-sol"\n', encoding="utf-8")
    settings.set_model(config.load(path), "deepseek", "deepseek-flash")
    cfg = config.load(path)
    assert (cfg.backend, cfg.backend_model()) == ("deepseek", "deepseek-flash")
    assert cfg.backend_section()["reasoning_effort"] == "none"
    assert cfg.backend_model("openai") == "gpt-6.2-sol"


def test_hotkey(cfg):
    settings.set_hotkey(cfg, "Ctrl + Shift + F9")
    assert config.load().hotkey == "<ctrl>+<shift>+<f9>"
    assert settings.pretty_hotkey(config.load().hotkey) == "Ctrl+Shift+F9"
    for bad in ("", "j", "Shift+A", "Ctrl+", "Ctrl+A+B"):
        with pytest.raises(SettingsError):
            settings.set_hotkey(cfg, bad)


def test_check_reports_what_is_wrong(cfg, monkeypatch):
    from dictation_polish.backends.base import BackendError
    from dictation_polish.backends.openai import OpenAIBackend

    def answer(error):
        def call(self, request):
            if error:
                raise BackendError(error)
            return "OK"
        monkeypatch.setattr(OpenAIBackend, "call", call)
        return settings.check(cfg, "openai")

    assert answer(None).ok
    assert answer("OpenAI: result was cut off (length)").ok
    r = answer("OpenAI: HTTP 401 Incorrect API key provided")
    assert not r.ok and not r.key_accepted and "rejected" in r.message
    assert answer("DeepSeek: HTTP 402 Insufficient Balance").key_accepted
    assert not answer("OpenAI: network error (no route)").key_accepted


def test_model_without_reasoning_effort_is_retried(monkeypatch):
    import json
    import urllib.error
    from dictation_polish.backends import openai as oa

    bodies = []

    class Reply(io.BytesIO):
        pass

    def fake_urlopen(req, timeout):
        bodies.append(json.loads(req.data))
        if "reasoning_effort" in bodies[-1]:
            detail = json.dumps({"error": {"message": "Unrecognized request argument supplied: reasoning_effort"}})
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(detail.encode()))
        return Reply(json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}).encode())

    monkeypatch.setattr(oa.urllib.request, "urlopen", fake_urlopen)
    assert settings.check(config.from_dict({}), "openai", model="gpt-4.1-mini", key="sk-x").ok
    assert ["reasoning_effort" in b for b in bodies] == [True, False]


# --- CLI --------------------------------------------------------------------------

def run_cli(monkeypatch, *args, stdin=""):
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return cli.main(["config", *args])


def test_cli_set_api_tests_before_saving(cfg, monkeypatch, capsys, isolated_config_dir):
    key = "sk-secret-value-wxyz"
    monkeypatch.setattr(settings, "check", lambda *a, **k: Check("Bad API key", "the key was rejected"))
    assert run_cli(monkeypatch, "set-api", "openai", stdin=key + "\n") == 1
    assert not (isolated_config_dir / ".env").exists()
    monkeypatch.setattr(settings, "check", lambda *a, **k: Check("", "works"))
    assert run_cli(monkeypatch, "set-api", "openai", stdin=key + "\n") == 0
    assert run_cli(monkeypatch) == 0
    assert run_cli(monkeypatch, "check-api") == 0
    captured = capsys.readouterr()
    assert "…wxyz (saved)" in captured.out
    assert key not in captured.out + captured.err


def test_cli_models(cfg, monkeypatch, capsys):
    monkeypatch.setattr(settings, "check", lambda *a, **k: Check("", "works"))
    assert run_cli(monkeypatch, "add-model", "openai", "my-model") == 0
    assert run_cli(monkeypatch, "set-model", "my-model") == 0
    assert run_cli(monkeypatch, "models") == 0
    assert "* my-model" in capsys.readouterr().out
    assert run_cli(monkeypatch, "remove-model", "my-model") == 1
    assert run_cli(monkeypatch, "set-model", "unknown") == 1
    assert run_cli(monkeypatch, "set-api", "nobody") == 1


@pytest.mark.parametrize("active, args, used", [
    ("deepseek", ["--model", "gpt-6.3-astra"], ("openai", "gpt-6.3-astra")),
    ("openai", ["--model", "deepseek-flash"], ("deepseek", "deepseek-flash")),
    ("deepseek", ["--model", "deepseek-v4-pro"], ("deepseek", "deepseek-v4-pro")),  # not listed
    ("deepseek", ["--backend", "openai", "--model", "deepseek-flash"], ("openai", "deepseek-flash")),
    ("codex-cli", ["--model", "gpt-6.2-sol"], ("codex-cli", "gpt-6.2-sol")),
])
def test_polish_model_option_selects_the_provider(cfg, monkeypatch, capsys, active, args, used):
    from dictation_polish import backends

    config.update_config_file(config.ensure_config_file(), None, "backend", active)
    calls = []

    class Fake:
        def polish(self, text, cancel):
            return text

    monkeypatch.setattr(backends, "create",
                        lambda name, c: calls.append((name, c.backend_model(name))) or Fake())
    monkeypatch.setattr(sys, "stdin", io.StringIO("some text"))
    assert cli.main(["polish", *args]) == 0
    assert calls == [used]
    assert config.load().backend == active  # only for this one call


def test_window_draws_every_section(cfg, monkeypatch):
    import tkinter as tk
    from dictation_polish.ui import settings_window, tk_ui

    try:
        app = tk_ui.TkApp()
    except tk.TclError:
        pytest.skip("no display")
    try:
        monkeypatch.setattr(settings, "start_at_login", lambda: False)
        w = settings_window.SettingsWindow(app)
        for has_key in (False, True):
            if has_key:
                settings.set_key(w.cfg, "openai", "sk-window-test-1234")
            for section in settings_window.SECTIONS:
                w.go(section)
                app.root.update()
                assert len(w.body.winfo_children()) > 2
        w.go("Models")
        w.change("model-openai", lambda: (settings.set_model(w.cfg, "openai", "gpt-6.3-astra"), "")[1])
        assert config.load().backend_model() == "gpt-6.3-astra"
    finally:
        app.destroy()
        tk_ui._photos.clear()
        tk_ui._family_cache.clear()
