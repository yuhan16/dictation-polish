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


class Keyboard:
    """Presses keys on a listener, and knows what is down like the OS does."""

    def __init__(self, spec):
        self.hits, self.down = 0, set()
        self.hk = HotkeyListener(spec, self.hit, lambda: set(self.down))

    def hit(self):
        self.hits += 1

    def press(self, *keys):
        for key in keys:
            if key_identity(key) in ("ctrl", "alt", "shift", "cmd"):
                self.down.add(key_identity(key))
            self.hk._on_press(key)

    def release(self, *keys):
        for key in keys:
            self.down.discard(key_identity(key))
            self.hk._on_release(key)


J = KeyCode(char="j")


def test_listener_matches_exact_modifiers():
    k = Keyboard("<ctrl>+<alt>+j")
    k.press(Key.ctrl_l, Key.alt_l, J)
    assert k.hits == 1
    k.release(J)
    k.press(Key.shift, J)  # extra modifier: no match
    assert k.hits == 1
    k.release(Key.shift, Key.alt_l)
    k.press(J)  # missing Alt: no match
    assert k.hits == 1


def test_a_failing_callback_keeps_the_listener_alive():
    def broken():
        raise OSError("display gone")
    HotkeyListener("<ctrl>+j", lambda: None, broken)._on_press(J)  # pynput would stop on an exception


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="X11 key names")
def test_x11_names_while_shift_is_down():
    assert key_identity(KeyCode(vk=0xFFE7)) == "alt"  # Meta_L
    assert key_identity(KeyCode(vk=0xFE20)) == "tab"  # ISO_Left_Tab


def test_parse_hotkey_aliases():
    for a, b in (("escape", "esc"), ("pageup", "page_up"), ("return", "enter")):
        assert parse_hotkey(f"<ctrl>+<{a}>")[1] == b


def test_named_keys_exist_everywhere():
    from dictation_polish.platform.base import NAMED_KEYS
    from dictation_polish.platform.macos import KEYCODES

    assert NAMED_KEYS <= set(Key.__members__) and NAMED_KEYS <= set(KEYCODES)


def test_holding_the_hotkey_fires_once():
    k = Keyboard("<ctrl>+<alt>+j")
    for _ in range(2):
        k.press(Key.ctrl_l, Key.alt_l)
        for _ in range(5):  # auto-repeat; X11 also reports a release each time
            k.press(J)
            k.release(J)
        k.release(Key.ctrl_l, Key.alt_l)
    assert k.hits == 2


def test_modifiers_released_out_of_sight_do_not_count():
    """After Ctrl+Alt+Del on Windows we never see the releases."""
    k = Keyboard("<ctrl>+<alt>+j")
    k.press(Key.ctrl_l, Key.alt_l)
    k.down.clear()
    k.press(J)
    assert k.hits == 0
    k.press(Key.cmd)  # Win+L: released on the lock screen
    k.down.clear()
    k.press(Key.ctrl_l, Key.alt_l, J)
    assert k.hits == 1


def test_carbon_hotkey_codes():
    from dictation_polish.platform.macos import KEYCODES, carbon_hotkey

    assert carbon_hotkey("<cmd>+<alt>+j", KEYCODES) == (38, 0x0100 | 0x0800)
    assert carbon_hotkey("<ctrl>+<shift>+f9", KEYCODES) == (101, 0x1000 | 0x0200)
    with pytest.raises(ValueError):
        carbon_hotkey("<cmd>+§", KEYCODES)


class FakeQuartz:
    """Like macOS: the flags of the last event stay, whoever sent it; keys are down until released."""

    kCGEventFlagMaskCommand, kCGEventFlagMaskAlternate = 0x100000, 0x80000
    kCGEventFlagMaskControl, kCGEventFlagMaskShift = 0x40000, 0x20000
    kCGHIDEventTap, kCGEventSourceStateHIDSystemState = 0, 1

    def __init__(self):
        self.sent, self.flags, self.down = [], 0, set()

    def CGEventCreateKeyboardEvent(self, source, code, down):
        return {"code": code, "down": down, "flags": 0}

    def CGEventSetFlags(self, event, flags):
        event["flags"] = flags

    def CGEventPost(self, tap, event):
        self.sent.append((event["code"], event["down"]))
        self.flags = event["flags"]
        (self.down.add if event["down"] else self.down.discard)(event["code"])

    def CGEventSourceFlagsState(self, state):
        return self.flags

    def CGEventSourceKeyState(self, state, code):
        return code in self.down


@pytest.fixture
def quartz(monkeypatch):
    fake = FakeQuartz()
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    return fake


def test_mac_does_not_take_its_own_keys_for_held_ones(quartz, monkeypatch):
    """Otherwise every polish ends with "modifier keys were held down"."""
    from dictation_polish.platform import macos

    monkeypatch.setattr(macos, "_translate_layout", dict)
    p = macos.MacPlatform(object(), 0)
    p.send_copy()
    assert p.modifiers_released(0)
    assert quartz.flags == 0  # or the user's next click would count as Cmd+click
    quartz.flags = quartz.kCGEventFlagMaskCommand  # left behind by some other program
    assert p.modifiers_released(0)
    for code, name in ((54, "cmd"), (58, "alt"), (62, "ctrl"), (56, "shift")):  # the user's fingers
        quartz.down = {code}
        assert p.held_modifiers() == {name} and not p.modifiers_released(0)


def test_mac_keys_follow_the_keyboard_layout(quartz, monkeypatch):
    """On a French keyboard the US position of A is Q: Cmd+Q would quit the app in front."""
    from dictation_polish.platform import macos

    main_calls = []
    p = macos.MacPlatform(object(), 0, lambda fn: main_calls.append(fn) or fn())
    monkeypatch.setattr(macos, "_translate_layout", lambda: {"a": 12, "q": 0})
    p.send_select_all()
    assert quartz.sent == [(55, True), (12, True), (12, False), (55, False)]
    p.send_copy()
    assert quartz.sent[5:7] == [(8, True), (8, False)]
    assert len(main_calls) == 2  # the layout is only read on the main thread

    def broken():
        raise OSError("no such library")
    monkeypatch.setattr(macos, "_translate_layout", broken)
    p.send_select_all()
    assert quartz.sent[-2] == (0, False)
