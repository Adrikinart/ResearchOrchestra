"""Generate the README diagrams (SVG) in docs/assets/. Pure Python, no dependencies.

Run: uv run python scripts/make_diagrams.py
"""
from __future__ import annotations

from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets"
SANS = "Inter, 'Segoe UI', Helvetica, Arial, 'Liberation Sans', 'DejaVu Sans', sans-serif"
MONO = "'DejaVu Sans Mono', Menlo, Consolas, 'Liberation Mono', SFMono-Regular, monospace"
BG, PANEL, MUTED, TEXT = "#0d1324", "#111a30", "#94a3b8", "#e2e8f0"
ACTOR = {  # fill, stroke, accent, label
    "claude": ("#1c1537", "#8b5cf6", "#c4b5fd", "CLAUDE CODE SESSION"),
    "ro": ("#0a2233", "#0ea5e9", "#7dd3fc", "ro CLI · DETERMINISTIC"),
    "you": ("#2a1c06", "#f59e0b", "#fcd34d", "YOU · RECORDED DECISION"),
}
UP = {"NanoResearch": ("#14532d", "#4ade80"), "PaperOrchestra": ("#500724", "#f472b6")}


def t(x, y, s, size=14, fill=TEXT, weight="normal", family=SANS, anchor="start", extra=""):
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}" {extra}>{escape(s)}</text>')


def defs():
    return f"""<defs>
  <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M0,0 L10,5 L0,10 z" fill="#64748b"/></marker>
  <marker id="arrg" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M0,0 L10,5 L0,10 z" fill="#4ade80"/></marker>
  <marker id="arra" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M0,0 L10,5 L0,10 z" fill="#fcd34d"/></marker>
  <radialGradient id="bg" cx="50%" cy="40%" r="75%">
    <stop offset="0%" stop-color="#16213e"/><stop offset="100%" stop-color="{BG}"/></radialGradient>
  <filter id="sh" x="-10%" y="-10%" width="120%" height="140%">
    <feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#000" flood-opacity="0.45"/></filter>
</defs>"""


def pill(x, y, label, fill, stroke, size=10.5, pad=8):
    w = len(label) * size * 0.68 + 2 * pad
    return (f'<rect x="{x}" y="{y}" width="{w:.0f}" height="{size + 9}" rx="{(size + 9) / 2}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="1"/>' + t(x + pad, y + size + 3, label, size, stroke, "600")), w


def node(x, y, w, h, num, title, actor, outcome, cmd, upstream=None):
    fill, stroke, accent, label = ACTOR[actor]
    out = [f'<g filter="url(#sh)"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{fill}" '
           f'stroke="{stroke}" stroke-width="1.6"/></g>',
           f'<circle cx="{x + 24}" cy="{y + 26}" r="13" fill="{stroke}"/>',
           t(x + 24, y + 31, str(num), 13, "#0b1020", "700", anchor="middle"),
           t(x + 45, y + 31, title, 14.5, "#f8fafc", "700"),
           t(x + 16, y + 55, label, 9.5, accent, "700", extra='letter-spacing="0.8"'),
           t(x + 16, y + 74, outcome, 11.5, MUTED),
           f'<rect x="{x + 10}" y="{y + h - 34}" width="{w - 20}" height="24" rx="6" fill="#000000" '
           f'fill-opacity="0.35" stroke="{stroke}" stroke-opacity="0.35"/>',
           t(x + 18, y + h - 17, cmd, 12, "#e2e8f0", "500", MONO)]
    if upstream:
        f2, s2 = UP[upstream]
        p, pw = pill(0, 0, upstream, f2, s2)
        out.append(f'<g transform="translate({x + w - pw - 10},{y - 10})">{p}</g>')
    return "\n".join(out)


