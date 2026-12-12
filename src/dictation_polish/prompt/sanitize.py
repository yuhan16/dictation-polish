"""Clean up model output and decide whether it is safe to paste."""

from __future__ import annotations

import re
from dataclasses import dataclass

ASSISTANT_OPENERS = (
    "sure", "certainly", "of course", "here is", "here's", "here are", "below is",
    "okay, here", "ok, here", "polished:", "polished text:",
    "好的", "以下是", "下面是", "当然", "润色后",
)

_FENCE = re.compile(r"^```[\w-]*\n(.*?)\n?```$", re.S)
_TAGS = re.compile(r"^<(draft|polished|text|output)>\s*(.*?)\s*</\1>$", re.S | re.I)
_QUOTE_PAIRS = {'"': '"', "“": "”", "「": "」", "『": "』", "'": "'"}


@dataclass(frozen=True)
class Checked:
    text: str
    suspicious: str | None = None  # reason; None means OK to paste


class EmptyResult(Exception):
    pass


def strip_wrappers(text: str, draft: str) -> str:
    """Remove a code fence, wrapping tags or quotes the model added around the whole text."""
    out = text.strip()
    for _ in range(3):  # wrappers can nest, e.g. a fence around <draft> tags
        before = out
        if (m := _FENCE.match(out)) and not draft.lstrip().startswith("```"):
            out = m.group(1).strip()
        if (m := _TAGS.match(out)):
            out = m.group(2).strip()
        if len(out) >= 2 and out[0] in _QUOTE_PAIRS and out[-1] == _QUOTE_PAIRS[out[0]]:
            d = draft.strip()
            draft_quoted = len(d) >= 2 and d[0] == out[0] and d[-1] == out[-1]
            inner = out[1:-1]
            if not draft_quoted and out[0] not in inner:
                out = inner.strip()
        if out == before:
            break
    return out


def check(result: str, draft: str) -> Checked:
    text = strip_wrappers(result, draft)
    if not text:
        raise EmptyResult("the model returned an empty result")
    if len(text) > 1.3 * len(draft) + 200:
        return Checked(text, "result is much longer than the draft")
    low = text.lower()
    draft_low = draft.strip().lower()
    for opener in ASSISTANT_OPENERS:
        # The speaker may have said it too ("um, here's what I want ..."): then it's fine.
        if low.startswith(opener) and opener not in draft_low[:80]:
            return Checked(text, f"result starts like an assistant reply ({text[:len(opener)]!r})")
    return Checked(text)
