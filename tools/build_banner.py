#!/usr/bin/env python3
"""Generate assets/stratavac-hero.svg — the README banner.

Deterministic, standard-library only. Regenerate with:

    python tools/build_banner.py

The chart is an *illustrative* pump-down trace (log pressure vs time),
rendered as an ordered-dither (Bayer 4x4) dot field under an exponential
decay curve. It is not measured data; the banner says so. Animation is
declarative SMIL only — no script — so it plays inside a GitHub <img>.
"""

from __future__ import annotations

import math
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "assets" / "stratavac-hero.svg"

# Palette: zinc scale + one sky accent, matching the Phasor house style.
BG = "#09090b"
BORDER = "#27272a"
INK = "#fafafa"
ZINC_300 = "#d4d4d8"
ZINC_400 = "#a1a1aa"
ZINC_500 = "#71717a"
ZINC_600 = "#52525b"
SKY = "#38bdf8"
SKY_SOFT = "#7dd3fc"
CYAN_DEEP = "#075985"
CYAN_MID = "#0284c7"

# Plot geometry (log10 pressure, 10^3 at top down to 10^0 at bottom).
PX0, PX1 = 684, 1152
PY0, PY1 = 96, 364
PERIOD = 6.0  # seconds; sweep, readout cycle, and curve draw share it

BAYER4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def log_pressure(u: float) -> float:
    """Exponential pump-down on a log10 axis: 3.0 -> 0.75 over u in [0, 1]."""
    return 3.0 - 2.25 * (1.0 - math.exp(-3.2 * u)) / (1.0 - math.exp(-3.2))


def curve_y(u: float) -> float:
    return PY0 + (3.0 - log_pressure(u)) / 3.0 * (PY1 - PY0)


def curve_path(step_px: float = 8.0) -> tuple[str, float]:
    points: list[tuple[float, float]] = []
    x = PX0
    while x <= PX1:
        points.append((x, curve_y((x - PX0) / (PX1 - PX0))))
        x += step_px
    if points[-1][0] != PX1:
        points.append((PX1, curve_y(1.0)))
    d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in points)
    length = sum(
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
    )
    return d, length


