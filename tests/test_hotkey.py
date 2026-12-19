import sys

import pytest

pynput = pytest.importorskip("pynput")
from pynput.keyboard import Key, KeyCode  # noqa: E402

from dictation_polish.platform.base import HotkeyListener, key_identity, parse_hotkey  # noqa: E402


def test_parse_hotkey():
    assert parse_hotkey("<ctrl>+<alt>+j") == (frozenset({"ctrl", "alt"}), "j")
    assert parse_hotkey("<cmd>+<option>+J") == (frozenset({"cmd", "alt"}), "j")
    assert parse_hotkey("<ctrl>+<shift>+<f9>") == (frozenset({"ctrl", "shift"}), "f9")
    for bad in ("j", "<ctrl>", "<ctrl>+j+k", ""):
        with pytest.raises(ValueError):
            parse_hotkey(bad)


def test_key_identity_modifiers_and_specials():
    assert key_identity(Key.ctrl_l) == "ctrl"
    assert key_identity(Key.alt_r) == "alt"
    assert key_identity(Key.alt_gr) == "alt"
    assert key_identity(Key.cmd) == "cmd"
    assert key_identity(Key.f9) == "f9"


def test_key_identity_survives_modifier_mangled_chars():
    # Ctrl+J arrives as '\n' on Windows; letters come from the key code where we have one.
    assert key_identity(KeyCode(char="\n")) == "j"
    assert key_identity(KeyCode(char="J")) == "j"
    if sys.platform.startswith("linux"):
        assert key_identity(KeyCode(vk=0x6A, char=None)) == "j"


def test_listener_matches_exact_modifiers():
    hits = []
    hk = HotkeyListener("<ctrl>+<alt>+j", lambda: hits.append(1))
    press, release = hk._on_press, hk._on_release
    j = KeyCode(char="j")

    press(Key.ctrl_l); press(Key.alt_l); press(j); release(j)
    assert hits == [1]
    press(Key.shift); press(j)  # extra modifier: no match
    assert hits == [1]
    release(Key.shift); release(Key.alt_l); press(j)  # missing Alt: no match
    assert hits == [1]
    release(Key.ctrl_l)
    assert hk.held == set()


def test_carbon_hotkey_codes():
    from dictation_polish.platform.macos import carbon_hotkey

    assert carbon_hotkey("<cmd>+<alt>+j") == (38, 0x0100 | 0x0800)
    assert carbon_hotkey("<ctrl>+<shift>+f9") == (101, 0x1000 | 0x0200)
    with pytest.raises(ValueError):
        carbon_hotkey("<cmd>+home")
