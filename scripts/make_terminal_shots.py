"""Render captured CLI output as terminal-style SVG screenshots (docs/assets/term-<name>.svg).

Usage: uv run python scripts/make_terminal_shots.py <name> <title> <command shown> <captured.txt>

The captured text must come from a real run; this script only wraps and colors it. Plain SVG text
with an explicit monospace font stack (no CSS classes or web fonts), so it renders the same on
GitHub and in other SVG renderers.
"""
from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

MONO = "'DejaVu Sans Mono', Menlo, Consolas, 'Liberation Mono', SFMono-Regular, monospace"
DEFAULT = "#d1d5db"
RULES = [  # (regex, color, bold) applied in order; later rules win
    (r"\b(exp|ev|ms|T|P|F|q|h)-\d{3,4}\b", "#7dd3fc", False),
    (r"awaiting_agent|not_reviewed|proposed|needs_definition", "#fcd34d", False),
    (r"\bcompleted\b|\bsucceeded\b|\bcurrent\b|consistent|\bpassed\b", "#4ade80", False),
    (r"`[^`]+`", "#c4b5fd", False),
    (r"not_release_ready|FAIL", "#f87171", True),
    (r"^\[ok\]", "#4ade80", True),
    (r"^(Experiments|Snapshots|Manuscripts|Tasks|Proposals|Next actions)\b[^:\n]*:", "#f8fafc", True),
    (r"^checks: .*", "#f8fafc", True),
]
WIDTH, CW, LH, PAD = 118, 8.4, 21, 22


def colorize(line: str) -> list[tuple[str, bool]]:
    style = [(DEFAULT, False)] * len(line)
    for rx, color, bold in RULES:
        for m in re.finditer(rx, line):
            for i in range(m.start(), m.end()):
                style[i] = (color, bold)
    return style


def wrap(line: str) -> list[tuple[str, list]]:
    style = colorize(line)
    out, start = [], 0
    while start < len(line) or not out:
        end = start + WIDTH
        if end < len(line):
            cut = line.rfind(" ", start, end)
            end = cut + 1 if cut > start else end
        out.append((line[start:end], style[start:end]))
        start = end
        if start >= len(line):
            break
    return out


def render(title: str, command: str, text: str) -> str:
    rows: list[tuple[str, list]] = [("$ " + command, [("#4ade80", True)] * 2 + [("#f8fafc", True)] * len(command))]
    for line in text.rstrip("\n").splitlines():
        rows += wrap(line)
    W = int(PAD * 2 + WIDTH * CW)
    H = 54 + len(rows) * LH + PAD
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
         f'<rect width="{W}" height="{H}" rx="14" fill="#0d1117" stroke="#30363d"/>',
         f'<rect width="{W}" height="36" rx="14" fill="#161b22"/><rect y="22" width="{W}" height="14" fill="#161b22"/>',
         '<circle cx="22" cy="18" r="6" fill="#ff5f57"/><circle cx="42" cy="18" r="6" fill="#febc2e"/>'
         '<circle cx="62" cy="18" r="6" fill="#28c840"/>',
         f'<text x="{W / 2}" y="23" font-family="{MONO}" font-size="13" fill="#8b949e" '
         f'text-anchor="middle">{escape(title)}</text>']
    y = 54 + 12
    for chunk, style in rows:
        spans, i = [], 0
        while i < len(chunk):
            j = i
            while j < len(chunk) and style[j] == style[i]:
                j += 1
            color, bold = style[i]
            w = ' font-weight="700"' if bold else ""
            spans.append(f'<tspan fill="{color}"{w}>{escape(chunk[i:j])}</tspan>')
            i = j
        s.append(f'<text x="{PAD}" y="{y}" font-family="{MONO}" font-size="14" xml:space="preserve">'
                 + "".join(spans) + "</text>")
        y += LH
    s.append("</svg>")
    return "\n".join(s)


if __name__ == "__main__":
    name, title, command, src = sys.argv[1:5]
    out = Path(__file__).resolve().parents[1] / "docs" / "assets" / f"term-{name}.svg"
    out.write_text(render(title, command, Path(src).read_text()))
    print("wrote", out)
