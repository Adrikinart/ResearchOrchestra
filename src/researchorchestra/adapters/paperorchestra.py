"""PaperOrchestra adapter (Ar9av/PaperOrchestra, skill-based Claude integration).

Verified interface at the pinned revision (see docs/upstream-compatibility.md):

* ``skills/paper-orchestra/scripts/init_workspace.py --out DIR [--force]`` creates the
  directory tree, ``inputs/README.md`` and a fallback ``inputs/template.tex``; it refuses a
  non-empty directory without ``--force`` (exit 1). It does not create research inputs.
* ``skills/paper-orchestra/scripts/validate_inputs.py --workspace DIR`` exits 1 only for
  ERROR/MISSING/EMPTY problems; missing log headings are WARN (exit 0) and section 3 is not
  checked. ResearchOrchestra therefore adds its own strict log checks.
* Required inputs: inputs/idea.md, inputs/experimental_log.md, inputs/template.tex,
  inputs/conference_guidelines.md; optional inputs/figures/.
* The experimental log must contain ``## 1. Experimental Setup``, ``## 2. Raw Numeric Data``,
  ``## 3. Qualitative Observations`` and no citations, URLs, author names or numbered
  table/figure references.
* ``skills/claim-evidence-audit/scripts/log_provenance.py`` understands
  ``<!-- src: PATH sha256:HEX -->`` tags; ResearchOrchestra tags each log section with
  files inside the frozen snapshot and runs it with ``--root <snapshot dir> --strict``.

The export never force-overlays: it builds in a staging directory and publishes with an
atomic rename to a new manuscript id. Identical exports are idempotent.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from researchorchestra import __version__
from researchorchestra.errors import ROError, ValidationFailed
from researchorchestra.evidence import snapshot_freshness, verify_snapshot
from researchorchestra.project import Study
from researchorchestra.schemas.records import EvidenceSnapshot, TaskInstruction, TaskOutput
from researchorchestra.state import StageItem
from researchorchestra.tasks import create_task, ref, register_validator
from researchorchestra.util import (
    atomic_write_json,
    atomic_write_text,
    digest_obj,
    iter_files,
    make_writable,
    read_json,
    sha256_file,
    utcnow,
)

LOG_HEADINGS = ["## 1. Experimental Setup", "## 2. Raw Numeric Data", "## 3. Qualitative Observations"]
IDEA_HEADINGS = ["## Problem Statement", "## Core Hypothesis", "## Proposed Methodology (High-Level Technical Approach)",
                 "## Expected Contribution"]
FORBIDDEN_LOG_PATTERNS = {
    "url": re.compile(r"https?://|www\.", re.I),
    "citation_command": re.compile(r"\\cite[a-z]*\{|\[@[\w-]+"),
    "author_citation": re.compile(r"\bet al\.", re.I),
    "numbered_table_or_figure_reference": re.compile(r"\b(?:Table|Tab\.|Figure|Fig\.)\s*~?\d+", re.I),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
}
SKILLS_ROOT_NOTE = ("PaperOrchestra paths written as `skills/<name>/...` resolve against `<study>/.claude/` "
                    "(pinned project-local copy).")


def po_paths(study: Study) -> dict[str, Path]:
    base = study.root / ".claude" / "skills"
    return {
        "skills": base,
        "init": base / "paper-orchestra" / "scripts" / "init_workspace.py",
        "validate": base / "paper-orchestra" / "scripts" / "validate_inputs.py",
        "density": base / "paper-orchestra" / "scripts" / "check_idea_density.py",
        "consistency": base / "paper-orchestra" / "scripts" / "validate_consistency.py",
        "gate": base / "paper-orchestra" / "scripts" / "claim_evidence_gate.py",
        "leak": base / "paper-orchestra" / "scripts" / "anti_leakage_check.py",
        "provenance": base / "claim-evidence-audit" / "scripts" / "log_provenance.py",
        "numeric": base / "claim-evidence-audit" / "scripts" / "numeric_consistency.py",
        "sanity": base / "claim-evidence-audit" / "scripts" / "metric_sanity.py",
        "redaction": base / "claim-evidence-audit" / "scripts" / "redaction_scan.py",
        "extract": base / "claim-evidence-audit" / "scripts" / "extract_claims.py",
        "skill_md": base / "paper-orchestra" / "SKILL.md",
        "vendor": study.ro_dir / "vendor" / "paperorchestra" / "VENDOR.json",
    }


def installed_revision(study: Study) -> str:
    vj = po_paths(study)["vendor"]
    if not vj.exists():
        raise ROError("PaperOrchestra skills are not installed in this study",
                      hint="run `ro integrations install` (requires `ro upstream sync paperorchestra`)")
    return json.loads(vj.read_text())["commit"]


def _text(out: str | bytes | None) -> str:
    if out is None:
        return ""
    return out.decode(errors="replace") if isinstance(out, bytes) else out


def run_script(argv: list[str], cwd: Path | None = None, timeout: int = 300) -> dict[str, Any]:
    """Run a pinned upstream script. A script that exceeds `timeout` is killed and reported with
    exit_code None and timed_out True instead of raising, so one slow heuristic check cannot abort
    the command that called it (callers decide what a timed-out check means)."""
    shown = ["python", "-I", *[str(a) for a in argv]]
    try:
        res = subprocess.run([sys.executable, "-I", *argv], capture_output=True, text=True, timeout=timeout,
                             cwd=str(cwd) if cwd else None)
    except subprocess.TimeoutExpired as e:
        return {"argv": shown, "exit_code": None, "timed_out": True, "timeout_seconds": timeout,
                "stdout": _text(e.stdout)[-20000:],
                "stderr": (_text(e.stderr) + f"\n[ro] killed after {timeout} s (timeout)")[-20000:]}
    return {"argv": shown, "exit_code": res.returncode, "timed_out": False, "timeout_seconds": timeout,
            "stdout": res.stdout[-20000:], "stderr": res.stderr[-20000:]}


# ======================================================================= input generation


def _snapshot_tables(study: Study, snap: EvidenceSnapshot) -> dict[str, dict]:
    d = study.snapshot_dir(snap.id)
    out = {}
    for t in snap.tables:
        cells = read_json(d / "tables" / f"{t.id}.cells.json")
        md = (d / t.markdown).read_text()
        out[t.id] = {"ref": t, "cells": {c["cell"]: c for c in cells}, "md": md}
    return out


def build_idea(study: Study, snap: EvidenceSnapshot) -> tuple[str, list[str]]:
    sources = []
    defs = [study.definition(e.id) for e in snap.experiments]
    hyps = []
    for d in defs:
        if d.hypothesis_id not in [h.id for h in hyps]:
            hyps.append(study.hypothesis(d.hypothesis_id))
            sources.append(f"{study.config.paths.research}/hypotheses/{d.hypothesis_id}.yaml")
    qids = [h.question_id for h in hyps if h.question_id]
    qs = []
    for q in dict.fromkeys(qids):
        qs.append(study.question(q))
        sources.append(f"{study.config.paths.research}/questions/{q}.yaml")
    lines = ["# Idea Summary", "", "## Problem Statement", ""]
    if qs:
        for q in qs:
            lines.append(q.text.strip())
            if q.motivation:
                lines += ["", q.motivation.strip()]
            if q.scope:
                lines += ["", f"Scope: {q.scope.strip()}"]
    else:
        lines.append("Research question not recorded in ResearchOrchestra.")
    lines += ["", "## Core Hypothesis", ""]
    for h in hyps:
        lines.append(f"{h.statement.strip()} (This is the hypothesis under test, not a reported finding; "
                     f"analysis type: {h.analysis_kind}.)")
        if h.rationale:
            lines += ["", f"Rationale: {h.rationale.strip()}"]
        if h.predictions:
            starts = [a.started_at for d in defs if d.hypothesis_id == h.id
                      for a in study.attempts(d.id) if a.started_at]
            if starts and h.created_at < min(starts):
                lines += ["", "Predictions recorded before the first experiment run started:"]
            else:
                lines += ["", "Predictions recorded in the hypothesis record (timing relative to runs not established):"]
            lines += [f"- {p}" for p in h.predictions]
    lines += ["", "## Proposed Methodology (High-Level Technical Approach)", ""]
    method = study.p("research") / "method.md"
    if method.exists():
        lines.append(method.read_text().strip())
        sources.append(study.rel(method))
    for d in defs:
        lines += ["", f"Comparison ({d.comparison.kind}): {d.comparison.description}"]
        for c in d.conditions:
            lines.append(f"- {c.label} ({c.role}): {c.description}")
    lines += ["", "## Expected Contribution", ""]
    contrib = [q.expected_contribution.strip() for q in qs if q.expected_contribution]
    lines.append("\n\n".join(contrib) if contrib else "Not specified by the researcher.")
    return "\n".join(lines) + "\n", sources


_BETTER = {
    "minimize": lambda a, b: a < b,
    "maximize": lambda a, b: a > b,
    "none": lambda a, b: a != b,
}


def _paired_count(per_run_cells: dict, defn, metric, base: str, treat: str, better) -> tuple[int, int]:
    wins = total = 0
    from researchorchestra.runs import run_key

    for s in defn.seeds:
        b = per_run_cells.get(f"{defn.id}_per_run/{run_key(base, s)}/{metric}")
        t = per_run_cells.get(f"{defn.id}_per_run/{run_key(treat, s)}/{metric}")
        if b and t and b["raw"] is not None and t["raw"] is not None:
            total += 1
            if better(t["raw"], b["raw"]):
                wins += 1
    return wins, total


def build_experimental_log(study: Study, snap: EvidenceSnapshot) -> tuple[str, list[dict], list[dict]]:
    """Return (markdown, cell_map, observation_map)."""
    sdir = study.snapshot_dir(snap.id)
    tables = _snapshot_tables(study, snap)
    man = read_json(sdir / "MANIFEST.json")["files"]
    per_run_records = {r["id"]: r for r in read_json(sdir / "records" / "metric_records.json")}

    def original_sources(cell: dict) -> list[dict]:
        """Original raw artifacts (results/...) behind a cell, with hash and JSON pointer."""
        ids = [cell["record"]] if cell.get("record") in per_run_records else list(cell.get("derived_from") or [])
        out = []
        for rid in ids:
            r = per_run_records.get(rid)
            if r:
                out.append({"record": rid, **r["source"]})
        return out

    def tag(rel: str) -> str:
        return f"<!-- src: {rel} sha256:{man[rel]} -->"

    lines: list[str] = ["# Experimental Log", "", LOG_HEADINGS[0], ""]
    defs = [study.definition(e.id) for e in snap.experiments]
    for d in defs:
        dman = study.dataset_manifest(d.dataset.manifest)
        sp = d.dataset.split_policy
        sizes = ", ".join(f"{k}: {v}" for k, v in dman.split_sizes.items()) or "split sizes not recorded"
        lines.append(f"* **Experiment {d.id} ({d.analysis_kind}):** {d.title}.")
        desc = dman.description.strip().rstrip(".") + "." if dman.description.strip() else ""
        lines.append(f"* **Datasets:** {dman.id} ({dman.nature} data). {desc} Split sizes ({sizes}). "
                     f"Split method: {sp.method}; protected evaluation split(s): {', '.join(sp.protected_splits) or 'none declared'}; "
                     f"model-selection split: {sp.selection_split or 'none'}; splits frozen: {'yes' if sp.frozen else 'no'}."
                     + (f" Grouping constraints: {', '.join(sp.grouping_keys)}." if sp.grouping_keys else ""))
        ms = []
        for m in d.metrics:
            dirn = {"minimize": "lower is better", "maximize": "higher is better"}.get(m.direction, "no direction")
            unc = next((r["uncertainty"] for r in per_run_records.values() if r["experiment_id"] == d.id
                        and r["metric"] == m.name and r.get("uncertainty")), None)
            unc_txt = ""
            if unc and unc.get("kind") == "ci":
                lvl = f"{unc['level'] * 100:g}% " if unc.get("level") is not None else ""
                res = f", {unc['n_resamples']} resamples" if unc.get("n_resamples") else ""
                unc_txt = f"; per-run uncertainty: {lvl}interval by {unc['method']}{res}"
            elif unc:
                unc_txt = f"; per-run uncertainty ({unc['kind']}): {unc['method']}"
            ms.append(f"{m.label or m.name} = {m.definition} (units: {m.units}; {dirn}; split: {m.split}; "
                      f"per-run aggregation: {m.aggregation}; unit of analysis: {m.unit_of_analysis}{unc_txt})")
        lines.append("* **Evaluation Metrics:** " + "; ".join(ms) + ".")
        base = d.condition(d.comparison.baseline)
        treats = [d.condition(t) for t in d.comparison.treatments]
        lines.append(f"* **Baselines Compared:** {base.label} ({base.description}) versus "
                     + "; ".join(f"{t.label} ({t.description})" for t in treats) + ".")
        inc = [study.attempt(d.id, a) for a in snap.included_attempts if a.startswith(d.id + ".")]
        fresh = [a for a in inc if a.provenance.category == "fresh_execution"]
        imported = [a for a in inc if a.provenance.category == "imported_historical"]
        details = []
        if fresh:
            seeds_txt = ", ".join(str(x) for x in d.seeds if x is not None)
            details.append(
                f"We ran each condition with seeds {seeds_txt} ({len([x for x in d.seeds if x is not None])} "
                f"independent training runs per condition) on {d.resources.device.upper()} with a per-run timeout "
                f"of {d.resources.timeout_seconds} s. Seeds are the unit for the reported means and standard "
                "deviations; examples within a run are not treated as independent replicates of the comparison.")
        if imported:
            tools = [str(d.upstream_link.get("tool"))] if d.upstream_link and d.upstream_link.get("tool") \
                else ["an upstream tool"]
            gaps = sorted({g for a in imported for g in a.provenance.gaps})
            details.append(
                f"{len(imported)} included run(s) were executed outside ResearchOrchestra ({', '.join(tools)}) "
                "and imported as historical records; their values are reported as recorded by the source. "
                f"Not recorded for these runs: {', '.join(gaps) or 'unspecified'}.")
        if d.config and (sdir / "records" / "configs" / f"{d.id}--{Path(d.config).name}").exists():
            from researchorchestra.util import read_structured

            base_cfg = read_structured(sdir / "records" / "configs" / f"{d.id}--{Path(d.config).name}") or {}
            scal = [f"{k} = {v}" for k, v in base_cfg.items()
                    if isinstance(v, int | float | bool) or (isinstance(v, str) and "/" not in v and len(v) < 40)]
            over = [f"{c.label}: " + ", ".join(f"{k} = {v}" for k, v in c.config_overrides.items()
                                               if not isinstance(v, dict | list))
                    for c in d.conditions if c.config_overrides]
            if scal:
                details.append("Base configuration values: " + "; ".join(scal) + ".")
            if over:
                details.append("Condition overrides: " + "; ".join(over) + ".")
        lines.append("* **Implementation Details:** " + " ".join(details or ["No included runs."]))
        defn_rel = f"records/definitions/{d.id}.yaml"
        ds_rel = f"records/datasets/{Path(d.dataset.manifest).name}"
        lines += [tag(defn_rel), tag(ds_rel)]
        if d.config and f"records/configs/{d.id}--{Path(d.config).name}" in man:
            lines.append(tag(f"records/configs/{d.id}--{Path(d.config).name}"))
    lines += ["", LOG_HEADINGS[1], ""]
    cell_map: list[dict] = []
    for d in defs:
        for suffix in ("main", "per_run", "runs"):
            tid = f"{d.id}_{suffix}"
            t = tables[tid]
            csv_rel = t["ref"].csv
            lines.append(tag(csv_rel))
            md_lines = t["md"].rstrip("\n").split("\n")
            title = md_lines[0]
            lines.append(title)
            lines.append("")
            header_cells = [h.strip() for h in md_lines[2].strip("|").split("|")]
            lines.append(md_lines[2])
            lines.append(md_lines[3])
            keys = t["ref"].columns
            csv_rows = (sdir / csv_rel).read_text().strip().split("\n")[1:]
            for ri, row_line in enumerate(md_lines[4:]):
                lines.append(row_line)
                log_line = len(lines)  # 1-based line number of this row in the log
                disp = [c.strip() for c in row_line.strip().strip("|").split("|")]
                row_key = _row_key(d, suffix, csv_rows[ri], keys)
                for ci, key in enumerate(keys):
                    cid = f"{tid}/{row_key}/{key}"
                    cell = t["cells"].get(cid)
                    if cell is None:
                        continue
                    if cell["display"] != disp[ci]:
                        raise ValidationFailed(f"display mismatch for {cid}: table shows {disp[ci]!r}, "
                                               f"cell map has {cell['display']!r}")
                    cell_map.append({
                        "cell": cid, "log_line": log_line, "column_header": header_cells[ci],
                        "display": cell["display"], "raw": cell["raw"], "units": cell["units"],
                        "split": cell["split"], "aggregation": cell["aggregation"], "n_units": cell["n_units"],
                        "record": cell["record"], "record_pointer": cell["pointer"],
                        "derived_from": cell["derived_from"],
                        "snapshot_sources": {"table_csv": {"path": csv_rel, "sha256": man[csv_rel]},
                                             "records": "records/metric_records.json, records/aggregates.json"},
                        "original_sources": original_sources(cell),
                    })
            lines.append("")
    lines += [LOG_HEADINGS[2], ""]
    obs_map: list[dict] = []
    agg_rel = "records/aggregates.json"
    for d in defs:
        t_main = tables[f"{d.id}_main"]["cells"]
        t_run = tables[f"{d.id}_per_run"]["cells"]
        prim = next((m for m in d.metrics if m.primary), d.metrics[0])
        lab = prim.label or prim.name
        base = d.condition(d.comparison.baseline)
        for tid in d.comparison.treatments:
            tr = d.condition(tid)
            cb = t_main[f"{d.id}_main/{base.id}/{prim.name}_mean"]
            ct = t_main[f"{d.id}_main/{tr.id}/{prim.name}_mean"]
            if cb["raw"] is None or ct["raw"] is None:
                text = (f"The mean {lab} could not be compared between {tr.label} and {base.label} because a "
                        "value was missing.")
            else:
                rel_word = ("lower" if ct["raw"] < cb["raw"] else "higher" if ct["raw"] > cb["raw"] else "equal")
                better = _BETTER.get(prim.direction, _BETTER["none"])
                wins, total = _paired_count(t_run, d, prim.name, base.id, tr.id, better)
                pref = {"minimize": "lower", "maximize": "higher"}.get(prim.direction, "different")
                text = (f"The {tr.label} condition had a {rel_word} mean {lab} than the {base.label} condition on the "
                        f"{prim.split} split ({ct['display']} versus {cb['display']}); its per-seed value was {pref} "
                        f"than the {base.label} value for the same seed in {wins} of {total} seeds.")
            lines.append(f"* {text}")
            obs_map.append({"log_line": len(lines), "text": text, "kind": "deterministic_comparison",
                            "cells": [f"{d.id}_main/{base.id}/{prim.name}_mean",
                                      f"{d.id}_main/{tr.id}/{prim.name}_mean"],
                            "per_seed_cells": [k for k in t_run if k.endswith(f"/{prim.name}")]})
        atts = [a for a in snap.included_attempts if a.startswith(d.id + ".")]
        n_unsucc = len([u for u in snap.unsuccessful_attempts if u["attempt"].startswith(d.id + ".")])
        n_excl = len([u for u in snap.excluded_attempts if u["attempt"].startswith(d.id + ".")])
        text = (f"For {d.id}, {len(atts)} runs were included; {n_unsucc} unsuccessful attempts and {n_excl} excluded "
                "attempts are preserved in the run accounting with their reasons.")
        lines.append(f"* {text}")
        obs_map.append({"log_line": len(lines), "text": text, "kind": "run_accounting",
                        "records": ["records/attempts.json"]})
    for lim in snap.limitations:
        if lim.startswith("Researcher-provided:"):
            continue
        lines.append(f"* {lim}")
        obs_map.append({"log_line": len(lines), "text": lim, "kind": "limitation", "records": ["LIMITATIONS.md"]})
    lines.append(tag(agg_rel))
    lines.append(tag("LIMITATIONS.md"))
    return "\n".join(lines) + "\n", cell_map, obs_map


def _row_key(defn, suffix: str, csv_row: str, keys: list[str]) -> str:
    import csv as _csv

    vals = next(_csv.reader([csv_row]))
    row = dict(zip(keys, vals, strict=False))
    if suffix == "main":
        label = row["condition"]
        return next(c.id for c in defn.conditions if c.label == label)
    from researchorchestra.runs import run_key

    label = row["condition"]
    cid = next(c.id for c in defn.conditions if c.label == label)
    seed = None if row["seed"] in ("", "not recorded") else int(row["seed"])
    return run_key(cid, seed)


def build_guidelines(study: Study, snap: EvidenceSnapshot) -> str:
    cfg = study.config.manuscript
    cutoff = cfg.literature_cutoff_date
    synthetic = any("synthetic dataset" in lim for lim in snap.limitations)
    lines = [
        "# Conference Guidelines: Internal Article Draft (no venue configured)",
        "",
        "This workspace targets an internal article draft, not a conference submission. No venue, author identity,",
        "institution, acceptance requirement or deadline has been configured, and none may be invented.",
        "",
        "## Profile",
        "",
        "short-report (see skills/paper-orchestra/references/profiles.md). Recorded choice made by ResearchOrchestra",
        "because no venue is configured; the floor of that profile still applies.",
        "",
        "## Page limit",
        "",
        f"No venue page limit applies. ResearchOrchestra default target for internal drafts: at most "
        f"{cfg.target_pages_internal} pages excluding references.",
        "",
        "## Mandatory sections",
        "",
        "Abstract, Introduction, Related Work, Method, Experiments, Limitations, Conclusion.",
        "",
        "## Formatting",
        "",
        "Single-column `article` class from inputs/template.tex. Keep the internal-draft notice in the template.",
        "",
        "## Submission deadline and literature cutoff",
        "",
        "There is no submission deadline (internal draft).",
        (f"Literature cutoff date: {cutoff}." if cutoff else
         "Literature cutoff date: not configured. If a pipeline step requires a cutoff, use the date on which the "
         "literature search is actually performed and record it as such; do not invent a venue deadline."),
        "",
        "## Authors and anonymity",
        "",
        "Author names and affiliations are not configured. Keep the template placeholder; do not invent names,",
        "institutions, emails, funding statements or acknowledgements.",
        "",
        "## Evidence rules",
        "",
        f"- inputs/experimental_log.md was generated from frozen evidence snapshot {snap.id} and is the only source",
        "  of numbers. Never invent, reconstruct or extrapolate a missing value; say that it was not measured.",
        "- Report unfavorable, null and failed results as recorded.",
        "- No statistical significance test was computed; do not claim statistical significance.",
    ]
    if synthetic:
        lines.append("- Results come from a synthetic dataset; say so wherever results are reported, and do not "
                     "present them as evidence about real-world data or human behaviour.")
    return "\n".join(lines) + "\n"


INTERNAL_TEMPLATE = r"""\documentclass[11pt]{article}

