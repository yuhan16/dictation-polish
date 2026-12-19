import threading

import pytest

from dictation_polish.config import Timing
from dictation_polish.core.cycle import Mode, Outcome, PolishCycle
from fakes import CrashingBackend, FakeBackend, FakePlatform, backend_error, wait_until

FAST = Timing(copy_wait=0.06, select_all_copy_wait=0.1, paste_restore_delay=0.033,
              key_delay=0.0, modifier_release_timeout=0.05)


def run(platform, backend, max_chars=8000, cancel=None, sleep=None):
    kw = {"sleep": sleep} if sleep else {}
    cycle = PolishCycle(platform, backend, FAST, max_chars=max_chars, **kw)
    return cycle.run(cancel or threading.Event())


def test_selection_mode_replaces_only_selection():
    text = "Intro. um so do X. Outro."
    p = FakePlatform(text, selection=(7, 18))
    b = FakeBackend("Do X.")
    r = run(p, b)
    assert r.outcome is Outcome.PASTED
    assert r.mode is Mode.SELECTION
    assert b.calls == ["um so do X."]
    assert p.text == "Intro. Do X. Outro."
    assert p.clipboard == "old clipboard"


def test_whole_box_when_nothing_selected():
    p = FakePlatform("um hello hello world")
    r = run(p, FakeBackend("Hello world."))
    assert r.outcome is Outcome.PASTED
    assert r.mode is Mode.ALL
    assert p.text == "Hello world."
    assert p.clipboard == "old clipboard"
    assert p.log == ["copy", "select_all", "copy", "select_all", "copy", "paste"]


def test_empty_box_is_nothing_to_polish():
    p = FakePlatform("")
    b = FakeBackend()
    r = run(p, b)
    assert r.outcome is Outcome.NOTHING
    assert b.calls == []
    assert p.clipboard == "old clipboard"
    assert p.paste_count == 0


def test_blank_box_is_nothing_to_polish():
    p = FakePlatform("   \n  ")
    r = run(p, FakeBackend())
    assert r.outcome is Outcome.NOTHING
    assert p.clipboard == "old clipboard"


def test_app_ignoring_copy_is_nothing_to_polish():
    p = FakePlatform("some text")
    p.copy_ignored = True
    r = run(p, FakeBackend())
    assert r.outcome is Outcome.NOTHING
    assert p.clipboard == "old clipboard"


def test_too_long_draft_not_sent():
    p = FakePlatform("x" * 50)
    b = FakeBackend()
    r = run(p, b, max_chars=10)
    assert r.outcome is Outcome.TOO_LONG
    assert b.calls == []
    assert p.text == "x" * 50
    assert p.clipboard == "old clipboard"


def test_window_changed_shows_result():
    p = FakePlatform("um draft")
    b = FakeBackend("Draft.", during=lambda: setattr(p, "window", "other"))
    r = run(p, b)
    assert r.outcome is Outcome.WINDOW_CHANGED
    assert r.outcome.shows_result
    assert r.result == "Draft."
    assert p.text == "um draft"
    assert p.paste_count == 0
    assert p.clipboard == "old clipboard"


def test_text_edited_shows_result():
    p = FakePlatform("um draft")
    b = FakeBackend("Draft.", during=lambda: p.user_types(" more"))
    r = run(p, b)
    assert r.outcome is Outcome.TEXT_CHANGED
    assert p.text == "um draft more"
    assert p.paste_count == 0
    assert p.clipboard == "old clipboard"


def test_selection_lost_shows_result():
    p = FakePlatform("keep um this keep", selection=(5, 12))
    b = FakeBackend("This", during=p.user_click_in_box)
    r = run(p, b)
    assert r.mode is Mode.SELECTION
    assert r.outcome is Outcome.TEXT_CHANGED
    assert p.text == "keep um this keep"
    assert p.paste_count == 0
    assert p.clipboard == "old clipboard"
    # The check re-read must not have selected everything.
    assert p.log.count("select_all") == 0


def test_cancel_during_polishing():
    p = FakePlatform("um draft")
    started = threading.Event()
    b = FakeBackend(wait_for_cancel=True, during=started.set)
    cancel = threading.Event()
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", run(p, b, cancel=cancel)))
    t.start()
    assert started.wait(2)
    cancel.set()
    t.join(2)
    assert box["r"].outcome is Outcome.CANCELLED
    assert p.text == "um draft"
    assert p.paste_count == 0
    assert p.clipboard == "old clipboard"


def test_backend_error():
    p = FakePlatform("um draft")
    r = run(p, FakeBackend(error=backend_error("network down")))
    assert r.outcome is Outcome.ERROR
    assert r.message == "network down"
    assert p.text == "um draft"
    assert p.clipboard == "old clipboard"


def test_backend_crash_is_an_error_not_an_exception():
    p = FakePlatform("um draft")
    r = run(p, CrashingBackend())
    assert r.outcome is Outcome.ERROR
    assert "boom" in r.message
    assert p.clipboard == "old clipboard"


def test_empty_model_output_is_an_error():
    p = FakePlatform("um draft")
    r = run(p, FakeBackend("  "))
    assert r.outcome is Outcome.ERROR
    assert p.text == "um draft"


@pytest.mark.parametrize("output", ["Sure! Here is the polished text: Draft.", "好的，以下是润色后的文本：草稿", "x" * 500])
def test_suspicious_output_not_pasted(output):
    p = FakePlatform("um draft")
    r = run(p, FakeBackend(output))
    assert r.outcome is Outcome.SUSPICIOUS
    assert r.outcome.shows_result
    assert p.paste_count == 0
    assert p.text == "um draft"
    assert p.clipboard == "old clipboard"


