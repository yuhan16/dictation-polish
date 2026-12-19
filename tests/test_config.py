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


def test_default_file_matches_defaults(isolated_config_dir):
    path = config.ensure_config_file()
    data = tomllib.loads(path.read_text("utf-8"))
    for key in ("backend", "max_chars", "timeout_s"):
        assert data[key] == config.DEFAULTS[key]
    for section in ("openai", "deepseek", "codex_cli", "claude_cli", "timing"):
        assert data[section] == config.DEFAULTS[section]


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
    out = config.set_toml_value(text, None, "backend", "codex-cli")
    assert 'backend = "codex-cli"' in out
    assert "# openai | deepseek；仅供测试" in out  # trailing comment kept
    out = config.set_toml_value(out, "openai", "model", "gpt-6.1-terra")
    data = tomllib.loads(out)
    assert data["backend"] == "codex-cli"
    assert data["openai"]["model"] == "gpt-6.1-terra"
    assert data["claude_cli"]["model"] == "haiku"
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


def test_load_env_file_does_not_override(isolated_config_dir, monkeypatch):
    isolated_config_dir.mkdir(parents=True)
    (isolated_config_dir / ".env").write_text("DP_TEST_A=from-file\nDP_TEST_B=from-file\n")
    monkeypatch.setenv("DP_TEST_A", "from-shell")
    monkeypatch.delenv("DP_TEST_B", raising=False)
    try:
        assert config.load_env_file() == ["DP_TEST_B"]
        import os
        assert os.environ["DP_TEST_A"] == "from-shell"
        assert os.environ["DP_TEST_B"] == "from-file"
    finally:
        monkeypatch.delenv("DP_TEST_B", raising=False)


def test_load_env_file_missing_is_fine(isolated_config_dir):
    assert config.load_env_file() == []


def test_env_file_with_bom(tmp_path, monkeypatch):
    monkeypatch.setenv("DP_TEST_BOM", "")
    p = tmp_path / ".env"
    p.write_text("DP_TEST_BOM=x\n", encoding="utf-8-sig")
    assert config.load_env_file(p) == ["DP_TEST_BOM"]


def test_mac_also_reads_dot_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config.sys, "platform", "darwin")
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    assert len(config.env_file_candidates()) == 1  # DICTATION_POLISH_HOME is set: only that folder
    monkeypatch.delenv("DICTATION_POLISH_HOME")
    monkeypatch.setenv("DP_TEST_MAC", "")
    main, fallback = config.env_file_candidates()
    assert main == tmp_path / "Library" / "Application Support" / "dictation-polish" / ".env"
    fallback.parent.mkdir(parents=True)
    fallback.write_text("DP_TEST_MAC=from-dot-config\n", encoding="utf-8")
    assert config.load_env_file() == ["DP_TEST_MAC"]