% ResearchOrchestra internal-draft template. Section structure follows the PaperOrchestra
% fallback template (skills/paper-orchestra/scripts/init_workspace.py) plus a Limitations
% section. Evidence snapshot: @SNAP@. This is not a venue submission.

\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{amsmath}
\usepackage{amssymb}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{hyperref}
\usepackage{geometry}
\geometry{margin=1in}

\title{TODO: Title}
\author{Author information not configured}
\date{Internal draft generated from evidence snapshot @SNAP@}

\begin{document}
\maketitle

\noindent\fbox{\parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\centering
\textbf{Internal draft --- not a submission.} All numbers must come from evidence snapshot @SNAP@.}}

\begin{abstract}
TODO: Abstract.
\end{abstract}

\section{Introduction}
TODO: Introduction. (To be filled by literature-review-agent.)

\section{Related Work}
TODO: Related Work. (To be filled by literature-review-agent.)

\section{Method}
TODO: Method. (To be filled by section-writing-agent.)

\section{Experiments}
TODO: Experiments. (To be filled by section-writing-agent.)

\section{Limitations}
TODO: Limitations. (To be filled by section-writing-agent from the experimental log.)

\section{Conclusion}
TODO: Conclusion. (To be filled by section-writing-agent.)

\bibliographystyle{plain}
\bibliography{refs}

