import sys
import types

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


def test_parse_hotkey_aliases():
    for a, b in (("escape", "esc"), ("pageup", "page_up"), ("return", "enter")):
        assert parse_hotkey(f"<ctrl>+<{a}>")[1] == b


def test_named_keys_exist_everywhere():
    from dictation_polish.platform.base import NAMED_KEYS
    from dictation_polish.platform.macos import KEYCODES

    assert NAMED_KEYS <= set(Key.__members__) and NAMED_KEYS <= set(KEYCODES)


def test_holding_the_hotkey_fires_once():
    hits = []
    hk = HotkeyListener("<ctrl>+<alt>+j", lambda: hits.append(1))
    j = KeyCode(char="j")
    for _ in range(2):
        hk._on_press(Key.ctrl_l); hk._on_press(Key.alt_l)
        for _ in range(5):  # auto-repeat; X11 also reports a release each time
            hk._on_press(j); hk._on_release(j)
        hk._on_release(Key.ctrl_l); hk._on_release(Key.alt_l)
    assert hits == [1, 1]


def test_modifiers_released_out_of_sight_do_not_count():
    """After Ctrl+Alt+Del on Windows we never see the releases."""
    hits, down = [], {"ctrl", "alt"}
    hk = HotkeyListener("<ctrl>+<alt>+j", lambda: hits.append(1), lambda: set(down))
    j = KeyCode(char="j")
    hk._on_press(Key.ctrl_l); hk._on_press(Key.alt_l)
    down.clear()
    hk._on_press(j)
    assert hits == []
    hk._on_press(Key.cmd)  # Win+L: locked, released on the lock screen
    down.update({"ctrl", "alt"})
    hk._on_press(Key.ctrl_l); hk._on_press(Key.alt_l); hk._on_press(j)
    assert hits == [1]


def test_carbon_hotkey_codes():
    from dictation_polish.platform.macos import KEYCODES, carbon_hotkey

    assert carbon_hotkey("<cmd>+<alt>+j", KEYCODES) == (38, 0x0100 | 0x0800)
    assert carbon_hotkey("<ctrl>+<shift>+f9", KEYCODES) == (101, 0x1000 | 0x0200)
    with pytest.raises(ValueError):
        carbon_hotkey("<cmd>+§", KEYCODES)


def test_mac_keys_follow_the_keyboard_layout(monkeypatch):
    """On a French keyboard the US position of A is Q: Cmd+Q would quit the app in front."""
    from dictation_polish.platform import macos

    sent = []
    quartz = types.SimpleNamespace(
        CGEventCreateKeyboardEvent=lambda source, code, down: sent.append((code, down)),
        CGEventSetFlags=lambda *a: None, CGEventPost=lambda *a: None,
        kCGEventFlagMaskCommand=1, kCGHIDEventTap=0)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    main_calls = []
    p = macos.MacPlatform(object(), 0, lambda fn: main_calls.append(fn) or fn())
    monkeypatch.setattr(macos, "_translate_layout", lambda: {"a": 12, "q": 0})
    p.send_select_all()
    p.send_copy()
    assert sent == [(12, True), (12, False), (8, True), (8, False)]
    assert len(main_calls) == 2  # the layout is only read on the main thread

    def broken():
        raise OSError("no such library")
    monkeypatch.setattr(macos, "_translate_layout", broken)
    p.send_select_all()
    assert sent[-1] == (0, False)