def dither_field() -> tuple[list[str], int]:
    """Dots under the curve; density grows with depth (ordered Bayer dither)."""
    groups: list[list[str]] = [[] for _ in range(6)]
    count = 0
    spacing = 9
    col = 0
    x = PX0 + spacing
    while x < PX1:
        u = (x - PX0) / (PX1 - PX0)
        cy = curve_y(u)
        row = 0
        y = PY0 + spacing
        while y < PY1:
            if y >= cy - 1.0:
                depth = max(0.0, (y - cy) / max(PY1 - cy, 1.0))
                accept = 0.30 + 0.70 * depth**0.9
                bayer = (BAYER4[row % 4][col % 4] + 0.5) / 16.0
                if bayer < accept:
                    if depth < 0.34:
                        fill, opacity = CYAN_DEEP, ".62"
                    elif depth < 0.72:
                        fill, opacity = CYAN_MID, ".8"
                    else:
                        fill, opacity = SKY, ".95"
                    r = 1.35 + depth * 0.75
                    groups[(col // 9) % 6].append(
                        f'<circle cx="{x}" cy="{y}" r="{r:.2f}" fill="{fill}" opacity="{opacity}"/>'
                    )
                    count += 1
            y += spacing
            row += 1
        x += spacing
        col += 1
    parts: list[str] = []
    for phase, dots in enumerate(groups):
        begin = f' begin="-{phase:.0f}s"' if phase else ""
        parts.append(
            f'<g opacity=".8"><animate attributeName="opacity" values=".62;1;.62" '
            f'keyTimes="0;.5;1" dur="{PERIOD}s"{begin} repeatCount="indefinite"/>'
            + "".join(dots)
            + "</g>"
        )
    return parts, count


def readout_states() -> str:
    """Three crossfading VAC1 readings, synced to the 6 s sweep thirds."""
    mono = "ui-monospace,SFMono-Regular,Consolas,monospace"
    states = [
        ("VAC1 1.00E+2", "1;1;0;0;1", "0;.28;.34;.96;1"),
        ("VAC1 2.40E+1", "0;0;1;1;0;0", "0;.31;.37;.61;.67;1"),
        ("VAC1 8.00E+0", "0;0;1;1;0", "0;.64;.70;.94;1"),
    ]
    parts = [
        f'<rect x="{PX0 + 8}" y="{PY0 + 10}" width="212" height="68" rx="6" fill="#09090b" opacity=".82" stroke="{BORDER}" stroke-width=".7"/>',
        f'<text x="{PX0 + 24}" y="{PY0 + 36}" font-family="{mono}" font-size="13" fill="{ZINC_500}" letter-spacing="2">POLL</text>'
    ]
    for label, values, key_times in states:
        parts.append(
            f'<g opacity="0"><animate attributeName="opacity" values="{values}" '
            f'keyTimes="{key_times}" dur="{PERIOD}s" repeatCount="indefinite"/>'
            f'<text x="{PX0 + 24}" y="{PY0 + 64}" font-family="{mono}" font-size="19" fill="#e0f2fe">{label}</text></g>'
        )
    return "".join(parts)


def pressure_bars() -> str:
    """Descending bars under the tagline — the same decay, as a bar sketch."""
    baseline = 392
    parts = []
    for i in range(28):
        x = 58 + i * 16
        h = 2.5 + 25.0 * math.exp(-i * 0.11)
        fill = SKY if i % 5 == 0 else "#3f3f46"
        opacity = ".9" if i % 5 == 0 else ".65"
        parts.append(
            f'<rect x="{x}" y="{baseline - h:.1f}" width="9" height="{h:.1f}" fill="{fill}" opacity="{opacity}"/>'
        )
    return "".join(parts)


def build() -> str:
    d, length = curve_path()
    dot_groups, dot_count = dither_field()

    grid_v = "".join(
        f'<line x1="{x}" y1="{PY0}" x2="{x}" y2="{PY1}" stroke="{BORDER}" stroke-width=".6" opacity=".55"/>'
        for x in range(PX0 + 46, PX1, 46)
    )
    tick_lines = []
    tick_labels = []
    for label, logp in (("1000", 3), ("100", 2), ("10", 1), ("1", 0)):
        y = PY0 + (3 - logp) / 3 * (PY1 - PY0)
        tick_lines.append(
            f'<line x1="{PX0}" y1="{y:.0f}" x2="{PX1}" y2="{y:.0f}" stroke="{BORDER}" stroke-width=".7"/>'
        )
        tick_labels.append(
            f'<text x="{PX0 - 10}" y="{y + 4:.0f}" text-anchor="end" font-size="11" fill="{ZINC_500}">{label}</text>'
        )

    corner_paths = [
        f"M {PX0 - 8} {PY0 + 4} L {PX0 - 8} {PY0 - 8} L {PX0 + 4} {PY0 - 8}",
        f"M {PX1 - 4} {PY0 - 8} L {PX1 + 8} {PY0 - 8} L {PX1 + 8} {PY0 + 4}",
        f"M {PX0 - 8} {PY1 - 4} L {PX0 - 8} {PY1 + 8} L {PX0 + 4} {PY1 + 8}",
        f"M {PX1 - 4} {PY1 + 8} L {PX1 + 8} {PY1 + 8} L {PX1 + 8} {PY1 - 4}",
    ]
    corners = "".join(
        f'<path d="{p}" stroke="{ZINC_600}" stroke-width="1.4" fill="none"/>' for p in corner_paths
    )

    svg = "".join(
        [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 450" role="img" aria-labelledby="title description">',
            "<title id=\"title\">stratavac — poll the gauge, prove every byte</title>",
            "<desc id=\"description\">A dithered pump-down pressure chart for the StrataVac serial protocol, generated by tools/build_banner.py. Illustrative trace, not measured data. No JavaScript required.</desc>",
            f'<rect width="1200" height="450" rx="15" fill="{BG}"/>',
            f'<rect x=".5" y=".5" width="1199" height="449" rx="14.5" fill="none" stroke="{BORDER}"/>',
            f'<clipPath id="plot"><rect x="{PX0 - 16}" y="{PY0 - 16}" width="{PX1 - PX0 + 32}" height="{PY1 - PY0 + 32}"/></clipPath>',
            # ---- chart panel
            f'<g clip-path="url(#plot)">{grid_v}{"".join(tick_lines)}',
            *dot_groups,
            f'<path d="{d}" fill="none" stroke="#155e75" stroke-width="1.3" opacity=".85"/>',
            '<g><animate attributeName="opacity" values="0;1;1;0;0" keyTimes="0;.04;.88;.96;1" dur="6s" repeatCount="indefinite"/>',
            f'<path d="{d}" fill="none" stroke="{SKY_SOFT}" stroke-width="2" stroke-linecap="round" stroke-dasharray="{length:.0f}" stroke-dashoffset="{length:.0f}">'
            f'<animate attributeName="stroke-dashoffset" values="{length:.0f};0;0" keyTimes="0;.55;1" dur="{PERIOD}s" repeatCount="indefinite"/></path>',
            f'<line x1="{PX0}" y1="{PY0 - 10}" x2="{PX0}" y2="{PY1 + 10}" stroke="#e0f2fe" stroke-width="1" opacity=".35">'
            f'<animate attributeName="x1" values="{PX0};{PX1};{PX1}" keyTimes="0;.55;1" calcMode="linear" dur="{PERIOD}s" repeatCount="indefinite"/>'
            f'<animate attributeName="x2" values="{PX0};{PX1};{PX1}" keyTimes="0;.55;1" calcMode="linear" dur="{PERIOD}s" repeatCount="indefinite"/></line>',
            f'<circle r="3.4" fill="#e0f2fe"><animateMotion dur="{PERIOD}s" repeatCount="indefinite" keyPoints="0;1;1" keyTimes="0;.55;1" calcMode="linear" path="{d}"/></circle>',
            "</g>",
            "</g>",
            "".join(tick_labels),
            corners,
            readout_states(),
            f'<text x="{PX0}" y="72" font-size="11" letter-spacing="2.6" fill="{ZINC_500}">PUMP-DOWN — LOG PRESSURE, DITHERED</text>',
            f'<text x="1144" y="417" text-anchor="end" font-size="10" letter-spacing="2.2" fill="{ZINC_500}">ILLUSTRATIVE TRACE · NOT MEASURED</text>',
            # ---- left type block
            '<g font-family="Inter,Segoe UI,Arial,sans-serif">',
            f'<rect x="56" y="52" width="8" height="8" rx="1.3" fill="{SKY}"/>',
            f'<text x="79" y="60" font-size="15" fill="{ZINC_400}" letter-spacing="3">VACUUM GAUGE DRIVER</text>',
            f'<text x="58" y="196" font-size="92" font-weight="780" letter-spacing="-3" fill="{INK}">STRATAVAC</text>',
            f'<rect x="58" y="224" width="58" height="3.2" rx="1" fill="{SKY}"/>',
            f'<rect x="126" y="224" width="18" height="3.2" rx="1" fill="#3f3f46"/>',
            f'<text x="57" y="268" font-size="23" font-weight="450" fill="#e4e4e7">Poll the gauge.</text>',
            f'<text x="57" y="299" font-size="23" font-weight="450" fill="{ZINC_400}">Prove every byte.</text>',
            f'<text x="58" y="344" font-size="12" letter-spacing="2.6" fill="{ZINC_500}">115200 8N1 · LF-TERMINATED QUERIES</text>',
            pressure_bars(),
            f'<text x="58" y="417" font-size="11" letter-spacing="2.7" fill="{ZINC_500}">READ-ONLY BY DEFAULT · EVIDENCE-TAGGED PROTOCOL</text>',
            "</g>",
            "</svg>",
        ]
    )
    print(f"dots={dot_count} curve_length={length:.0f} bytes={len(svg.encode())}")
    return svg, dot_count


def main() -> None:
    svg, _ = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(svg, encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