\end{document}
"""


def result_macros(cell_map: list[dict]) -> str:
    lines = ["% Result macros generated by ResearchOrchestra from the export cell map.",
             "% Each macro expands to the rounded display value of one recorded cell."]
    for c in cell_map:
        if c["raw"] is None:
            continue
        name = "ro" + "".join(p.capitalize() for p in re.split(r"[^A-Za-z]+", c["cell"]) if p)
        name += "".join(chr(ord("A") + int(ch)) for ch in re.findall(r"\d", c["cell"]))
        c["macro"] = "\\" + name
        lines.append(f"\\newcommand{{\\{name}}}{{{c['display']}}} % {c['cell']}")
    return "\n".join(lines) + "\n"


# ======================================================================= strict checks


_PAREN_CITATION = re.compile(r"\s*\([^()\n]*\bet al\.[^()\n]*\)", re.I)
_BARE_CITATION = re.compile(r"\b[A-Z][\w'\-]+(?:\s+(?:and|&)\s+[A-Z][\w'\-]+)?\s+et al\."
                            r"(?:\s*\(\d{4}[a-z]?\)|,?\s+\d{4}[a-z]?)?")
_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_NUMBERED_REF = re.compile(r"\b(?:Table|Tab\.|Figure|Fig\.)\s*~?\d+", re.I)
_ET_AL = re.compile(r"\s+et al\.", re.I)
CITATION_NOTE = " (literature reference omitted in this log; see the protocol)"


def _scrub_table_row(line: str) -> tuple[str, int]:
    """In a table row, drop 'et al.' from label cells ('Wang et al. 2018 (16 objects)' -> 'Wang 2018 (16 objects)'):
    a dataset or condition named after its authors keeps its name, without the citation form. Only the text inside
    label cells changes, so the cell map (log line and column) still holds."""
    if "et al." not in line.lower():
        return line, 0
    cells = line.split("|")
    n = 0
    for i, c in enumerate(cells):
        c2, k = _ET_AL.subn("", c)
        cells[i], n = c2, n + k
    return "|".join(cells), n


def scrub_log_text(md: str) -> tuple[str, int]:
    """Replace author citations, URLs and numbered references to a cited work's figures or tables (on a line where a
    citation was replaced) in study-authored prose (metric definitions, descriptions) rendered into the experimental
    log. The log must not carry citations: PaperOrchestra's literature step adds them after verification; and a
    "Fig. 15" in the log would read as the manuscript's own numbering. A numbered reference on a line without a
    citation is the log's own and still fails the strict checks. In table rows only label cells change ('X et al. 2018' -> 'X 2018'); provenance
    comments are left untouched (cell-map line numbers and columns hold)."""
    out, n = [], 0
    for line in md.split("\n"):
        if line.startswith("<!--"):
            out.append(line)
            continue
        if line.startswith("|"):
            line, a = _scrub_table_row(line)
            n += a
            out.append(line)
            continue
        line, a = _PAREN_CITATION.subn(CITATION_NOTE, line)
        line, b = _BARE_CITATION.subn("a cited work" + CITATION_NOTE, line)
        line, c = _URL.subn("[URL omitted in this log; see the dataset manifest or protocol]", line)
        d = 0
        if a + b:   # a figure or table number on a line that cites another work is that work's numbering
            line, d = _NUMBERED_REF.subn("[a cited work's figure or table; number omitted in this log]", line)
        n += a + b + c + d
        out.append(line)
    return "\n".join(out), n


def strict_log_checks(text: str, cell_map: list[dict]) -> list[str]:
    problems = []
    pos = []
    for h in LOG_HEADINGS:
        m = re.search(rf"^{re.escape(h)}\s*$", text, re.M)
        if not m:
            problems.append(f"missing exact heading '{h}'")
        else:
            pos.append(m.start())
    if len(pos) == 3 and pos != sorted(pos):
        problems.append("numbered sections are out of order")
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for name, pat in FORBIDDEN_LOG_PATTERNS.items():
        hits = pat.findall(body)
        if hits:
            problems.append(f"forbidden content ({name}): {hits[:3]}")
    if len(pos) == 3:
        mapped_lines = {c["log_line"] for c in cell_map}
        off = 0
        all_lines = text.split("\n")

        def is_separator(ln: str) -> bool:
            return ln.startswith("|") and set(ln.replace("|", "").strip()) <= {"-", " ", ":"}

        for i, line in enumerate(all_lines, start=1):
            in_sec2 = pos[1] <= off < pos[2]
            off += len(line) + 1
            if not in_sec2 or not line.startswith("|") or is_separator(line):
                continue
            if i < len(all_lines) and is_separator(all_lines[i]):
                continue  # header row: column names may contain digits (e.g. a metric named ECE-15)
            if re.search(r"\d", line) and i not in mapped_lines:
                problems.append(f"table row on log line {i} has numbers but no cell-map entry")
    return problems


def strict_idea_checks(text: str) -> list[str]:
    return [f"idea.md missing heading '{h}'" for h in IDEA_HEADINGS if h not in text]


# ======================================================================= export


def export(study: Study, snapshot_id: str, *, title: str | None = None) -> tuple[str, bool, dict[str, Any]]:
    """Export a frozen snapshot as a new PaperOrchestra workspace.

    Returns (manuscript_id, created, report). Identical content returns the existing id.
    """
    paths = po_paths(study)
    po_rev = installed_revision(study)
    ver = verify_snapshot(study, snapshot_id)
    if not ver["ok"]:
        raise ValidationFailed(f"snapshot {snapshot_id} failed verification: {ver['problems']}")
    snap = study.snapshot(snapshot_id)
    fresh = snapshot_freshness(study, snap)
    idea, idea_sources = build_idea(study, snap)
    log, cell_map, obs_map = build_experimental_log(study, snap)
    log, scrubbed = scrub_log_text(log)
    venue = study.config.manuscript.venue
    venue_files: list[tuple[str, Path]] = []
    if venue:
        missing = [p for p in (venue.template, venue.guidelines, *venue.files) if not study.abs(p).exists()]
        if missing:
            raise ROError(f"venue {venue.name}: missing {missing}",
                          hint="add the venue's template, guidelines and files, or set manuscript.venue to null "
                               "for an internal draft (researchorchestra.yaml)")
        venue_files = _venue_files(study, venue.files)
        guidelines = study.abs(venue.guidelines).read_text()
        template = study.abs(venue.template).read_text()
        template_source = f"venue template {venue.template} (copied verbatim)"
        guidelines_source = f"venue guidelines {venue.guidelines} (copied verbatim)"
    else:
        guidelines = build_guidelines(study, snap)
        template = INTERNAL_TEMPLATE.replace("@SNAP@", snapshot_id)
        template_source = "ResearchOrchestra internal-draft template"
        guidelines_source = "ResearchOrchestra internal-draft guidelines (no venue configured)"
    macros = result_macros(cell_map)
    figures = [f for f in snap.figures if f.status == "rendered" and f.image]
    inputs_digest = digest_obj({
        "idea": idea, "log": log, "guidelines": guidelines, "template": template,
        "figures": [(f.id, sha256_file(study.snapshot_dir(snapshot_id) / f.image)) for f in figures],
        **({"venue_files": [(rel, sha256_file(src)) for rel, src in venue_files]} if venue_files else {}),
    })
    export_digest = digest_obj({"snapshot": snapshot_id, "snapshot_digest": snap.content_digest,
                                "paperorchestra": po_rev, "inputs": inputs_digest})
    mroot = study.p("manuscript")
    mroot.mkdir(parents=True, exist_ok=True)
    for existing in sorted(mroot.glob("ms-*/ro/export_manifest.json")):
        em = read_json(existing)
        if em.get("export_digest") == export_digest:
            return em["manuscript_id"], False, {"note": "identical export already exists; nothing overwritten",
                                                "manuscript_id": em["manuscript_id"]}
    report: dict[str, Any] = {"snapshot": snapshot_id, "snapshot_current": fresh["current"],
                              "snapshot_stale_reasons": fresh["stale_reasons"], "upstream": {}, "strict": {}}
    with study.state.transaction("ro manuscript export", f"export {snapshot_id}") as st:
        ms_id = st.next_id("ms", 4)
        while (mroot / ms_id).exists():
            ms_id = st.next_id("ms", 4)
        staging = mroot / f".staging-{ms_id}"
        if staging.exists():
            make_writable(staging)
            shutil.rmtree(staging)
        staging.mkdir()
        try:
            ws = staging / "workspace"
            init = run_script([str(paths["init"]), "--out", str(ws)])
            report["upstream"]["init_workspace"] = init
            if init["exit_code"] != 0:
                raise ValidationFailed(f"upstream init_workspace.py failed: {init['stderr'] or init['stdout']}")
            inp = ws / "inputs"
            fallback = inp / "template.tex"
            report["upstream"]["init_created_fallback_template"] = fallback.exists()
            atomic_write_text(inp / "idea.md", idea)
            atomic_write_text(inp / "experimental_log.md", log)
            atomic_write_text(inp / "conference_guidelines.md", guidelines)
            atomic_write_text(inp / "template.tex", template)
            (inp / "figures").mkdir(exist_ok=True)
            for f in figures:
                shutil.copy2(study.snapshot_dir(snapshot_id) / f.image, inp / "figures" / Path(f.image).name)
            for rel, src in venue_files:
                (inp / "venue" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, inp / "venue" / rel)
            sdir = study.snapshot_dir(snapshot_id)
            v = run_script([str(paths["validate"]), "--workspace", str(ws)])
            d = run_script([str(paths["density"]), "--idea", str(inp / "idea.md"), "--log",
                            str(inp / "experimental_log.md")])
            c = run_script([str(paths["consistency"]), "--idea", str(inp / "idea.md"), "--log",
                            str(inp / "experimental_log.md")])
            pv = run_script([str(paths["provenance"]), "--log", str(inp / "experimental_log.md"), "--root",
                             str(sdir), "--strict"])
            ms_ = run_script([str(paths["sanity"]), "--log", str(inp / "experimental_log.md")])
            report["upstream"].update({
                "validate_inputs": {**v, "gate": "exit 0 required (warnings allowed)", "passed": v["exit_code"] == 0},
                "check_idea_density": {**d, "gate": "exit 0 required", "passed": d["exit_code"] == 0},
                "validate_consistency": {**c, "gate": "warning only (upstream: exit 1 = WARN)", "passed": True},
                "log_provenance_strict": {**pv, "gate": "exit 0 required", "passed": pv["exit_code"] == 0},
                "metric_sanity": {**ms_, "gate": "warning only", "passed": True},
            })
            strict_log = strict_log_checks(log, cell_map)
            strict_idea = strict_idea_checks(idea)
            report["strict"] = {"experimental_log": strict_log, "idea": strict_idea,
                                "log_citations_or_urls_replaced": scrubbed}
            failed = [k for k, r in report["upstream"].items() if isinstance(r, dict) and r.get("passed") is False]
            if failed or strict_log or strict_idea:
                raise ValidationFailed(
                    "PaperOrchestra export validation failed; nothing was published",
                    hint="inspect the report (validators' raw output is included)",
                    details={"failed_upstream_checks": failed, "strict_log": strict_log, "strict_idea": strict_idea,
                             "report": report})
            ro = staging / "ro"
            ro.mkdir()
            atomic_write_json(ro / "cell_map.json", cell_map)
            atomic_write_json(ro / "observation_map.json", obs_map)
            atomic_write_text(ro / "result_macros.tex", macros)
            atomic_write_json(ro / "validation_report.json", report)
            input_hashes = {f.relative_to(ws).as_posix(): sha256_file(f) for f in iter_files(inp)}
            ancestors, cur = {snapshot_id}, snap
            while cur.supersedes and cur.supersedes not in ancestors:
                ancestors.add(cur.supersedes)
                cur = study.snapshot(cur.supersedes)
            prior = sorted((read_json(m) for m in mroot.glob("ms-*/ro/export_manifest.json")),
                           key=lambda m: m["created_at"])
            prior = [m for m in prior if m["snapshot_id"] in ancestors]
            supersedes_ms = prior[-1]["manuscript_id"] if prior else None
            manifest = {
                "schema_version": "1.0", "manuscript_id": ms_id, "created_at": utcnow(),
                "title": title or f"Internal draft from {snapshot_id}",
                "snapshot_id": snapshot_id, "snapshot_content_digest": snap.content_digest,
                "supersedes_manuscript": supersedes_ms,
                "snapshot_path": study.rel(sdir), "snapshot_current_at_export": fresh["current"],
                "paperorchestra": {"commit": po_rev, "skills_root": ".claude/skills",
                                   "path_resolution": SKILLS_ROOT_NOTE},
                "researchorchestra_version": __version__,
                "workspace": f"{study.config.paths.manuscript}/{ms_id}/workspace",
                "inputs": input_hashes, "inputs_digest": inputs_digest, "export_digest": export_digest,
                "sources": {"idea": idea_sources, "template": template_source, "guidelines": guidelines_source,
                            "figures": [f.image for f in figures]},
                "profile": "venue" if venue else "internal-draft",
                "venue": venue.model_dump(mode="json") if venue else None,
                "provenance_files": {"cell_map": "ro/cell_map.json", "observation_map": "ro/observation_map.json",
                                     "result_macros": "ro/result_macros.tex",
                                     "validation_report": "ro/validation_report.json"},
                "note": ("Generated inputs are a compatible view of the canonical evidence. Rich provenance lives "
                         "in this sidecar; the log itself carries only snapshot-relative src tags."),
            }
            atomic_write_json(ro / "export_manifest.json", manifest)
            staging.rename(mroot / ms_id)
        except BaseException:
            if staging.exists():
                make_writable(staging)
                shutil.rmtree(staging, ignore_errors=True)
            raise
        st.upsert(StageItem(
            id=f"manuscript:{ms_id}:export", kind="paperorchestra_export", status="completed",
            depends_on=[f"snapshot:{snapshot_id}"], fingerprint=export_digest, completed_at=manifest["created_at"],
            inputs={"snapshot": snap.content_digest}, outputs=input_hashes,
            revision={"paperorchestra": po_rev, "researchorchestra": __version__},
            machine_validation={"status": "passed", "at": manifest["created_at"],
                                "scope": "PaperOrchestra input contract (upstream validators + strict log checks)"},
            detail={"snapshot": snapshot_id}))
    task = prepare_write_task(study, ms_id)
    report["task"] = task.id
    return ms_id, True, report


# ======================================================================= handoff


SERVICE_ENV = {
    "SEMANTIC_SCHOLAR_API_KEY": "Semantic Scholar key (raises the rate limit; sent as x-api-key by s2_search.py)",
    "PAPER_ORCHESTRA_MAILTO": "contact e-mail for Crossref/OpenAlex polite pools (or CROSSREF_MAILTO / OPENALEX_MAILTO)",
    "EXA_API_KEY": "optional Exa search backend (paid)",
    "TAVILY_API_KEY": "optional Tavily search backend (paid)",
    "SERPLY_API_KEY": "optional Serply search backend (paid)",
    "KEENABLE_API_KEY": "optional keyed Keenable backend (keyless mode needs no key)",
    "PAPERBANANA_PATH": "PaperBanana checkout used by plotting-agent/scripts/paperbanana_render.py",
}
SEARCH_BACKENDS = {"exa": "exa_search.py", "tavily": "tavily_search.py", "serply": "serply_search.py",
                   "keenable": "keenable_search.py"}


def external_services_text(study: Study) -> str:
    """Packet section stating which external services the writer may use (decided by the study budget)."""
    b, m = study.config.budget, study.config.manuscript
    paid = [x.lower() for x in b.paid_services]
    search = [k for k in SEARCH_BACKENDS if k in paid]
    pb = m.figure_backend == "paperbanana" and "paperbanana" in paid
    py = m.paperbanana_python or "<python with PaperBanana requirements>"
    lines = [
        "## External services (decided by the study budget; see researchorchestra.yaml)",
        "",
        "- Citation verification uses Semantic Scholar, Crossref and OpenAlex as the literature-review skill "
        "describes. If `SEMANTIC_SCHOLAR_API_KEY` is set in this session's environment the scripts send it; "
        "otherwise keep to <= 1 request/s and back off on HTTP 429. Never cite a paper that failed verification.",
        "- Web search: the host WebSearch tool. Optional search backends allowed by the budget: "
        + (", ".join(f"{k} (`skills/literature-review-agent/scripts/{SEARCH_BACKENDS[k]}`)" for k in search)
           or "none (do not use Exa/Tavily/Serply/keyed Keenable)") + ".",
    ]
    if pb:
        lines.append(
            f"- Conceptual diagrams: PaperBanana is approved. Check it first with `{py} "
            ".claude/skills/plotting-agent/scripts/paperbanana_render.py --check-backend` (needs `PAPERBANANA_PATH`). "
            "Use it only with `--task diagram`; it sends idea/log text to the configured model provider. "
            "Keep its stderr: PaperBanana continues after a failed stage, so if any line says "
            "`All 5 attempts failed` (e.g. 429 quota, 404 unknown model, 503), discard the image, because later "
            "stages worked from an error placeholder. Then use the matplotlib/diagram fallback and say so in the "
            "final report.")
    else:
        lines.append("- Conceptual diagrams: PaperBanana is not approved for this study "
                     f"(figure_backend={m.figure_backend}, paid_services={paid or 'none'}); use the plotting "
                     "skill's matplotlib/diagram fallback.")
    lines.append("- Data figures (anything showing measured values) must reuse the snapshot figures in "
                 "`inputs/figures/` or be rendered from recorded values; never let an image model draw numbers.")
    return "\n".join(lines)


# PaperBanana routes a model name to a provider by prefix (utils/generation_utils.py). Each entry lists the
# (model_config.yaml api_keys field, environment variable) pairs that can serve that model.
_PB_PROVIDERS: list[tuple[tuple[str, ...], list[tuple[str, str]]]] = [
    (("openrouter/",), [("openrouter_api_key", "OPENROUTER_API_KEY")]),
    (("orcarouter/",), [("orcarouter_api_key", "ORCAROUTER_API_KEY")]),
    (("claude-",), [("anthropic_api_key", "ANTHROPIC_API_KEY")]),
    (("gpt-", "o1-", "o3-", "o4-", "dall-e"), [("openai_api_key", "OPENAI_API_KEY")]),
    (("gemini",), [("google_api_key", "GOOGLE_API_KEY"), ("openrouter_api_key", "OPENROUTER_API_KEY")]),
]


def _pb_key_sources(model: str) -> list[tuple[str, str]] | None:
    for prefixes, keys in _PB_PROVIDERS:
        if model.startswith(prefixes):
            return keys
    return None


def paperbanana_checks(study: Study) -> list[dict]:
    """Readiness checks for the PaperBanana diagram backend. Key values are never read into the report."""
    import os
    import subprocess

    import yaml

    checks: list[dict] = []
    paid = [x.lower() for x in study.config.budget.paid_services]
    checks.append({"check": "PaperBanana approved in budget.paid_services", "ok": "paperbanana" in paid,
                   "detail": None if "paperbanana" in paid else
                   "add paperbanana to budget.paid_services and record `ro decide budget ...`"})
    script = study.root / ".claude/skills/plotting-agent/scripts/paperbanana_render.py"
    py = study.config.manuscript.paperbanana_python or study.config.execution.python
    if not script.exists():
        checks.append({"check": "PaperBanana wrapper installed in study", "ok": False,
                       "detail": "run `ro integrations install`"})
        return checks
    r = subprocess.run([py, str(script), "--check-backend"], capture_output=True, text=True, timeout=120)
    checks.append({"check": f"PaperBanana backend (`{Path(py).name} paperbanana_render.py --check-backend`)",
                   "ok": r.returncode == 0, "detail": (r.stdout + r.stderr).strip()[-400:]})
    if r.returncode != 0:
        return checks
    pb = Path(os.environ["PAPERBANANA_PATH"].strip())
    probe = subprocess.run(
        [py, "-c", "import sys; sys.path.insert(0, sys.argv[1]); from utils import paperviz_processor; "
                   "from agents.visualizer_agent import VisualizerAgent", str(pb)],
        capture_output=True, text=True, timeout=180)
    checks.append({"check": "PaperBanana modules import with manuscript.paperbanana_python", "ok": probe.returncode == 0,
                   "detail": None if probe.returncode == 0 else
                   (probe.stderr.strip()[-300:] + "\ninstall its requirements into that Python: "
                    f"`uv pip install --python {py} -r {pb}/requirements.txt`")})
    cfg_path = pb / "configs" / "model_config.yaml"
    cfg: dict = {}
    try:
        if cfg_path.exists():
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8-sig")) or {}
    except yaml.YAMLError as exc:
        checks.append({"check": "PaperBanana configs/model_config.yaml parses", "ok": False, "detail": str(exc)})
        cfg = {}
    defaults, cfg_keys = cfg.get("defaults") or {}, cfg.get("api_keys") or {}
    models = {"main": os.environ.get("PAPERBANANA_MAIN_MODEL") or defaults.get("main_model_name")
              or "gemini-3.1-pro-preview",
              "image": os.environ.get("PAPERBANANA_IMAGE_MODEL") or defaults.get("image_gen_model_name")
              or "gemini-3.1-flash-image-preview"}
    for role, model in models.items():
        sources = _pb_key_sources(model)
        if sources is None:
            checks.append({"check": f"PaperBanana {role} model `{model}` has a provider key", "ok": True,
                           "warning": True, "detail": "provider not recognized by ResearchOrchestra; check "
                                                      "PaperBanana's configs/model_config.yaml yourself"})
            continue
        found = [f"{env} (environment)" for _, env in sources if os.environ.get(env)]
        found += [f"api_keys.{field} (model_config.yaml)" for field, _ in sources if str(cfg_keys.get(field) or "")]
        checks.append({"check": f"PaperBanana {role} model `{model}` has a provider key (names only)",
                       "ok": bool(found),
                       "detail": found or f"set one of {[e for _, e in sources]} in the shell that starts the "
                                          "agent, or the matching api_keys field in model_config.yaml"})
    bench = pb / "data" / "PaperBananaBench" / "diagram" / "ref.json"
    checks.append({"check": "PaperBananaBench diagram references present (retrieval)", "ok": True,
                   "warning": not bench.exists(),
                   "detail": None if bench.exists() else
                   f"without them retrieval silently falls back to none; run `{py} {pb}/scripts/prepare_bench.py "
                   "--tasks diagram` from the PaperBanana directory (about 240 MB)"})
    return checks


def _venue_files(study: Study, entries: list[str]) -> list[tuple[str, Path]]:
    """Expand the venue's files and folders into (path under inputs/venue/, source) pairs, sorted."""
    out: dict[str, Path] = {}
    for e in entries:
        src = study.abs(e)
        if src.is_dir():
            for f in iter_files(src):
                if not any(part.startswith(".") for part in f.relative_to(src).parts):
                    out[f"{src.name}/{f.relative_to(src).as_posix()}"] = f
        else:
            out[src.name] = src
    return sorted(out.items())


