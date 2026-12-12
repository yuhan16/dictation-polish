"""macOS UI in AppKit (milestone M5): NSPanel button, menu, result window.

Not implemented yet. Run ``scripts/proto_focus_free_macos.py`` first to check
that a non-activating panel keeps the text box focused.
"""

from __future__ import annotations


def run(cfg) -> int:
    raise SystemExit(
        "The macOS UI is milestone M5 and not implemented yet. "
        "`dictation-polish polish` (stdin -> stdout) already works on macOS."
    )