def research_loop() -> str:
    W, H = 1580, 866
    w, h, gap, m = 228, 118, 20, 48
    xs = [m + i * (w + gap) for i in range(6)]
    top, bot = 132, 548
    steps_top = [
        (1, "Research question", "you", "q-001.yaml", "ro question add", None),
        (2, "Ideation", "claude", "literature · gaps · hypotheses", "/research-task T-…", "NanoResearch"),
        (3, "Plan & protocol", "claude", "h-001 · protocol · exp-001", "/research-plan q-001", "NanoResearch"),
        (4, "Implementation", "claude", "src/ · configs/ (+ preflight)", "/research-implement", None),
        (5, "Execution", "ro", "attempts · logs · metrics", "ro run exp-001", None),
        (6, "Evidence snapshot", "ro", "ev-0001 · hashed, read-only", "ro evidence freeze", None),
    ]
    steps_bot = [  # drawn right -> left
        (7, "Analysis", "claude", "analysis.md (labeled)", "/research-analyze", "NanoResearch"),
        (8, "Scientific review", "you", "accepted / rejected + why", "ro evidence review", None),
        (9, "Manuscript", "claude", "export → draft → PDF", "/research-write ms-…", "PaperOrchestra"),
        (10, "Claim audit", "ro", "consistent · unsupported …", "ro audit claims", None),
        (11, "Review pass", "claude", "typed findings F-…", "/research-review", None),
        (12, "Proposal & decision", "you", "exp-002 defined, not run", "ro proposal decide", None),
    ]
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', defs(),
         f'<rect width="{W}" height="{H}" rx="22" fill="url(#bg)"/>',
         t(m, 62, "The iterative research loop", 28, "#f8fafc", "800"),
         t(m, 92, "Claude Code does the reasoning · ro records, validates and freezes every step · you make the "
                  "protected decisions", 15.5, MUTED)]
    cy_top, cy_bot = top + h / 2, bot + h / 2
    for i in range(5):  # top arrows
        s.append(f'<line x1="{xs[i] + w + 2}" y1="{cy_top}" x2="{xs[i + 1] - 4}" y2="{cy_top}" stroke="#64748b" '
                 f'stroke-width="2.2" marker-end="url(#arr)"/>')
    for i in range(5, 0, -1):  # bottom arrows right->left
        s.append(f'<line x1="{xs[i] - 2}" y1="{cy_bot}" x2="{xs[i - 1] + w + 4}" y2="{cy_bot}" stroke="#64748b" '
                 f'stroke-width="2.2" marker-end="url(#arr)"/>')
    rx = xs[5] + w
    s.append(f'<path d="M{rx + 2} {cy_top} C {rx + 40} {cy_top}, {rx + 40} {cy_top + 20}, {rx + 40} {cy_top + 60} '
             f'L {rx + 40} {cy_bot - 60} C {rx + 40} {cy_bot - 20}, {rx + 40} {cy_bot}, {rx + 6} {cy_bot}" '
             f'fill="none" stroke="#64748b" stroke-width="2.2" marker-end="url(#arr)"/>')
    # loop back 12 -> 3
    x12c, x3c = xs[0] + w / 2, xs[2] + w / 2
    yb = 292
    s.append(f'<path d="M{x12c} {bot - 2} L {x12c} {yb + 16} Q {x12c} {yb} {x12c + 16} {yb} L {x3c - 16} {yb} '
             f'Q {x3c} {yb} {x3c} {yb - 16} L {x3c} {top + h + 6}" fill="none" stroke="#fcd34d" stroke-width="2.4" '
             f'stroke-dasharray="7 6" marker-end="url(#arra)"/>')
    s.append(t(x12c + 24, yb + 21, "next iteration: an accepted proposal becomes a new ExperimentDefinition",
               12.5, "#fcd34d", "600"))
    # hub
    hx, hy, hw, hh = 330, 332, 920, 190
    s.append(f'<rect x="{hx}" y="{hy}" width="{hw}" height="{hh}" rx="18" fill="{PANEL}" stroke="#334155" '
             f'stroke-width="1.4" stroke-dasharray="5 5"/>')
    s.append(t(hx + hw / 2, hy + 34, "ResearchOrchestra core — one canonical, locked, journaled state store",
               16.5, "#7dd3fc", "700", anchor="middle"))
    bullets = [
        ("Provenance", "argv · code revision · config · data & split hashes · env"),
        ("Fingerprints", "changed protocol/config/data/code → only dependents go stale"),
        ("Evidence", "immutable hashed snapshots are the only source of numbers"),
        ("Task packets", "prepared → awaiting_agent → validated; never assumed done"),
    ]
    for k, (head, body) in enumerate(bullets):
        bx = hx + 34 + (k % 2) * 450
        by = hy + 74 + (k // 2) * 46
        s.append(f'<circle cx="{bx}" cy="{by - 5}" r="4" fill="#38bdf8"/>')
        s.append(t(bx + 12, by, head, 13.5, "#f1f5f9", "700"))
        s.append(t(bx + 12, by + 19, body, 12.5, MUTED))
    s.append(t(hx + hw / 2, hy + hh - 14, "guards: budget · protected protocol · splits · release conditions R1–R13",
               12, "#64748b", "600", anchor="middle"))
    for (num, title, actor, outc, cmd, up), x in zip(steps_top, xs, strict=True):
        s.append(node(x, top, w, h, num, title, actor, outc, cmd, up))
    for (num, title, actor, outc, cmd, up), x in zip(steps_bot, list(reversed(xs)), strict=True):
        s.append(node(x, bot, w, h, num, title, actor, outc, cmd, up))
    s.append(t(m - 2, top - 16, "START", 11, "#fcd34d", "800", extra='letter-spacing="1.5"'))
    # exit
    x10c = xs[2] + w / 2  # bottom row is drawn right->left: node 10 sits at xs[2]
    s.append(f'<line x1="{x10c}" y1="{bot + h + 2}" x2="{x10c}" y2="{bot + h + 40}" stroke="#4ade80" '
             f'stroke-width="2.4" marker-end="url(#arrg)"/>')
    s.append(t(x10c + 10, bot + h + 26, "ro audit release", 12, "#4ade80", "600", MONO))
    ex, ey, ew = x10c - 330, bot + h + 46, 660
    s.append(f'<rect x="{ex}" y="{ey}" width="{ew}" height="38" rx="19" fill="#052e16" stroke="#4ade80" '
             f'stroke-width="1.6"/>')
    s.append(t(x10c, ey + 25, "Paper ready: all release conditions pass + your sign-off → final/paper.pdf", 13.5,
               "#bbf7d0", "700", anchor="middle"))
    # legend
    ly = H - 52
    lx = m
    for actor in ("claude", "ro", "you"):
        fill, stroke, accent, label = ACTOR[actor]
        name = {"claude": "Claude Code session (reasoning)",
                "ro": "ro CLI (deterministic, recorded)",
                "you": "your recorded decision"}[actor]
        s.append(f'<rect x="{lx}" y="{ly - 13}" width="18" height="18" rx="5" fill="{fill}" stroke="{stroke}" '
                 f'stroke-width="1.6"/>')
        s.append(t(lx + 26, ly + 1, name, 12.5, TEXT))
        lx += 26 + len(name) * 7.2 + 30
    for up in ("NanoResearch", "PaperOrchestra"):
        p, pw = pill(0, 0, up, *UP[up])
        s.append(f'<g transform="translate({lx},{ly - 14})">{p}</g>')
        lx += pw + 10
    s.append(t(lx + 4, ly + 1, "pinned upstream procedure used", 12.5, TEXT))
    s.append("</svg>")
    return "\n".join(s)


def panel(x, y, w, h, stroke, fill=PANEL, rx=18, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="1.6"{d}/>')


def chip(x, y, label, stroke, size=12, mono=True, fill="#00000055"):
    w = len(label) * size * (0.62 if mono else 0.58) + 18
    return (f'<rect x="{x}" y="{y}" width="{w:.0f}" height="{size + 12}" rx="7" fill="{fill}" stroke="{stroke}" '
            f'stroke-opacity="0.6"/>' + t(x + 9, y + size + 5, label, size, TEXT, "500", MONO if mono else SANS)), w


def bullets(x, y, items, width_chars=52, size=12.5, gap=8, color=MUTED, head_color="#f1f5f9"):
    """items: list of (head, text). Wraps text roughly by character count."""
    out, cy = [], y
    for head, body in items:
        out.append(t(x, cy, head, size + 1, head_color, "700"))
        cy += size + 7
        words, line = body.split(), ""
        for wd in words:
            if len(line) + len(wd) + 1 > width_chars:
                out.append(t(x, cy, line, size, color))
                cy += size + 5
                line = wd
            else:
                line = (line + " " + wd).strip()
        if line:
            out.append(t(x, cy, line, size, color))
            cy += size + 5
        cy += gap
    return "\n".join(out), cy


def arrow(x1, y1, x2, y2, color="#64748b", marker="arr", width=2.2, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}"{d} '
            f'marker-end="url(#{marker})"/>')


def architecture() -> str:
    W, H = 1580, 900
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', defs(),
         f'<rect width="{W}" height="{H}" rx="22" fill="url(#bg)"/>',
         t(48, 62, "Architecture & ownership", 28, "#f8fafc", "800"),
         t(48, 92, "Two cooperating layers: Claude Code reasons, ro records and validates. Each upstream keeps its "
                   "own workspace; adapters link them.", 15.5, MUTED)]
    # top band: Claude Code
    s.append(panel(48, 120, 1484, 150, "#8b5cf6", "#1c1537"))
    s.append(t(72, 152, "Host Claude Code session — the reasoning runtime", 17, "#c4b5fd", "700"))
    s.append(t(72, 176, "literature · hypotheses · code · analysis · writing · semantic review — "
                        "follows task packets, loads pinned upstream instructions by explicit path, never edits "
                        "state or evidence", 13, MUTED))
    x = 72
    for name in ["/research-init", "/research-plan", "/research-implement", "/research-experiment",
                 "/research-analyze", "/research-export", "/research-write", "/research-review",
                 "/research-status", "/research-task"]:
        c, w = chip(x, 192, name, "#8b5cf6", 11.5)
        s.append(c)
        x += w + 8
    x = 72
    s.append(t(72, 250, "roles:", 12, "#c4b5fd", "700"))
    x = 120
    for name in ["orchestrator", "experiment-engineer", "methodology-reviewer", "manuscript-reviewer"]:
        c, w = chip(x, 234, name, "#a78bfa", 11.5, mono=False)
        s.append(c)
        x += w + 8
    # columns
    cy, ch = 330, 330
    # NanoResearch
    s.append(panel(48, cy, 400, ch, "#4ade80", "#0c2117"))
    s.append(t(72, cy + 34, "NanoResearch", 19, "#86efac", "800"))
    p_, _ = pill(0, 0, "pinned 584fd06 · MIT", "#14532d", "#4ade80")
    s.append(f'<g transform="translate({276},{cy + 18})">{p_}</g>')
    b, _ = bullets(72, cy + 70, [
        ("Agent-mediated stages", "ideation · planning · coding · analysis: Claude follows the vendored, pinned "
                                  "command files through task packets (explicit workspace, no SLURM)."),
        ("Import", "both manifest dialects, both blueprint shapes, raw results: byte-identical copies, "
                   "explicit provenance gaps, idempotent."),
        ("Not used in V1", "its execution path (SLURM 30-day jobs, unbounded installs); experiments run "
                           "through ro run instead."),
    ], width_chars=46)
    s.append(b)
    # core
    s.append(panel(540, cy, 500, ch, "#0ea5e9", "#0a1c2c"))
    s.append(t(564, cy + 34, "ResearchOrchestra core", 19, "#7dd3fc", "800"))
    p_, _ = pill(0, 0, "ro · deterministic", "#0a2233", "#38bdf8")
    s.append(f'<g transform="translate({872},{cy + 18})">{p_}</g>')
    mods = [("Task packets", "prepare → awaiting → validated"),
            ("State store", "atomic · locked · journaled"),
            ("Bounded executor", "argv · timeout · process group"),
            ("Evidence snapshots", "immutable · hashed · rendered"),
            ("Audit + release gate", "per-claim checks · R1–R13"),
            ("Governance", "budget · protocol · decisions")]
    for k, (head, body) in enumerate(mods):
        my = cy + 56 + k * 44
        s.append(f'<rect x="564" y="{my}" width="452" height="36" rx="9" fill="#0b2a40" stroke="#0ea5e9" '
                 f'stroke-opacity="0.5"/>')
        s.append(t(578, my + 23, head, 13.5, "#e0f2fe", "700"))
        s.append(t(800, my + 23, body, 12, MUTED))
    # PaperOrchestra
    s.append(panel(1132, cy, 400, ch, "#f472b6", "#230b18"))
    s.append(t(1156, cy + 34, "PaperOrchestra", 19, "#f9a8d4", "800"))
    p_, _ = pill(0, 0, "pinned bd37acd · MIT", "#500724", "#f472b6")
    s.append(f'<g transform="translate({1360},{cy + 18})">{p_}</g>')
    b, _ = bullets(1156, cy + 70, [
        ("Writing pipeline (skills)", "outline → plotting ∥ literature review → section writing → refinement, "
                                      "from complete pinned skill trees installed in the study."),
        ("Validated at export", "init_workspace · validate_inputs · idea density · log_provenance --strict, "
                                "plus strict log checks by ro."),
        ("Retained in audits", "claim_evidence_gate · numeric_consistency · metric_sanity · redaction scans "
                               "(raw reports, heuristics)."),
    ], width_chars=46)
    s.append(b)
    # arrows between columns
    ay = cy + 150
    s.append(arrow(450, ay, 536, ay, "#4ade80", "arrg", 2.4))
    s.append(t(494, ay - 12, "import", 12, "#86efac", "600", anchor="middle"))
    s.append(t(494, ay + 22, "+ packets", 12, "#86efac", "600", anchor="middle"))
    s.append(arrow(1042, ay - 24, 1128, ay - 24, "#7dd3fc", "arr", 2.4))
    s.append(t(1086, ay - 36, "snapshot", 12, "#7dd3fc", "600", anchor="middle"))
    s.append(t(1086, ay - 4, "→ inputs/", 11.5, "#7dd3fc", "600", anchor="middle"))
    s.append(arrow(1130, ay + 40, 1046, ay + 40, "#f9a8d4", "arr", 2.4))
    s.append(t(1088, ay + 62, "claims", 11.5, "#f9a8d4", "600", anchor="middle"))
    # vertical arrows top band <-> core
    s.append(arrow(740, 276, 740, cy - 6, "#c4b5fd", "arr", 2.2))
    s.append(t(728, 306, "task packets (TASK.md)", 12, "#c4b5fd", "600", anchor="end"))
    s.append(arrow(840, cy - 4, 840, 278, "#7dd3fc", "arr", 2.2))
    s.append(t(852, 306, "outputs → ro task complete validates", 12, "#7dd3fc", "600"))
    # bottom band
    by = cy + ch + 40
    s.append(panel(48, by, 1484, 150, "#334155", "#0b1220", dash="6 5"))
    s.append(t(72, by + 32, "Study workspace on disk (one study per project; implementation lives elsewhere)", 15,
               "#cbd5e1", "700"))
    x, yy = 72, by + 50
    for name, col in [("research/", "#8b5cf6"), ("src/ configs/", "#8b5cf6"), ("data/manifests/", "#0ea5e9"),
                      ("experiments/<exp>/attempts/", "#0ea5e9"), ("results/<exp>/<run>/<attempt>/", "#0ea5e9"),
                      ("evidence/ev-NNNN/ (read-only)", "#0ea5e9"), ("manuscript/ms-NNNN/workspace/", "#f472b6"),
                      ("manuscript/ms-NNNN/ro/", "#0ea5e9"), ("reviews/", "#f59e0b"),
                      (".researchorchestra/", "#0ea5e9"), (".claude/skills/ + agents/", "#8b5cf6")]:
        c, w = chip(x, yy, name, col, 12)
        if x + w > 1510:
            x, yy = 72, yy + 34
            c, w = chip(x, yy, name, col, 12)
        s.append(c)
        x += w + 10
    s.append(t(72, by + 136, "colors show the owner: Claude-authored · ro-recorded · PaperOrchestra-native · "
                             "researcher decisions", 12, MUTED))
    s.append("</svg>")
    return "\n".join(s)


