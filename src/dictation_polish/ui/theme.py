"""Colors, sizes and labels shared by the Tk (Windows, Linux) and AppKit (macOS) UIs."""

from __future__ import annotations

from typing import Any

# Plan B, "busy stands out": Tailwind green, slate, red. White text on every button color has at least
# 4.5:1 contrast (WCAG AA for normal-size text). See docs/design.md section 7.
THEME: dict[str, Any] = {
    "button": {
        #          resting     hover       pressed     text
        "idle": {"bg": "#15803d", "hover": "#166534", "pressed": "#14532d", "fg": "#ffffff"},
        # Busy turns charcoal so "working, click to cancel" never looks like "ready".
        "busy": {"bg": "#334155", "hover": "#1e293b", "pressed": "#0f172a", "fg": "#ffffff"},
        "ok": {"bg": "#15803d", "hover": "#15803d", "pressed": "#15803d", "fg": "#ffffff"},
        "note": {"bg": "#64748b", "hover": "#64748b", "pressed": "#64748b", "fg": "#ffffff"},
        "fail": {"bg": "#b91c1c", "hover": "#b91c1c", "pressed": "#b91c1c", "fg": "#ffffff"},
    },
    "menu": {
        "bg": "#ffffff", "fg": "#1f2937", "muted": "#6b7280", "icon": "#4b5563",
        "hover": "#f1f5f9", "selected": "#dcfce7", "selected_hover": "#bbf7d0",
        "check": "#15803d", "border": "#d1d5db", "separator": "#e5e7eb",
    },
}

# Sizes in px at 96 dpi (scaled by the screen's DPI) and fonts in points.
SIZES = {
    "button_font": 12, "button_height": 34, "radius": 10, "icon": 16,
    "menu_font": 11, "menu_small_font": 10, "menu_row_pad": 6,
}

# The button's width is fitted to the widest of these plus the controller's
# status words (``fit_texts``), so keep all of them short.
LABELS = {"idle": "Polish", "busy": "Polishing…", "ok": "Done", "fail": "Failed"}
STATE_ICONS = {"idle": "sparkles", "busy": "spinner", "ok": "check", "note": "minus", "fail": "x"}