def prepare_write_task(study: Study, ms_id: str):
    mdir = study.manuscript_dir(ms_id)
    em = read_json(mdir / "ro" / "export_manifest.json")
    ws_rel = em["workspace"]
    snap_id = em["snapshot_id"]
    paths = po_paths(study)
    vendor = json.loads(paths["vendor"].read_text())
    skill_rel = ".claude/skills/paper-orchestra/SKILL.md"
    instr = [
        TaskInstruction(path=skill_rel, revision=vendor["commit"],
                        sha256=vendor["files"].get(skill_rel),
                        description="PaperOrchestra orchestrator skill (pinned project-local copy). Follow it."),
        TaskInstruction(path=".claude/skills/paper-orchestra/references/io-contract.md", revision=vendor["commit"],
                        sha256=vendor["files"].get(".claude/skills/paper-orchestra/references/io-contract.md"),
                        description="Workspace layout and input contract."),
        TaskInstruction(path=".claude/skills/paper-orchestra/references/profiles.md", revision=vendor["commit"],
                        sha256=vendor["files"].get(".claude/skills/paper-orchestra/references/profiles.md"),
                        description="Profiles; the internal draft uses short-report unless a venue is configured."),
        TaskInstruction(path=".researchorchestra/reference/handoff-protocol.md",
                        description="ResearchOrchestra claim registry and annotation rules."),
    ]
    inputs = [ref(study, f"{ws_rel}/{k}", "PaperOrchestra input (read-only)") for k in sorted(em["inputs"])]
    inputs.append(ref(study, f"{study.config.paths.evidence}/{snap_id}/MANIFEST.json",
                      "authoritative evidence snapshot manifest (read-only)"))
    mrel = f"{study.config.paths.manuscript}/{ms_id}"
    outputs = [
        TaskOutput(path=f"{ws_rel}/outline.json", description="Step 1 output"),
        TaskOutput(path=f"{ws_rel}/drafts/paper.tex", description="Step 4 output"),
        TaskOutput(path=f"{ws_rel}/final/paper.tex", description="accepted manuscript source"),
        TaskOutput(path=f"{ws_rel}/final/paper.pdf", required=False,
                   description="compiled PDF if LaTeX is available; otherwise record the blocker in the claims file notes"),
        TaskOutput(path=f"{ws_rel}/refs.bib", required=False, description="verified bibliography (Step 3)"),
        TaskOutput(path=f"{mrel}/ro/claims.yaml",
                   description="ResearchOrchestra claim registry (see handoff-protocol.md); headline claims flagged"),
    ]
    services = external_services_text(study)
    venue = em.get("venue")
    if venue:
        profile_text = (f"Profile: as stated in `inputs/conference_guidelines.md` (venue {venue['name']}); "
                        "follow its page limit and anonymity rules. Name skipped steps in your summary.")
    else:
        profile_text = "Profile: the internal draft uses `short-report` (see guidelines). Name skipped steps in your summary."
    has_venue_files = any(k.startswith("inputs/venue/") for k in em["inputs"])
    venue_compile = ("\n   The venue's style files are in `inputs/venue/` (read-only): copy them next to "
                     "`drafts/paper.tex` and `final/paper.tex` before compiling; never edit them."
                     if has_venue_files else "")
    body = f"""## How to run this stage

1. Load `{skill_rel}` and follow it with `workspace/` = `{ws_rel}`. {SKILLS_ROOT_NOTE}
   Do not use same-named skills from `~/.claude/skills`; they may be a different revision.
2. Inputs already exist and passed `validate_inputs.py`, `check_idea_density.py` and strict
   ResearchOrchestra checks (see `{mrel}/ro/validation_report.json`). Skip the `init_workspace.py`
   scaffold step and do **not** run `agent-research-aggregator`; never scan agent histories.
3. The authoritative evidence is snapshot `{snap_id}`; `inputs/experimental_log.md` is its only numeric
   source. Rounded values and their raw origins are mapped in `{mrel}/ro/cell_map.json`; optional
   LaTeX macros for every cell are in `{mrel}/ro/result_macros.tex`.
4. {profile_text}
5. Literature: only verified references (PaperOrchestra Step 3 verification). If web search is
   unavailable, use its degraded mode and leave explicit TODO markers instead of unverified citations.
6. While writing, put each result claim on its own source line and append `% ro-claim: C###`.
   Record every claim in `{mrel}/ro/claims.yaml` with its evidence cells (format in
   `.researchorchestra/reference/handoff-protocol.md`). Mark the main results as `headline: true`.
7. Compile with `latexmk -pdf` in `{ws_rel}/final` if LaTeX is available.{venue_compile}

{services}
"""
    return create_task(
        study, kind="paperorchestra.write", title=f"Write manuscript {ms_id} with PaperOrchestra from {snap_id}",
        stage_item=f"manuscript:{ms_id}:write", depends_on=[f"manuscript:{ms_id}:export"],
        workspace=ws_rel, inputs=inputs, instructions=instr, expected_outputs=outputs,
        constraints=[
            f"Do not modify `{ws_rel}/inputs/`, `{study.config.paths.evidence}/`, `{study.config.paths.results}/` "
            "or `experiments/` (hash-checked on completion).",
            "Never invent, reconstruct or extrapolate numbers; every number must trace to experimental_log.md.",
            "Do not invent authors, affiliations, venues, deadlines or acknowledgements.",
            *(["Double-blind venue: no author names, affiliations, acknowledgements, grant ids or links that "
               "identify the authors, in the paper or in supplementary material."]
              if venue and venue.get("anonymize", True) else []),
            "Do not claim statistical significance (none was computed).",
            "State that results are synthetic when the snapshot limitations say so.",
            "Writers may create drafts, figures and refinement snapshots only inside the workspace.",
        ],
        completion_checks=[
            "required outputs exist; inputs and snapshot unchanged (hashes)",
            "claims.yaml validates as a ClaimRegistry for this manuscript and snapshot",
            "every `% ro-claim:` id in final/paper.tex is registered, and at least one claim is headline",
            "then run `ro audit claims " + ms_id + "` (deterministic + upstream checks, raw reports retained)",
        ],
        recovery=[
            "If a PaperOrchestra gate fails, fix the draft and re-run the gate as the skill instructs.",
            "If inputs are wrong, do not edit them: fix the source records, freeze a new snapshot and re-export.",
            "If `ro task complete` reports problems, address them and run it again.",
        ],
        related={"manuscript": ms_id, "snapshot": snap_id, "paperorchestra_commit": vendor["commit"]},
        body=body)