def evidence_trace() -> str:
    W, H = 1580, 468
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', defs(),
         f'<rect width="{W}" height="{H}" rx="22" fill="url(#bg)"/>',
         t(48, 62, "Every number is traceable", 28, "#f8fafc", "800"),
         t(48, 92, "One real value from the CPU demo, followed from the raw run output to the audited sentence "
                   "in the live-written draft.", 15.5, MUTED)]
    cards = [
        ("Run output", "#0ea5e9", ["results/exp-001/ridge-s0/…", "outputs/metrics.json", "sha256 8af4950e…",
                                   "/metrics/0/value", "= 1.7106098958764724"]),
        ("MetricRecord", "#0ea5e9", ["m:exp-001.ridge.s0.a1:test_mse", "units: squared target units",
                                     "split: test · n = 500", "CI: percentile bootstrap", "source: path+sha256+pointer"]),
        ("Snapshot ev-0001", "#0ea5e9", ["agg:…:ridge:test_mse:mean", "raw 1.7292793521374394",
                                         "SD 0.0177 (across seeds)", "tables/exp-001_main.csv", "MANIFEST.json hashed"]),
        ("Experimental log", "#f472b6", ["inputs/experimental_log.md", "line 21 shows 1.729", "<!-- src: tables/… -->",
                                         "cell_map.json → record,", "pointer, raw artifact"]),
        ("Manuscript claim", "#8b5cf6", ["final/paper.tex", "“… was 1.729 with weight", "decay and 1.777 without it.”",
                                         "% ro-claim: C001", "claims.yaml → evidence cells"]),
        ("ro audit claims", "#4ade80", ["C001 [headline]", "deterministic: consistent", "semantic: needs your",
                                        "recorded review (R8)", "release gate: per condition"]),
    ]
    cw, gap, x0, y0, chh = 230, 23, 48, 132, 236
    for k, (title, col, lines) in enumerate(cards):
        x = x0 + k * (cw + gap)
        s.append(f'<g filter="url(#sh)">{panel(x, y0, cw, chh, col, "#0f172a", 16)}</g>')
        s.append(f'<rect x="{x}" y="{y0}" width="{cw}" height="44" rx="16" fill="{col}" fill-opacity="0.18"/>')
        s.append(t(x + 16, y0 + 28, f"{k + 1}. {title}", 15, "#f8fafc", "700"))
        for j, line in enumerate(lines):
            mono = j in (0, 3) or line.startswith(("results", "outputs", "sha", "/", "agg", "tables", "inputs",
                                                   "<!--", "final", "%", "m:"))
            s.append(t(x + 16, y0 + 76 + j * 34, line, 12 if mono else 13, TEXT if j != 4 else "#fcd34d",
                       "500", MONO if mono else SANS))
        if k < len(cards) - 1:
            s.append(arrow(x + cw + 2, y0 + chh / 2, x + cw + gap - 3, y0 + chh / 2, "#94a3b8", "arr", 2.2))
    s.append(t(48, y0 + chh + 44, "Rounding happens only in rendered views (round-half-up of the shortest repr, "
                                  "declared decimals per metric). Raw values are never overwritten.", 13.5, MUTED))
    s.append(t(48, y0 + chh + 68, "Change the code, config, data split or protocol and the run, the snapshot and "
                                  "the manuscript built on it are flagged stale — history stays inspectable.",
               13.5, MUTED))
    s.append("</svg>")
    return "\n".join(s)