def test_wrapped_output_is_unwrapped_before_paste():
    p = FakePlatform("um draft")
    r = run(p, FakeBackend("```\nDraft.\n```"))
    assert r.outcome is Outcome.PASTED
    assert p.text == "Draft."


def test_unchanged_result_is_not_pasted():
    p = FakePlatform("Already clean.")
    r = run(p, FakeBackend("Already clean."))
    assert r.outcome is Outcome.UNCHANGED
    assert p.paste_count == 0
    assert p.clipboard == "old clipboard"


def test_user_copy_during_polishing_survives():
    p = FakePlatform("um draft")
    r = run(p, FakeBackend("Draft.", during=lambda: p.user_copies("copied meanwhile")))
    assert r.outcome is Outcome.PASTED
    assert p.text == "Draft."
    assert p.clipboard == "copied meanwhile"


def test_clipboard_left_alone_if_changed_after_paste():
    p = FakePlatform("um draft")

    def sleep(s):
        if s == FAST.paste_restore_delay:
            p.user_copies("copied right after paste")

    r = run(p, FakeBackend("Draft."), sleep=sleep)
    assert r.outcome is Outcome.PASTED
    assert p.clipboard == "copied right after paste"


def test_modifiers_still_held_does_nothing():
    p = FakePlatform("um draft")
    p.modifiers_down = True
    b = FakeBackend()
    r = run(p, b)
    assert r.outcome is Outcome.MODIFIERS_HELD
    assert p.log == []
    assert b.calls == []


def test_slow_copy_within_wait_still_selection_mode():
    p = FakePlatform("a um b c", selection=(2, 6))
    p.copy_delay = 0.02
    r = run(p, FakeBackend("B"))
    assert r.mode is Mode.SELECTION
    assert r.outcome is Outcome.PASTED
    assert wait_until(lambda: p.text == "a B c")


def test_marker_distinguishes_clipboard_already_holding_selection():
    p = FakePlatform("x um y", selection=(2, 4), clipboard="um")
    r = run(p, FakeBackend("uh"))
    assert r.mode is Mode.SELECTION
    assert p.text == "x uh y"
    assert p.clipboard == "um"


def test_non_text_clipboard_is_cleared_not_left_with_marker():
    p = FakePlatform("um draft", clipboard=None)
    r = run(p, FakeBackend("Draft."))
    assert r.outcome is Outcome.PASTED
    assert p.clipboard == ""


def test_crlf_draft_is_normalized():
    p = FakePlatform("line one\r\num line two")
    b = FakeBackend("Line one.\nLine two.")
    r = run(p, b)
    assert b.calls == ["line one\num line two"]
    assert r.outcome is Outcome.PASTED


@pytest.mark.parametrize("picked, polished, after", [
    ("um first line\n", "First line.", "First line.\nsecond line"),  # triple-click takes the line break too
    ("um first line\nsecond ", "First, second.", "First, second. line"),
])
def test_selection_keeps_its_outer_whitespace(picked, polished, after):
    p = FakePlatform("um first line\nsecond line", selection=(0, len(picked)))
    r = run(p, FakeBackend(polished))
    assert r.outcome is Outcome.PASTED
    assert p.text == after


def test_clean_selection_with_line_break_is_already_clean():
    p = FakePlatform("first line\nsecond line", selection=(0, 11))
    r = run(p, FakeBackend("first line"))
    assert r.outcome is Outcome.UNCHANGED
    assert p.paste_count == 0


def test_failed_clipboard_read_is_not_an_empty_selection():
    """Another program can hold the clipboard for a moment: reading gives None."""
    class Flaky(FakePlatform):
        fail = 0

        def send_copy(self):
            super().send_copy()
            self.fail = 2

        def clipboard_get_text(self):
            if self.fail:
                self.fail -= 1
                return None
            return super().clipboard_get_text()

    p = Flaky("Intro. um so do X. Outro.", selection=(7, 18))
    r = run(p, FakeBackend("Do X."))
    assert (r.outcome, r.mode) == (Outcome.PASTED, Mode.SELECTION)
    assert p.text == "Intro. Do X. Outro."
    assert "select_all" not in p.log


@pytest.mark.parametrize("held_at", [2, 3])  # before the second copy, and before the paste
def test_keys_held_after_the_answer(held_at):
    """Our Ctrl+C and Ctrl+V would become other shortcuts."""
    class Held(FakePlatform):
        asked = 0

        def modifiers_released(self, timeout):
            self.asked += 1
            return self.asked < held_at

    p = Held("um hello")
    r = run(p, FakeBackend("Hello."))
    assert r.outcome is Outcome.NOT_RELEASED and r.outcome.shows_result
    assert (p.text, p.clipboard, p.paste_count) == ("um hello", "old clipboard", 0)
    assert p.log.count("copy") == held_at


def test_cancel_while_waiting_for_the_keys():
    cancel = threading.Event()

    class Cancelling(FakePlatform):
        asked = 0

        def modifiers_released(self, timeout):
            self.asked += 1
            if self.asked == 2:
                cancel.set()
            return True

    p = Cancelling("um hello")
    assert run(p, FakeBackend("Hello."), cancel=cancel).outcome is Outcome.CANCELLED
    assert p.paste_count == 0