@register_validator("paperorchestra.write")
def _validate_write(study: Study, task) -> dict[str, Any]:
    from researchorchestra.claims import load_registry, tex_claim_annotations

    ms_id = task.related["manuscript"]
    mdir = study.manuscript_dir(ms_id)
    em = read_json(mdir / "ro" / "export_manifest.json")
    problems = []
    ws = study.abs(em["workspace"])
    for rel, sha in em["inputs"].items():
        p = ws / rel
        if not p.is_file() or sha256_file(p) != sha:
            problems.append(f"workspace input {rel} changed or missing after export")
    ver = verify_snapshot(study, em["snapshot_id"])
    if not ver["ok"]:
        problems += [f"snapshot: {p}" for p in ver["problems"]]
    out: dict[str, Any] = {}
    try:
        reg = load_registry(study, ms_id)
        if reg.snapshot_id != em["snapshot_id"]:
            problems.append(f"claims.yaml snapshot {reg.snapshot_id} != exported snapshot {em['snapshot_id']}")
        if not any(c.headline for c in reg.claims):
            problems.append("claims.yaml has no headline claim")
        final = ws / "final" / "paper.tex"
        if final.exists():
            ann = tex_claim_annotations(final)
            unknown = sorted(set(ann) - {c.id for c in reg.claims})
            if unknown:
                problems.append(f"paper annotates unregistered claims: {unknown}")
            out["annotated_claims"] = sorted(ann)
        out["claims"] = len(reg.claims)
    except ROError as exc:
        problems.append(str(exc))
    out["pdf_present"] = (ws / "final" / "paper.pdf").exists()
    out["problems"] = problems
    return out