def logo() -> str:
    W, H = 1010, 230
    cx, cy, r = 115, 115, 70
    import math

    def pt(a, rr=r):
        return cx + rr * math.cos(math.radians(a)), cy + rr * math.sin(math.radians(a))

    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">', defs(),
         f'<rect width="{W}" height="{H}" rx="28" fill="url(#bg)"/>']
    arcs = [(-80, 30, "#8b5cf6"), (40, 150, "#0ea5e9"), (160, 270, "#f59e0b")]
    for a0, a1, col in arcs:
        (x0, y0), (x1, y1) = pt(a0), pt(a1)
        s.append(f'<path d="M{x0:.1f} {y0:.1f} A {r} {r} 0 0 1 {x1:.1f} {y1:.1f}" fill="none" stroke="{col}" '
                 f'stroke-width="12" stroke-linecap="round"/>')
        ax, ay = pt(a1 + 4)
        bx, by = pt(a1 - 9, r + 13)
        ccx, ccy = pt(a1 - 9, r - 13)
        s.append(f'<path d="M{ax:.1f} {ay:.1f} L{bx:.1f} {by:.1f} L{ccx:.1f} {ccy:.1f} z" fill="{col}"/>')
    for a, col in ((-25, "#c4b5fd"), (95, "#7dd3fc"), (215, "#fcd34d")):
        x, y = pt(a)
        s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="#0d1324" stroke="{col}" stroke-width="4"/>')
    s.append(f'<circle cx="{cx}" cy="{cy}" r="22" fill="#111a30" stroke="#334155" stroke-width="2"/>')
    s.append(t(cx, cy + 7, "ro", 20, "#e2e8f0", "800", MONO, anchor="middle"))
    s.append(f'<text x="228" y="112" font-family="{SANS}" font-size="64" font-weight="800" fill="#f8fafc">'
             f'Research<tspan fill="#38bdf8">Orchestra</tspan></text>')
    s.append(t(232, 156, "Iterative, provenance-tracked research with Claude Code", 22, "#cbd5e1", "500"))
    s.append(t(232, 188, "NanoResearch for experiments · PaperOrchestra for manuscripts · evidence in between",
               17, MUTED))
    s.append("</svg>")
    return "\n".join(s)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in [("research-loop.svg", research_loop), ("architecture.svg", architecture),
                     ("evidence-trace.svg", evidence_trace), ("logo.svg", logo)]:
        (OUT / name).write_text(fn())
        print("wrote", OUT / name)
