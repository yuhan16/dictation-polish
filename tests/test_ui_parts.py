"""Display-free parts of the UI: the rounded shape and the popup menu's item list."""

import pytest

from dictation_polish.platform.base import rounded_rect_rows
from dictation_polish.ui import tk_ui
from fakes import wait_until


def covered(rects, w, h):
    grid = [[0] * w for _ in range(h)]
    for x, y, rw, rh in rects:
        for yy in range(y, y + rh):
            for xx in range(x, x + rw):
                grid[yy][xx] += 1
    return grid


def test_rounded_rect_covers_middle_and_cuts_corners():
    w, h, r = 60, 24, 8
    grid = covered(rounded_rect_rows(w, h, r), w, h)
    assert all(cell <= 1 for row in grid for cell in row)  # no overlaps
    assert grid[0][0] == grid[0][w - 1] == grid[h - 1][0] == grid[h - 1][w - 1] == 0
    assert grid[h // 2] == [1] * w  # full width in the middle
    assert grid[0][w // 2] == 1 and grid[h - 1][w // 2] == 1  # top and bottom edges kept
    # Symmetric left/right and top/bottom.
    assert all(row == row[::-1] for row in grid)
    assert grid == grid[::-1]


def test_rounded_rect_radius_is_clamped():
    rects = rounded_rect_rows(10, 6, 50)
    grid = covered(rects, 10, 6)
    assert sum(map(sum, grid)) > 0
    assert rounded_rect_rows(10, 6, 0) == [(0, 0, 10, 6)]


def _menu_rows(cfg):
    from dictation_polish.controller import Controller

    app = type("App", (), {"quit": lambda self: None})()
    m = tk_ui.PopupMenu(root=None)
    Controller(cfg, app, None, None, "").build_menu(m)
    return [(i["label"], i["enabled"], i.get("checked")) for i in m.items if i["kind"] != "separator"]


def test_controller_fills_the_menu(monkeypatch):
    from dictation_polish import config

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    cfg = config.from_dict({"backend": "deepseek", "openai": {"model": "mine", "hidden_models": ["gpt-6.3-astra"]}})
    rows = _menu_rows(cfg)
    assert rows[:5] == [("OpenAI", False, None), ("gpt-6.2-sol", True, False), ("mine", True, False),
                        ("DeepSeek", False, None), ("deepseek-flash", True, True)]
    assert ("Settings…", True, None) in rows
    assert rows[-1] == ("Quit", True, None)
    cfg.backend = "dummy"
    assert [r[0] for r in _menu_rows(cfg)[:3]] == ["dummy (test)", "dummy", "OpenAI"]


def test_menu_offers_to_add_a_missing_key(monkeypatch):
    from dictation_polish import config

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    rows = _menu_rows(config.from_dict({}))
    at = rows.index(("DeepSeek", False, None))
    assert rows[at + 1][0] == "Add API key…" and "deepseek-flash" not in [r[0] for r in rows]


class _Platform:
    """A hotkey that another app holds the second time."""

    def __init__(self):
        self.tries = 0

    def make_hotkey(self, spec, callback):
        self.tries += 1
        if self.tries == 2:
            raise OSError("taken")
        return type("Hotkey", (), {"start": lambda self: None, "stop": lambda self: None})()


def test_reload_tries_a_failed_hotkey_again():
    from dictation_polish import config, settings
    from dictation_polish.controller import Controller

    c = Controller(config.load(), None, _Platform(), None, "")
    c.start_hotkey()
    settings.set_hotkey(config.load(), "Ctrl+Alt+K")
    assert "could not use the hotkey" in c.reload()
    assert c.hotkey is None
    assert c.reload() == "ok"
    assert c.hotkey is not None


def test_unreadable_keys_do_not_break_the_menu(monkeypatch):
    from dictation_polish import config

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = config.load()
    config.env_file_path().write_text("OPENAI_API_KEY=x", encoding="utf-16")
    assert "Settings…" in [r[0] for r in _menu_rows(cfg)]


def test_failed_settings_window_is_reported(monkeypatch):
    from dictation_polish import config, controller

    states = []
    c = controller.Controller(config.load(), None, None, None, "")
    c.button = type("Button", (), {"set_state": lambda self, *a: states.append(a[0])})()
    process = type("Process", (), {"returncode": 1, "wait": lambda self: 1})()
    monkeypatch.setattr(controller.launch, "spawn", lambda *a: process)
    c.open_settings()
    assert wait_until(lambda: states == ["fail"])
    assert "settings.log" in c.last_message


class _FakeTk:
    def __init__(self, fontsystem):
        self.fontsystem = fontsystem

    def call(self, *args):
        return "x11" if args[:2] == ("tk", "windowingsystem") else self.fontsystem


def test_display_text_drops_glyphs_without_xft(monkeypatch):
    widget = type("W", (), {})()
    monkeypatch.setattr(tk_ui, "_glyphs", {})
    widget.tk = _FakeTk("x11")
    assert tk_ui.display_text(widget, "✕ Polishing…") == "Polishing..."
    monkeypatch.setattr(tk_ui, "_glyphs", {})
    widget.tk = _FakeTk("xft")
    assert tk_ui.display_text(widget, "✓ Done") == "✓ Done"


def test_every_button_state_has_readable_text():
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    for state, colors in tk_ui.THEME["button"].items():
        for key in ("bg", "hover", "pressed"):
            a, b = sorted([lum(colors[key]), lum(colors["fg"])], reverse=True)
            assert (a + 0.05) / (b + 0.05) >= 4.5, (state, key)


def test_icons_render_and_stay_inside_the_box():
    from dictation_polish.ui import icons

    for name in icons.ICONS:
        rows = icons.mask(name, 16)
        assert len(rows) == 16 and all(len(r) == 16 for r in rows)
        ink = sum(map(sum, rows))
        assert ink > 5, name  # something visible
        assert all(0.0 <= c <= 1.0 for r in rows for c in r)
        # Smoothed: some pixels are partly covered.
        assert any(0.05 < c < 0.95 for r in rows for c in r), name
    frames = {icons.mask("spinner", 16, f) for f in range(icons.SPINNER_FRAMES)}
    assert len(frames) == icons.SPINNER_FRAMES  # every frame differs
    assert icons.blend("#000000", "#ffffff", 0.5) == "#808080"


def test_short_error_labels():
    from dictation_polish.controller import BUTTON_TEXTS, ERROR_LABELS, short_error

    cases = {
        "OpenAI: OPENAI_API_KEY is not set. Put OPENAI_API_KEY=... in /x/.env": "No API key",
        "DeepSeek: HTTP 402 Insufficient Balance": "No quota",
        "DeepSeek: HTTP 400 Model Not Exist": "Bad model",
        "Accessibility permission is missing: ...": "No permission",
        "OpenAI: HTTP 403 Project `p` does not have access to model `gpt-x`": "Bad model",
        "OpenAI: HTTP 401 Incorrect API key provided": "Bad API key",
        "OpenAI: HTTP 429 You exceeded your current quota": "No quota",
        "OpenAI: HTTP 429 Rate limit reached": "Rate limited",
        "OpenAI: network error (<urlopen error timed out>)": "Timed out",
        "OpenAI: network error (<urlopen error [Errno -3] Temporary failure>)": "Offline",
        "OpenAI: HTTP 404 The model `gpt-x` does not exist": "Bad model",
        "OpenAI: set [openai] model in config.toml": "Bad model",
        "OpenAI: unexpected response": "Failed",
    }
    for message, label in cases.items():
        assert short_error(message) == label, message
        assert label in ERROR_LABELS and label in BUTTON_TEXTS
    assert all(len(t) <= 14 for t in BUTTON_TEXTS)  # the button is fitted to these


def test_menu_opens_in_four_directions():
    from dictation_polish.ui.tk_ui import place_menu

    area = (0, 0, 1000, 800)
    menu = (200, 300)
    btn = (0, 0, 100, 30)

    def at(x, y):
        return place_menu(menu, (x, y, btn[2], btn[3]), area, gap=6, margin=8)

    # Lower right: above, extending left (right edges line up).
    assert at(850, 700) == (750, 700 - 6 - 300)
    # Lower left: above, extending right.
    assert at(50, 700) == (50, 394)
    # Upper right: below, extending left.
    assert at(850, 50) == (750, 86)
    # Upper left: below, extending right.
    assert at(50, 50) == (50, 86)


def test_menu_flips_and_stays_on_its_monitor():
    from dictation_polish.ui.tk_ui import place_menu

    # Button low on the main monitor of a taller multi-monitor screen: the menu
    # must open upwards and stay inside that monitor, not the whole screen.
    monitor = (0, 1016, 5120, 2880)
    x, y = place_menu((600, 1300), (2482, 3515, 312, 68), monitor, gap=12, margin=16)
    assert y + 1300 <= 1016 + 2880 - 16 and y == 3515 - 12 - 1300
    # Lower half but no room above (a very short monitor): flips below, then clamps.
    x, y = place_menu((200, 300), (10, 120, 100, 30), (0, 0, 800, 200), gap=6, margin=8)
    assert 8 <= y <= 200 - 8 - 300 or y == 8
    # Wider than the space to the left: clamped to the monitor's left margin.
    x, y = place_menu((400, 100), (60, 500, 100, 30), (0, 0, 1000, 800), gap=6, margin=8)
    assert x >= 8


def test_button_returns_when_its_monitor_is_gone():
    import tkinter as tk

    try:
        app = tk_ui.TkApp()
    except tk.TclError:
        pytest.skip("no display")
    monitors = [(0, 0, 1000, 700), (-1000, 0, 1000, 700)]

    def area(x, y):
        return next((m for m in monitors if m[0] <= x < m[0] + m[2] and m[1] <= y < m[1] + m[3]), None)

    def button(position):
        b = tk_ui.FloatingButton(app, lambda: None, lambda m: None, lambda x, y: None, position,
                                 lambda w: None, monitor_area=area)
        app.root.update()
        return b

    try:
        b = button((-500, 100))
        assert (b.win.winfo_x(), b.win.winfo_y()) == (-500, 100)
        del monitors[1]
        b.show()  # `dictation-polish show` brings a lost button back
        assert wait_until(lambda: app.root.update() or b.win.winfo_x() >= 0)
        assert button((-500, 100)).win.winfo_x() >= 0
        assert button((300, 100)).win.winfo_x() == 300
        monitors[:] = [(0, 0, 900, 1000), (900, 0, 500, 600)]  # nothing is shown below the second one
        for position in (None, (1200, 900)):
            b = button(position)
            assert area(b.win.winfo_x(), b.win.winfo_y())
    finally:
        app.destroy()
        tk_ui._photos.clear()
        tk_ui._family_cache.clear()
