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
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def cfg(isolated_config_dir):
    return config.load()


def test_key_is_saved_privately_and_other_lines_stay(cfg, isolated_config_dir):
    env = isolated_config_dir / ".env"
    env.write_text("# mine\nOTHER=1\nOPENAI_API_KEY=old\nOPENAI_API_KEY=older\n", encoding="utf-8")
    settings.set_key(cfg, "openai", "  sk-new-key-abcd\n")
    assert env.read_text("utf-8") == "# mine\nOTHER=1\nOPENAI_API_KEY=sk-new-key-abcd\n"
    assert config.api_key("OPENAI_API_KEY") == "sk-new-key-abcd"
    if sys.platform != "win32":
        assert env.stat().st_mode & 0o777 == 0o600
    info = settings.key_info(cfg, "openai")
    assert (info.source, info.hint) == ("file", "…abcd")
    settings.remove_key(cfg, "openai")
    assert env.read_text("utf-8") == "# mine\nOTHER=1\n"
    assert not settings.key_info(cfg, "openai")


def test_key_exported_in_a_shell_can_also_be_saved(cfg, monkeypatch):
    """The app started at login doesn't see shell exports, so it needs the saved one."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-system")
    info = settings.key_info(cfg, "openai")
    assert (info.source, info.saved) == ("environment", False)
    with pytest.raises(SettingsError, match="system environment"):
        settings.remove_key(cfg, "openai")
    settings.set_key(cfg, "openai", "sk-saved")
    info = settings.key_info(cfg, "openai")
    assert (info.source, info.saved) == ("environment", True)
    assert os.environ["OPENAI_API_KEY"] == "sk-from-the-system"
    assert "OPENAI_API_KEY=sk-saved" in config.env_file_path().read_text("utf-8")
    settings.remove_key(cfg, "openai")
    assert not settings.key_info(cfg, "openai").saved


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


def test_model_set_by_hand_stays_listed(cfg):
    config.update_config_file(cfg.path, "deepseek", "model", "deepseek-v4-pro")
    settings.set_model(config.load(), "deepseek", "deepseek-flash")
    settings.set_model(config.load(), "deepseek", "deepseek-v4-pro")
    settings.set_model(config.load(), "deepseek", "deepseek-flash")
    assert [m.name for m in settings.models(config.load(), "deepseek")] == ["deepseek-flash", "deepseek-v4-pro"]


def test_hotkey(cfg):
    settings.set_hotkey(cfg, "Ctrl + Shift + F9")
    assert config.load().hotkey == "<ctrl>+<shift>+<f9>"
    assert settings.pretty_hotkey(config.load().hotkey) == "Ctrl+Shift+F9"
    settings.set_hotkey(cfg, "ctrl+alt+PageUp")
    assert cfg.hotkey == "<ctrl>+<alt>+<page_up>" and settings.pretty_hotkey(cfg.hotkey) == "Ctrl+Alt+PageUp"
    settings.set_hotkey(cfg, "Ctrl+Alt+Escape")
    assert cfg.hotkey == "<ctrl>+<alt>+<esc>"
    assert settings.pretty_hotkey("<f9>") == "<f9>"  # a bad one from config.toml must not break the page
    for bad in ("", "j", "Shift+A", "Ctrl+", "Ctrl+A+B", "Ctrl+Alt+Banana", "Ctrl+Alt+é", "Ctrl+Shift+1"):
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
    ("dummy", ["--model", "gpt-6.2-sol"], ("dummy", "gpt-6.2-sol")),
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


@pytest.mark.parametrize("encoding", ["utf-8", "gbk"])
def test_polish_reads_piped_bytes(cfg, monkeypatch, encoding):
    """Windows pipes may use the system code page: answer in the same one."""
    config.update_config_file(cfg.path, None, "backend", "dummy")
    config.update_config_file(cfg.path, "dummy", "delay_s", 0)
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("嗯，这样不对✅".encode(encoding, "ignore")), encoding=encoding))
    monkeypatch.setattr(sys, "stdout", out)
    assert cli.main(["polish"]) == 0
    assert out.buffer.getvalue().decode(encoding).strip() == ("这样不对✅" if encoding == "utf-8" else "这样不对")


def test_answer_outside_the_code_page_is_not_lost(cfg, monkeypatch):
    from dictation_polish import backends

    fake = type("Fake", (), {"polish": lambda self, text, cancel: "好 ✅"})
    monkeypatch.setattr(backends, "create", lambda name, c: fake())
    out = io.TextIOWrapper(io.BytesIO(), encoding="gbk")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("这样不对".encode("gbk")), encoding="gbk"))
    monkeypatch.setattr(sys, "stdout", out)
    assert cli.main(["polish"]) == 0
    assert out.buffer.getvalue().decode("gbk").strip() == "好 ?"


def test_bench_names_a_missing_folder(capsys):
    assert cli.main(["bench", "/no/such/folder"]) == 1
    assert "no such folder" in capsys.readouterr().err


def test_unreadable_env_file_is_explained(isolated_config_dir, capsys):
    isolated_config_dir.mkdir(parents=True)
    (isolated_config_dir / ".env").write_text("OPENAI_API_KEY=x", encoding="utf-16")
    assert cli.main(["config"]) == 1
    assert "not UTF-8" in capsys.readouterr().err


@pytest.fixture
def window(cfg, monkeypatch):
    import tkinter as tk
    from dictation_polish.ui import settings_window, tk_ui

    try:
        app = tk_ui.TkApp()
    except tk.TclError:
        pytest.skip("no display")
    monkeypatch.setattr(settings, "start_at_login", lambda: False)
    yield settings_window.SettingsWindow(app)
    app.destroy()
    tk_ui._photos.clear()
    tk_ui._family_cache.clear()


def _entries(widget):
    import tkinter as tk

    found = [widget] if isinstance(widget, tk.Entry) else []
    return found + [e for c in widget.winfo_children() for e in _entries(c)]


def test_window_keeps_the_other_key_while_one_is_tested(window, monkeypatch):
    from fakes import wait_until

    monkeypatch.setattr(settings, "check", lambda *a, **k: Check("Bad API key", "the key was rejected"))
    for entry, key in zip(_entries(window.body), ("sk-one", "sk-two"), strict=True):
        entry.insert(0, key)
    window.save_key("openai", "sk-one")
    assert [e.get() for e in _entries(window.body)] == ["sk-two"]  # OpenAI shows "Testing…"
    window.save_key("deepseek", "sk-two")  # both can run at the same time
    assert window.busy == {"openai", "deepseek"}
    assert wait_until(lambda: window.app.root.update() or not window.busy)
    assert [e.get() for e in _entries(window.body)] == ["sk-one", "sk-two"]
    window.store_key("openai", "sk-one")
    assert [e.get() for e in _entries(window.body)] == ["sk-two"]


def _texts(widget):
    import tkinter as tk

    found = [widget["text"]] if isinstance(widget, tk.Label) else []
    return found + [t for c in widget.winfo_children() for t in _texts(c)]


def test_window_follows_changes_made_elsewhere(window):
    from dictation_polish.ui import settings_window

    settings.set_key(config.load(), "openai", "sk-from-the-cli-1234")
    settings.set_model(config.load(), "openai", "gpt-6.3-astra")
    settings_window._raise_file().touch()  # "Settings…" clicked again
    window.watch_raise()
    assert any("1234" in t for t in _texts(window.body))
    window.go("Models")
    assert window.cfg.backend_model() == "gpt-6.3-astra"


def test_window_explains_a_broken_file_and_recovers(window):
    good = config.config_path().read_text("utf-8")
    config.config_path().write_text("backend = \n", encoding="utf-8")
    window.render()
    assert any("config.toml" in t for t in _texts(window.body)) and "Try again" in _texts(window.body)
    config.config_path().write_text(good, encoding="utf-8")
    config.env_file_path().write_text("OPENAI_API_KEY=x", encoding="utf-16")
    window.render()
    assert any("not UTF-8" in t for t in _texts(window.body))
    config.env_file_path().unlink()
    window.render()
    assert len(_entries(window.body)) == 2


def test_hotkey_box_keeps_a_refused_hotkey(window):
    window.go("General")
    box = _entries(window.body)[0]
    box.delete(0, "end")
    box.insert(0, "Ctrl+Banana")
    window.render()
    assert _entries(window.body)[0].get() == "Ctrl+Banana"


def test_window_draws_every_section(window):
    from dictation_polish.ui import settings_window

    w = window
    for has_key in (False, True):
        if has_key:
            settings.set_key(w.cfg, "openai", "sk-window-test-1234")
        for section in settings_window.SECTIONS:
            w.go(section)
            w.app.root.update()
            assert len(w.body.winfo_children()) > 2
    w.go("Models")
    w.change("model-openai", lambda: (settings.set_model(w.cfg, "openai", "gpt-6.3-astra"), "")[1])
    assert config.load().backend_model() == "gpt-6.3-astra"
