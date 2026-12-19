"""Small line icons, drawn in code and smoothed, for the button and the menu.

No image files and no packages: each icon is a few strokes and filled shapes
on a 24-unit grid (the same grid as common outline icon sets, stroke 2). It is
rendered into an alpha mask by computing, for every pixel, how far its centre
is from the shapes; pixels on the edge get partial coverage, which gives
smooth edges. Tk's own canvas lines are not smoothed on X11 or Windows.

``mask()`` returns rows of coverage values in 0..1; the Tk side blends them
between a background and a foreground colour.
"""

from __future__ import annotations

import math
from functools import lru_cache

Point = tuple[float, float]

SPINNER_FRAMES = 12


def _arc(cx: float, cy: float, r: float, start: float, end: float, steps: int = 24) -> list[Point]:
    """Points along a circle, angles in degrees, 0 = right, counter-clockwise up."""
    out = []
    for i in range(steps + 1):
        a = math.radians(start + (end - start) * i / steps)
        out.append((cx + r * math.cos(a), cy - r * math.sin(a)))
    return out


def _ellipse(cx: float, cy: float, rx: float, ry: float, steps: int = 32) -> list[Point]:
    return [(cx + rx * math.cos(2 * math.pi * i / steps), cy + ry * math.sin(2 * math.pi * i / steps))
            for i in range(steps + 1)]


def _star(cx: float, cy: float, outer: float, inner: float) -> list[Point]:
    """A four-pointed sparkle."""
    pts = []
    for i in range(8):
        r = outer if i % 2 == 0 else inner
        a = math.radians(90 - 45 * i)
        pts.append((cx + r * math.cos(a), cy - r * math.sin(a)))
    return pts


def shapes(name: str, frame: int) -> list[tuple[str, list[Point]]]:
    """("line", polyline) strokes and ("fill", polygon) areas, on the 24-unit grid."""
    if name == "sparkles":
        return [("fill", _star(10, 14, 8.5, 2.4)), ("fill", _star(18.5, 5.5, 4, 1.2))]
    if name == "spinner":
        start = 90 - frame * (360 / SPINNER_FRAMES)
        return [("line", _arc(12, 12, 8, start, start - 270, 28))]
    if name == "check":
        return [("line", [(5, 12.5), (10, 17.5), (19.5, 7)])]
    if name == "x":
        return [("line", [(6.5, 6.5), (17.5, 17.5)]), ("line", [(17.5, 6.5), (6.5, 17.5)])]
    if name == "minus":
        return [("line", [(6, 12), (18, 12)])]
    if name == "plus":
        return [("line", [(6, 12), (18, 12)]), ("line", [(12, 6), (12, 18)])]
    if name == "copy":
        return [("line", [(9, 8), (19, 8), (20, 9), (20, 19), (19, 20), (9, 20), (8, 19), (8, 9), (9, 8)]),
                ("line", [(16, 8), (16, 5), (15, 4), (5, 4), (4, 5), (4, 15), (5, 16), (8, 16)])]
    if name == "folder":
        return [("line", [(4, 5), (9, 5), (12, 8), (19, 8), (20.5, 9.5), (20.5, 17.5), (19, 19),
                          (5, 19), (3.5, 17.5), (3.5, 6.5), (4, 5)])]
    if name == "eye-off":
        return [("line", _ellipse(12, 12, 9, 5.5)), ("line", _ellipse(12, 12, 2.5, 2.5, 16)),
                ("line", [(4, 4), (20, 20)])]
    if name == "power":
        return [("line", _arc(12, 13, 7.5, 60, -240, 30)), ("line", [(12, 3.5), (12, 12)])]
    if name == "sliders":
        out = []
        for y, knob in ((6, 15), (12, 8), (18, 14)):
            out += [("line", [(4, y), (knob - 2.5, y)]), ("line", [(knob + 2.5, y), (20, y)]),
                    ("line", _ellipse(knob, y, 2.2, 2.2, 16))]
        return out
    raise KeyError(f"unknown icon {name!r}")


ICONS = ("sparkles", "spinner", "check", "x", "minus", "copy", "folder", "eye-off", "power", "sliders", "plus")


def _seg_dist(px: float, py: float, a: Point, b: Point) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _inside(px: float, py: float, poly: list[Point]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


@lru_cache(maxsize=256)
def mask(name: str, size: int, frame: int = 0, stroke: float = 2.0) -> tuple[tuple[float, ...], ...]:
    """Coverage (0..1) for each pixel of a ``size`` x ``size`` icon."""
    k = size / 24.0
    half = stroke * k / 2
    parts = []
    for kind, pts in shapes(name, frame):
        pts = [(x * k, y * k) for x, y in pts]
        if kind == "fill":
            pts = pts + [pts[0]]
        segs = list(zip(pts, pts[1:], strict=False))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        pad = half + 1
        parts.append((kind, pts, segs, (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)))

    rows = []
    for y in range(size):
        row = []
        cy = y + 0.5
        for x in range(size):
            cx = x + 0.5
            cov = 0.0
            for kind, pts, segs, (x0, y0, x1, y1) in parts:
                if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                    continue
                d = min(_seg_dist(cx, cy, a, b) for a, b in segs)
                if kind == "line":
                    c = half - d + 0.5
                else:
                    c = d + 0.5 if _inside(cx, cy, pts) else 0.5 - d
                cov = max(cov, min(1.0, max(0.0, c)))
            row.append(cov)
        rows.append(tuple(row))
    return tuple(rows)


def blend(bg: str, fg: str, cov: float) -> str:
    """Mix two #rrggbb colours."""
    b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
    f = [int(fg[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(bv + (fv - bv) * cov):02x}" for bv, fv in zip(b, f, strict=True))
