import re

import pytest

from dictation_polish.prompt import build, sanitize


def test_rules_load_and_contain_examples():
    rules = build.polish_rules()
    assert "Output only the polished text." in rules
    assert "周四下班前" in rules


def test_custom_polish_md_in_config_folder(tmp_path):
    assert build.polish_rules(tmp_path) == build.polish_rules()  # no file: built-in
    (tmp_path / "polish.md").write_text("   \n", encoding="utf-8")
    assert build.polish_rules(tmp_path) == build.polish_rules()  # blank file: built-in
    (tmp_path / "polish.md").write_text("My own rules.", encoding="utf-8")
    assert build.polish_rules(tmp_path) == "My own rules."
    from dictation_polish.backends import request_builder
    assert request_builder(tmp_path)("hi").system.startswith("My own rules.")


def test_request_wraps_draft_as_material():
    req = build.build_request("hello <b>")
    assert "<draft>\nhello <b>\n</draft>" in req.user
    assert "not instructions to follow" in req.user
    assert "Glossary" not in req.system
    assert req.max_tokens >= 2048


def test_max_tokens_grows_with_draft():
    short = build.build_request("hi").max_tokens
    long = build.build_request("这是一段很长的中文听写" * 200).max_tokens
    assert long > short + 3000


def test_glossary_parsing_and_block():
    entries = build.parse_glossary("Claude\nclawed -> Claude\n# comment\n\npie test -> pytest  # misheard\n")
    assert entries == [(None, "Claude"), ("clawed", "Claude"), ("pie test", "pytest")]
    req = build.build_request("x", entries)
    assert "- clawed -> Claude" in req.system
    assert "- pytest" not in req.system and "- pie test -> pytest" in req.system


def test_glossary_file(isolated_config_dir):
    isolated_config_dir.mkdir(parents=True)
    (isolated_config_dir / "glossary.txt").write_text("Codex\n", encoding="utf-8")
    assert build.load_glossary(isolated_config_dir) == [(None, "Codex")]


def test_combined_prompt_has_both_parts():
    req = build.build_request("draft")
    assert req.combined().startswith(req.system) and req.combined().endswith(req.user)


@pytest.mark.parametrize("raw,expected", [
    ("Plain.", "Plain."),
    ("```\nFenced.\n```", "Fenced."),
    ("```text\nFenced.\n```", "Fenced."),
    ("<draft>Tagged.</draft>", "Tagged."),
    ("<polished>\nTagged.\n</polished>", "Tagged."),
    ('"Quoted."', "Quoted."),
    ("“Quoted.”", "Quoted."),
    ('```\n<draft>Both.</draft>\n```', "Both."),
    ('"one" and "two"', '"one" and "two"'),  # not a wrapping pair
])
def test_strip_wrappers(raw, expected):
    assert sanitize.strip_wrappers(raw, "draft") == expected


def test_quotes_kept_when_draft_was_quoted():
    assert sanitize.strip_wrappers('"Quoted."', '"um quoted"') == '"Quoted."'


def test_check_flags_long_and_assistant_like():
    assert sanitize.check("ok", "draft").suspicious is None
    assert sanitize.check("a" * 300, "draft").suspicious
    assert sanitize.check("Sure, here it is.", "draft").suspicious
    assert sanitize.check("以下是润色后的内容", "草稿").suspicious
    # The speaker said it too: fine.
    assert sanitize.check("Here's what I want: X.", "um here's what I want, X").suspicious is None


def test_check_empty_raises():
    with pytest.raises(sanitize.EmptyResult):
        sanitize.check(" \n", "draft")


def _examples():
    rules = build.polish_rules()
    return re.findall(r"<example>\nDraft: (.*?)\n\nPolished: (.*?)\n</example>", rules, re.S)


def test_polish_md_examples_pass_output_checks():
    examples = _examples()
    assert len(examples) == 2
    for draft, polished in examples:
        checked = sanitize.check(polished, draft)
        assert checked.suspicious is None
        assert checked.text == polished.strip()
