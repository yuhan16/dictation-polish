import os
import sys
import tomllib

import pytest

from dictation_polish import config


def test_first_run_writes_defaults(isolated_config_dir):
    cfg = config.load()
    assert (isolated_config_dir / "config.toml").exists()
    assert cfg.backend == "openai"
    assert cfg.backend_model() == "gpt-6.2-sol"
    assert cfg.backend_section()["reasoning_effort"] == "low"
    assert cfg.max_chars == 8000
    assert cfg.timing.copy_wait == pytest.approx(0.3)
    assert cfg.ui["show_button"] is True
    assert cfg.log_include_text is False


def test_defaults_do_not_depend_on_the_file(isolated_config_dir):
    from_file, built_in = config.load(), config.from_dict({})
    assert from_file.raw == built_in.raw
    assert set(built_in.sections) == set(config.BACKENDS)


def test_sections_of_removed_backends_are_ignored():
    cfg = config.from_dict({"codex_cli": {"command": "codex"}, "claude_cli": {"model": "haiku"}})
    assert cfg.backend == "openai"


def test_removed_backend_falls_back_to_openai():
    """The commands and the window that can change it must still start."""
    assert config.from_dict({"backend": "claude-cli"}).backend == "openai"


def test_partial_config_merges_with_defaults(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('backend = "dummy"\n[timing]\ncopy_wait = 500\n', encoding="utf-8")
    cfg = config.load(p)
    assert cfg.backend == "dummy"
    assert cfg.timing.copy_wait == pytest.approx(0.5)
    assert cfg.timing.paste_restore_delay == pytest.approx(0.4)
    assert cfg.backend_model("openai") == "gpt-6.2-sol"


@pytest.mark.parametrize("name", ["gpt", "anthropic"])
def test_unknown_backend_rejected(tmp_path, name):
    p = tmp_path / "c.toml"
    p.write_text(f'backend = "{name}"\n', encoding="utf-8")
    with pytest.raises(config.ConfigError):
        config.load(p)


def test_bad_toml_rejected(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("backend = \n", encoding="utf-8")
    with pytest.raises(config.ConfigError):
        config.load(p)


def test_set_value_keeps_comments_and_other_lines():
    text = config.DEFAULT_CONFIG_TOML.format(hotkey="<ctrl>+<alt>+j")
    out = config.set_toml_value(text, None, "backend", "deepseek")
    assert 'backend = "deepseek"' in out
    assert "# openai | deepseek；dummy" in out  # trailing comment kept
    out = config.set_toml_value(out, "openai", "model", "gpt-6.1-terra")
    data = tomllib.loads(out)
    assert data["backend"] == "deepseek"
    assert data["openai"]["model"] == "gpt-6.1-terra"
    assert data["deepseek"]["model"] == "deepseek-flash"
    assert out.count("\n") == text.count("\n")


def test_set_value_inline_table():
    text = config.DEFAULT_CONFIG_TOML.format(hotkey="x")
    out = config.set_toml_value(text, "ui", "button_position", {"1920x1080": [10, 20]})
    assert tomllib.loads(out)["ui"]["button_position"] == {"1920x1080": [10, 20]}


def test_set_value_adds_missing_key_and_section():
    out = config.set_toml_value('backend = "dummy"\n', "ui", "show_button", False)
    assert tomllib.loads(out) == {"backend": "dummy", "ui": {"show_button": False}}
    out = config.set_toml_value('[ui]\nshow_button = true\n', None, "backend", "openai")
    assert tomllib.loads(out) == {"backend": "openai", "ui": {"show_button": True}}
    out = config.set_toml_value('[ui]\nshow_button = true\n\n[log]\nlevel = "info"\n', "ui", "x", 1)
    assert tomllib.loads(out)["ui"] == {"show_button": True, "x": 1}


def test_set_value_ignores_hash_in_strings():
    out = config.set_toml_value('[a]\nk = "x # y"  # note\n', "a", "k", "z")
    assert out == '[a]\nk = "z"  # note\n'


def test_update_config_file(isolated_config_dir):
    path = config.ensure_config_file()
    config.update_config_file(path, None, "backend", "dummy")
    assert config.load(path).backend == "dummy"


def test_parse_env_file():
    text = """
# comment
OPENAI_API_KEY=sk-abc
export ANTHROPIC_API_KEY="quoted value"
SINGLE='x y'
TRAILING=val # note
not a line
BAD-KEY=1
"""
    assert config.parse_env_file(text) == {
        "OPENAI_API_KEY": "sk-abc",
        "ANTHROPIC_API_KEY": "quoted value",
        "SINGLE": "x y",
        "TRAILING": "val",
    }


def test_parse_env_quotes_and_comments():
    text = 'A="sk-a"  # work key\nB=\'x # y\'\nC="open\nD=\n'
    assert config.parse_env_file(text) == {"A": "sk-a", "B": "x # y", "C": '"open', "D": ""}


def test_api_key_prefers_the_environment(isolated_config_dir, monkeypatch):
    monkeypatch.delenv("DP_TEST_A", raising=False)
    assert config.api_key("DP_TEST_A") == ""  # no file at all
    isolated_config_dir.mkdir(parents=True)
    env = isolated_config_dir / ".env"
    env.write_text("DP_TEST_A=from-file\n", encoding="utf-8-sig")
    assert config.api_key("DP_TEST_A") == "from-file"
    assert "DP_TEST_A" not in os.environ  # child processes must not take it for a system variable
    env.write_text("DP_TEST_A=edited\n", encoding="utf-8")
    assert config.api_key("DP_TEST_A") == "edited"  # no restart needed
    monkeypatch.setenv("DP_TEST_A", "from-shell")
    assert (config.api_key("DP_TEST_A"), config.saved_key("DP_TEST_A")) == ("from-shell", "edited")


def test_mac_also_reads_dot_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config.sys, "platform", "darwin")
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    assert len(config.env_file_candidates()) == 1  # DICTATION_POLISH_HOME is set: only that folder
    monkeypatch.delenv("DICTATION_POLISH_HOME")
    main, fallback = config.env_file_candidates()
    assert main == tmp_path / "Library" / "Application Support" / "dictation-polish" / ".env"
    fallback.parent.mkdir(parents=True)
    fallback.write_text("DP_TEST_MAC=from-dot-config\n", encoding="utf-8")
    assert config.saved_key("DP_TEST_MAC") == "from-dot-config"


def test_set_value_replaces_a_list_over_several_lines():
    text = '[a]\nk = [\n  "x",  # first\n  "]",\n]  # note\nother = 1\n\n[b]\nk = 2\n'
    out = config.set_toml_value(text, "a", "k", ["y"])
    assert out == '[a]\nk = ["y"]  # note\nother = 1\n\n[b]\nk = 2\n'


def test_a_file_we_cannot_edit_is_reported_and_kept(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('ui = { show_button = true }\n', encoding="utf-8")
    with pytest.raises(config.ConfigError, match="by hand"):
        config.update_config_file(p, "ui", "show_button", False)
    assert p.read_text("utf-8") == 'ui = { show_button = true }\n'


def test_config_with_bom(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('backend = "dummy"\n', encoding="utf-8-sig")
    assert config.load(p).backend == "dummy"
    config.update_config_file(p, None, "backend", "deepseek")
    assert config.load(p).backend == "deepseek"


def test_files_that_are_not_utf8_are_named():
    config.ensure_config_file()
    for path, read in ((config.config_path(), config.load), (config.env_file_path(), lambda: config.saved_key("KEY"))):
        path.write_text("KEY=1\n", encoding="utf-16")  # what PowerShell 5 writes with >
        with pytest.raises(config.ConfigError, match="not UTF-8"):
            read()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra rights on Windows")
def test_symlinked_config_stays_a_symlink(tmp_path):
    real, link = tmp_path / "dotfiles.toml", tmp_path / "config.toml"
    real.write_text('backend = "openai"\n', encoding="utf-8")
    link.symlink_to(real)
    config.update_config_file(link, None, "backend", "dummy")
    assert link.is_symlink() and config.load(real).backend == "dummy"
