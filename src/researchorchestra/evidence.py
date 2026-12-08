"""Immutable evidence snapshots: the central handoff boundary between experiments and
manuscripts.

A snapshot materializes canonical records, small raw outputs, generated tables (raw CSV
plus rounded Markdown/LaTeX views with a per-cell provenance map), figure data and the
script that renders each figure, limitations, and a hash manifest. It is published by an
atomic directory rename and made read-only. Re-freezing identical content is idempotent.

Two labels are kept separate:
* artifact validation (files, schemas, relationships, checksums) - machine checked;
* scientific review (protocol and interpretation) - a recorded researcher judgment.
"""

from __future__ import annotations

import csv
import io
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any

from researchorchestra import __version__
from researchorchestra.errors import ROError, ValidationFailed
from researchorchestra.project import Study
from researchorchestra.runs import plan_runs, reconcile, run_item_id, run_key
from researchorchestra.schemas.records import (
    ArtifactReference,
    AttemptStatus,
    EvidenceSnapshot,
    ExperimentDefinition,
    FigureRef,
    MetricRecord,
    RunAttempt,
    SnapshotExperiment,
    SourceLocation,
    TableRef,
    Uncertainty,
)
from researchorchestra.state import StageItem
from researchorchestra.util import (
    ROUNDING_POLICY,
    atomic_write_json,
    atomic_write_text,
    digest_obj,
    dump_yaml,
    iter_files,
    make_read_only,
    make_writable,
    read_json,
    read_structured,
    round_display,
    sha256_file,
    utcnow,
)

SD_METHOD = ("sample standard deviation (ddof=1) across seeds; each seed is one run on the same fixed data split, "
             "so it reflects what the run seed changes (the optimization, and any per-seed inputs the code selects; "
             "parts the seed does not change give an SD of 0, which is not uncertainty), not data-sampling "
             "variability")
SD_METHOD_PER_SEED = ("sample standard deviation (ddof=1) across seeds; each seed uses its own data split (per-seed "
                      "resampling recorded in the split manifest) and its own training run, so it reflects "
                      "split-to-split (data resampling) and optimization variability within this dataset")
SD_METHOD_UNKNOWN = ("sample standard deviation (ddof=1) across seeds; the definition does not record whether the "
                     "seed also changes the data split, so the sources of this variability are not identified")


def split_mode(study: Study, defn: ExperimentDefinition) -> str:
    """'per_seed' when the split manifest holds one split per run seed (top-level ``seeds`` or ``per_seed`` mapping
    keyed by seed), 'fixed' when the split policy declares a single split seed, else 'unknown'."""
    seeds = [s for s in defn.seeds if s is not None]
    if not seeds:
        return "unknown"
    try:
        dman = study.dataset_manifest(defn.dataset.manifest)
        sm = dman.split_manifest
        data = read_structured(study.abs(sm.path)) if sm and Path(sm.path).suffix in {".json", ".yaml", ".yml"} \
            else None
    except (ROError, OSError, ValueError):
        data = None
    per = (data.get("seeds") or data.get("per_seed")) if isinstance(data, dict) else None
    if isinstance(per, dict) and all(str(s) in {str(k) for k in per} for s in seeds):
        return "per_seed"
    return "fixed" if defn.dataset.split_policy.seed is not None else "unknown"


def sd_method(mode: str) -> str:
    return {"fixed": SD_METHOD, "per_seed": SD_METHOD_PER_SEED}.get(mode, SD_METHOD_UNKNOWN)


# ======================================================================= selection & validation


def _validate_attempt_artifacts(study: Study, att: RunAttempt) -> list[str]:
    problems = []
    for ref in [*att.outputs, *att.logs.values()]:
        p = study.abs(ref.path)
        if not p.is_file():
            problems.append(f"{att.id}: artifact {ref.path} missing")
        elif ref.sha256 and sha256_file(p) != ref.sha256:
            problems.append(f"{att.id}: artifact {ref.path} was modified after the run (hash mismatch)")
    return problems


def select_evidence(study: Study, exp_ids: list[str]) -> dict[str, Any]:
    """Collect included/excluded/unsuccessful attempts and validate them. Raises on any
    missing, stale or altered evidence."""
    reconcile(study)
    problems: list[str] = []
    sel: dict[str, Any] = {"experiments": [], "included": [], "excluded": [], "unsuccessful": [],
                           "records": [], "defs": {}}
    policy = study.config.policy.imported_historical_runs
    for exp_id in exp_ids:
        defn = study.definition(exp_id)
        sel["defs"][exp_id] = defn
        attempts = study.attempts(exp_id)
        plans = plan_runs(study, defn, attempts)
        fps = {}
        for p in plans:
            fps[p.run_key] = p.fingerprint
            mine = [a for a in attempts if a.run_key == p.run_key]
            excluded = [a for a in mine if a.exclusion is not None]
            for a in excluded:
                sel["excluded"].append({"attempt": a.id, "reason": a.exclusion.reason, "by": a.exclusion.by})
            for a in mine:
                if a.status != AttemptStatus.succeeded:
                    sel["unsuccessful"].append({"attempt": a.id, "status": a.status,
                                                "reason": a.failure.message if a.failure else None})
            if p.status == "done":
                att = p.valid_attempt
                if att.provenance.category == "imported_historical" and policy == "exclude":
                    sel["excluded"].append({"attempt": att.id, "reason": "policy.imported_historical_runs=exclude",
                                            "by": "policy"})
                    continue
                problems += _validate_attempt_artifacts(study, att)
                recs = study.metric_records(att)
                if not recs:
                    problems.append(f"{att.id}: no normalized metric records")
                for spec in defn.metrics:
                    r = next((r for r in recs if r.metric == spec.name), None)
                    if spec.required and (r is None or r.value is None):
                        problems.append(f"{att.id}: required metric {spec.name} missing")
                    if r is not None and r.source.sha256:
                        sp = study.abs(r.source.path)
                        if not sp.is_file() or sha256_file(sp) != r.source.sha256:
                            problems.append(f"{att.id}: metric source {r.source.path} missing or altered")
                sel["included"].append(att)
                sel["records"] += recs
            elif p.status == "stale":
                problems.append(f"{exp_id}/{p.run_key}: results are stale (inputs changed); re-run before freezing")
            elif p.status == "running":
                problems.append(f"{exp_id}/{p.run_key}: still running")
            elif not any(a.exclusion for a in [x for x in attempts if x.run_key == p.run_key]):
                problems.append(f"{exp_id}/{p.run_key}: no valid result ({p.status}); run it or exclude it with a reason")
        sel["experiments"].append(SnapshotExperiment(
            id=defn.id, version=defn.version, definition_digest=digest_obj(defn.model_dump(mode="json")),
            run_fingerprints=fps))
    if problems:
        raise ValidationFailed("artifact validation failed; snapshot not created:\n  - " + "\n  - ".join(problems),
                               details={"problems": problems})
    return sel


# ======================================================================= aggregation


def aggregate(defn: ExperimentDefinition, records: list[MetricRecord],
              sd_text: str = SD_METHOD) -> list[MetricRecord]:
    out = []
    for cond in defn.conditions:
        for spec in defn.metrics:
            rs = [r for r in records if r.experiment_id == defn.id and r.condition_id == cond.id
                  and r.metric == spec.name]
            vals = [r.value for r in rs if r.value is not None]
            cats = {r.provenance_category for r in rs}
            cat = "fresh_execution" if cats == {"fresh_execution"} else (
                "imported_historical" if "imported_historical" in cats else sorted(cats)[0] if cats else "fresh_execution")
            natures = {r.data_nature for r in rs}
            nature = natures.pop() if len(natures) == 1 else "unknown"
            base = dict(experiment_id=defn.id, attempt_id=None, condition_id=cond.id, seed=None, metric=spec.name,
                        metric_version=spec.version, definition=spec.definition, units=spec.units,
                        direction=spec.direction, split=spec.split, unit_kind="seed (independent training run)",
                        source=SourceLocation(path="records/metric_records.json"),
                        derived_from=[r.id for r in rs], provenance_category=cat, data_nature=nature,
                        analysis_kind=defn.analysis_kind, display_decimals=spec.display_decimals)
            agg_desc = f"mean over seeds of per-run values ({spec.aggregation})"
            if not vals:
                out.append(MetricRecord(id=f"agg:{defn.id}:{cond.id}:{spec.name}:mean", value=None,
                                        missing_reason="no included run reported this metric", n_units=0,
                                        aggregation=agg_desc, **base))
                continue
            mean = statistics.fmean(vals)
            unc = None
            notes = ""
            if len(vals) >= 2:
                unc = Uncertainty(kind="std", value=statistics.stdev(vals), method=sd_text)
            else:
                notes = "standard deviation not computed (fewer than 2 seeds)"
            out.append(MetricRecord(id=f"agg:{defn.id}:{cond.id}:{spec.name}:mean", value=mean, n_units=len(vals),
                                    aggregation=agg_desc, uncertainty=unc, notes=notes, **base))
    return out


# ======================================================================= tables


def _csv_text(header: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else (repr(v) if isinstance(v, float) else v) for v in r])
    return buf.getvalue()


def _md_table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines) + "\n"


def _tex_escape(s: str) -> str:
    for a, b in (("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"), ("_", r"\_"), ("#", r"\#"),
                 ("$", r"\$"), ("{", r"\{"), ("}", r"\}")):
        s = s.replace(a, b)
    return s


def _tex_table(title: str, header: list[str], rows: list[list[str]]) -> str:
    spec = "l" * 2 + "r" * (len(header) - 2) if len(header) > 2 else "l" * len(header)
    lines = [f"% Generated by ResearchOrchestra {__version__} from recorded values. {title}",
             "% " + ROUNDING_POLICY,
             r"\begin{tabular}{" + spec + "}", r"\toprule",
             " & ".join(_tex_escape(h) for h in header) + r" \\", r"\midrule"]
    lines += [" & ".join(_tex_escape(c) for c in r) + r" \\" for r in rows]
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines) + "\n"


def build_tables(defn: ExperimentDefinition, per_run: list[MetricRecord], aggs: list[MetricRecord],
                 attempts_by_run: dict[str, list[RunAttempt]], included_ids: set[str],
                 excluded: dict[str, str], sd_text: str = SD_METHOD) -> list[dict[str, Any]]:
    """Return table specs: {id, title, header, keys, rows_raw, rows_display, cells}."""
    tables = []
    label = {m.name: (m.label or m.name) for m in defn.metrics}
    # ---- main comparison
    header = ["Condition", "Role"]
    col_keys = ["condition", "role"]
    for m in defn.metrics:
        header += [f"{label[m.name]} (mean)", f"{label[m.name]} (SD)"]
        col_keys += [f"{m.name}_mean", f"{m.name}_sd"]
    header.append("Included runs")
    col_keys.append("n_seeds")
    rows_raw, rows_disp, cells = [], [], []
    for cond in defn.conditions:
        rr: list[Any] = [cond.label, cond.role]
        rd = [cond.label, cond.role]
        n = 0
        for m in defn.metrics:
            a = next(x for x in aggs if x.condition_id == cond.id and x.metric == m.name)
            n = max(n, a.n_units or 0)
            sd = a.uncertainty.value if a.uncertainty else None
            rr += [a.value, sd]
            rd += [round_display(a.value, m.display_decimals),
                   round_display(sd, m.display_decimals) if sd is not None else "not computed"]
            cells.append({"cell": f"{defn.id}_main/{cond.id}/{m.name}_mean", "raw": a.value,
                          "display": rd[-2], "record": a.id, "pointer": "/value", "units": m.units,
                          "split": m.split, "aggregation": a.aggregation, "n_units": a.n_units,
                          "derived_from": a.derived_from})
            cells.append({"cell": f"{defn.id}_main/{cond.id}/{m.name}_sd", "raw": sd, "display": rd[-1],
                          "record": a.id, "pointer": "/uncertainty/value", "units": m.units, "split": m.split,
                          "aggregation": sd_text, "n_units": a.n_units, "derived_from": a.derived_from})
        rr.append(n)
        rd.append(str(n))
        cells.append({"cell": f"{defn.id}_main/{cond.id}/n_seeds", "raw": n, "display": str(n),
                      "record": None, "pointer": None, "units": "count", "split": None,
                      "aggregation": "number of included seeds", "n_units": None, "derived_from": []})
        rows_raw.append(rr)
        rows_disp.append(rd)
    tables.append({"id": f"{defn.id}_main",
                   "title": f"Main comparison for {defn.id}: mean and sample standard deviation across seeds",
                   "header": header, "keys": col_keys, "rows_raw": rows_raw, "rows_display": rows_disp,
                   "cells": cells})
    # ---- per-run values
    has_ci = {m.name: any(r.uncertainty and r.uncertainty.kind == "ci" for r in per_run if r.metric == m.name)
              for m in defn.metrics}
    has_sd = {m.name: any(r.uncertainty and r.uncertainty.kind == "std" for r in per_run if r.metric == m.name)
              for m in defn.metrics}
    header = ["Condition", "Seed"]
    col_keys = ["condition", "seed"]
    for m in defn.metrics:
        header.append(label[m.name])
        col_keys.append(m.name)
        if has_ci[m.name]:
            header += [f"{label[m.name]} CI low", f"{label[m.name]} CI high"]
            col_keys += [f"{m.name}_ci_low", f"{m.name}_ci_high"]
        if has_sd[m.name]:
            header += [f"{label[m.name]} SD (reported)", f"{label[m.name]} n (reported)"]
            col_keys += [f"{m.name}_reported_sd", f"{m.name}_reported_n"]
    rows_raw, rows_disp, cells = [], [], []
    for cond in defn.conditions:
        for seed in defn.seeds:
            rk = run_key(cond.id, seed)
            recs = [r for r in per_run if r.condition_id == cond.id and r.seed == seed]
            if not recs:
                continue
            rr = [cond.label, seed if seed is not None else "not recorded"]
            rd = [cond.label, str(seed) if seed is not None else "not recorded"]
            if seed is not None:
                cells.append({"cell": f"{defn.id}_per_run/{rk}/seed", "raw": seed, "display": str(seed),
                              "record": None, "pointer": None, "units": "identifier", "split": None,
                              "aggregation": "run identifier (seed)", "n_units": None,
                              "derived_from": sorted({r.attempt_id for r in recs if r.attempt_id})})
            for m in defn.metrics:
                r = next((x for x in recs if x.metric == m.name), None)
                v = r.value if r else None
                rr.append(v)
                rd.append(round_display(v, m.display_decimals))
                cells.append({"cell": f"{defn.id}_per_run/{rk}/{m.name}", "raw": v, "display": rd[-1],
                              "record": r.id if r else None, "pointer": "/value", "units": m.units,
                              "split": m.split, "aggregation": m.aggregation, "n_units": r.n_units if r else None,
                              "derived_from": []})
                if has_ci[m.name]:
                    lo = r.uncertainty.low if r and r.uncertainty else None
                    hi = r.uncertainty.high if r and r.uncertainty else None
                    rr += [lo, hi]
                    rd += [round_display(lo, m.display_decimals) if lo is not None else "not computed",
                           round_display(hi, m.display_decimals) if hi is not None else "not computed"]
                    meth = r.uncertainty.method if r and r.uncertainty else None
                    for suffix, val, ptr in (("ci_low", lo, "/uncertainty/low"), ("ci_high", hi, "/uncertainty/high")):
                        cells.append({"cell": f"{defn.id}_per_run/{rk}/{m.name}_{suffix}", "raw": val,
                                      "display": rd[-2] if suffix == "ci_low" else rd[-1],
                                      "record": r.id if r else None, "pointer": ptr, "units": m.units,
                                      "split": m.split, "aggregation": meth, "n_units": r.n_units if r else None,
                                      "derived_from": []})
                if has_sd[m.name]:
                    sd = r.uncertainty.value if r and r.uncertainty and r.uncertainty.kind == "std" else None
                    n = r.n_units if r else None
                    rr += [sd, n]
                    rd += [round_display(sd, m.display_decimals) if sd is not None else "not reported",
                           str(n) if n is not None else "not reported"]
                    cells.append({"cell": f"{defn.id}_per_run/{rk}/{m.name}_reported_sd", "raw": sd,
                                  "display": rd[-2], "record": r.id if r else None, "pointer": "/uncertainty/value",
                                  "units": m.units, "split": m.split,
                                  "aggregation": r.uncertainty.method if r and r.uncertainty else None,
                                  "n_units": n, "derived_from": []})
                    cells.append({"cell": f"{defn.id}_per_run/{rk}/{m.name}_reported_n", "raw": n,
                                  "display": rd[-1], "record": r.id if r else None, "pointer": "/n_units",
                                  "units": r.unit_kind if r else None, "split": m.split,
                                  "aggregation": "number of units as reported upstream", "n_units": None,
                                  "derived_from": []})
            rows_raw.append(rr)
            rows_disp.append(rd)
    tables.append({"id": f"{defn.id}_per_run", "title": f"Per-run values for {defn.id} (included runs only)",
                   "header": header, "keys": col_keys, "rows_raw": rows_raw, "rows_display": rows_disp,
                   "cells": cells})
    # ---- run accounting (preserves failures and exclusions)
    header = ["Condition", "Seed", "Attempts", "Final status", "Included", "Reason"]
    rows_raw, rows_disp, cells = [], [], []
    for cond in defn.conditions:
        for seed in defn.seeds:
            rk = run_key(cond.id, seed)
            atts = attempts_by_run.get(rk, [])
            if not atts:
                continue
            last = atts[-1]
            inc = any(a.id in included_ids for a in atts)
            reason = ""
            if not inc:
                reason = excluded.get(last.id) or (last.failure.message if last.failure else "not included")
            failed_before = [a for a in atts if a.status != AttemptStatus.succeeded]
            if inc and failed_before:
                reason = f"{len(failed_before)} earlier unsuccessful attempt(s) preserved in records"
            row = [cond.label, seed if seed is not None else "not recorded", len(atts), str(last.status),
                   "yes" if inc else "no", reason]
            rows_raw.append(row)
            rows_disp.append([str(x) for x in row])
            if seed is not None:
                cells.append({"cell": f"{defn.id}_runs/{rk}/seed", "raw": seed, "display": str(seed),
                              "record": None, "pointer": None, "units": "identifier", "split": None,
                              "aggregation": "run identifier (seed)", "n_units": None,
                              "derived_from": [a.id for a in atts]})
            cells.append({"cell": f"{defn.id}_runs/{rk}/attempts", "raw": len(atts), "display": str(len(atts)),
                          "record": None, "pointer": None, "units": "count", "split": None,
                          "aggregation": "number of recorded attempts", "n_units": None,
                          "derived_from": [a.id for a in atts]})
    tables.append({"id": f"{defn.id}_runs", "title": f"Run accounting for {defn.id}", "header": header,
                   "keys": ["condition", "seed", "attempts", "final_status", "included", "reason"],
                   "rows_raw": rows_raw, "rows_display": rows_disp, "cells": cells})
    return tables


# ======================================================================= figures

FIGURE_SCRIPT = '''"""Render {fig_id} from {data_name}. Generated by ResearchOrchestra; reads only recorded values.

Usage: python {script_name} {data_name} {image_name}
"""
import csv
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

rows = list(csv.DictReader(open(sys.argv[1], newline="")))
conds = []
for r in rows:
    if r["condition"] not in conds:
        conds.append(r["condition"])
fig, ax = plt.subplots(figsize=(4.2, 3.2))
for i, c in enumerate(conds):
    vals = [float(r["value"]) for r in rows if r["condition"] == c and r["value"] != ""]
    ax.scatter([i] * len(vals), vals, color="0.35", s=18, zorder=3, label="per-seed value" if i == 0 else None)
    if vals:
        m = sum(vals) / len(vals)
        ax.hlines(m, i - 0.25, i + 0.25, color="black", linewidth=2, zorder=4, label="mean" if i == 0 else None)
ax.set_xticks(range(len(conds)))
ax.set_xticklabels([next(r["label"] for r in rows if r["condition"] == c) for c in conds])
ax.set_xlim(-0.6, len(conds) - 0.4)
ax.set_ylabel({ylabel!r})
ax.set_title({title!r}, fontsize=9)
ax.legend(fontsize=7, frameon=False)
fig.tight_layout()
fig.savefig(sys.argv[2], dpi=200, metadata={{"Software": None}})
'''


def build_figure(defn: ExperimentDefinition, per_run: list[MetricRecord], out_dir: Path,
                 render: bool) -> FigureRef:
    spec = next((m for m in defn.metrics if m.primary), defn.metrics[0])
    fig_id = f"fig_{defn.id.replace('-', '_')}_{spec.name}"
    data = out_dir / f"{fig_id}.csv"
    rows = []
    for cond in defn.conditions:
        for r in per_run:
            if r.condition_id == cond.id and r.metric == spec.name:
                rows.append([cond.id, cond.label, r.seed, r.value])
    atomic_write_text(data, _csv_text(["condition", "label", "seed", "value"], rows))
    script = out_dir / f"{fig_id}.py"
    direction = {"minimize": "lower is better", "maximize": "higher is better"}.get(spec.direction, "")
    ylabel = f"{spec.label or spec.name} ({spec.units})" if spec.units else (spec.label or spec.name)
    atomic_write_text(script, FIGURE_SCRIPT.format(
        fig_id=fig_id, data_name=data.name, script_name=script.name, image_name=f"{fig_id}.png",
        ylabel=ylabel, title=f"{spec.label or spec.name} on {spec.split} split per condition ({direction})"))
    image = out_dir / f"{fig_id}.png"
    title = f"{spec.label or spec.name} per seed and mean per condition ({defn.id})"
    if not render:
        return FigureRef(id=fig_id, title=title, data_csv=f"figures/{data.name}", script=f"figures/{script.name}",
                         image=None, status="not_rendered", reason="figure rendering disabled in configuration")
    res = subprocess.run([sys.executable, "-I", str(script), str(data), str(image)], capture_output=True,
                         text=True, timeout=120, cwd=str(out_dir))
    if res.returncode != 0 or not image.exists():
        return FigureRef(id=fig_id, title=title, data_csv=f"figures/{data.name}", script=f"figures/{script.name}",
                         image=None, status="not_rendered",
                         reason=f"render script failed (matplotlib installed? `uv sync --extra demo`): "
                                f"{res.stderr.strip()[-300:]}")
    return FigureRef(id=fig_id, title=title, data_csv=f"figures/{data.name}", script=f"figures/{script.name}",
                     image=f"figures/{image.name}", status="rendered")


# ======================================================================= freeze


def _limitations(study: Study, sel: dict, extra: list[str]) -> list[str]:
    lims = []
    natures = {a.provenance.data_nature for a in sel["included"]}
    for exp_id, defn in sel["defs"].items():
        dman = study.dataset_manifest(defn.dataset.manifest)
        if dman.nature == "synthetic":
            lims.append(f"{exp_id} uses the synthetic dataset '{dman.id}'. These are demonstration/simulation "
                        "results and are not evidence about real-world data or human behaviour.")
        k = len(defn.seeds)
        if None in defn.seeds:
            lims.append(f"{exp_id}: seeds were not recorded upstream; each condition is represented by the run(s) "
                        "reported by the source, and no across-seed variability can be computed here. Any SD shown "
                        "as 'reported' comes from the upstream output with an unrecorded method.")
        elif split_mode(study, defn) == "per_seed":
            lims.append(f"{exp_id}: {k} seed(s) per condition, each with its own data split from one dataset; the "
                        "reported SD across seeds reflects split-to-split and optimization variability within this "
                        "dataset, not variability over datasets.")
        elif split_mode(study, defn) == "fixed":
            lims.append(f"{exp_id}: {k} seed(s) per condition on one fixed data split; the reported SD across "
                        "seeds reflects what the run seed changes (the optimization, and any per-seed inputs the "
                        "code selects, such as recorded upstream runs of the same seed), not variability over "
                        "datasets or splits.")
        else:
            lims.append(f"{exp_id}: {k} seed(s) per condition; the definition does not record whether the seed also "
                        "changes the data split, so the sources of the reported SD across seeds are not identified.")
        if defn.analysis_kind == "exploratory":
            lims.append(f"{exp_id} is labeled exploratory; its results are not confirmatory tests.")
    lims.append("No statistical significance test was computed for any comparison in this snapshot.")
    if "unknown" in natures:
        lims.append("Some included runs have unknown data nature (synthetic vs real-world).")
    imported = [a for a in sel["included"] if a.provenance.category == "imported_historical"]
    if imported:
        gaps = sorted({g for a in imported for g in a.provenance.gaps})
        lims.append(f"{len(imported)} included run(s) are imported historical runs with incomplete execution "
                    f"provenance (missing: {', '.join(gaps) or 'unspecified'}).")
    if sel["excluded"]:
        lims.append(f"{len(sel['excluded'])} attempt(s) were excluded with recorded reasons (see run accounting).")
    if sel["unsuccessful"]:
        lims.append(f"{len(sel['unsuccessful'])} unsuccessful attempt(s) are preserved in the records.")
    lims += [f"Researcher-provided: {x}" for x in extra]
    return lims


def freeze(study: Study, exp_ids: list[str], title: str | None = None,
           extra_limitations: list[str] | None = None, activate: bool = True) -> tuple[EvidenceSnapshot, bool]:
    """Freeze validated results. Returns (snapshot, created). Identical content returns the
    existing snapshot (created=False). A new snapshot becomes the active one unless ``activate`` is False
    and another snapshot is already active (the release condition R3 compares a manuscript's snapshot with
    the active one, so freezing other experiments must not silently move it)."""
    if not exp_ids:
        raise ROError("no experiments selected")
    exp_ids = sorted(set(exp_ids))
    sel = select_evidence(study, exp_ids)
    included_ids = {a.id for a in sel["included"]}
    excluded_map = {e["attempt"]: e["reason"] for e in sel["excluded"]}
    all_tables: list[dict] = []
    aggs_all: list[MetricRecord] = []
    modes: dict[str, str] = {}
    for exp_id in exp_ids:
        defn = sel["defs"][exp_id]
        per_run = [r for r in sel["records"] if r.experiment_id == exp_id]
        modes[exp_id] = split_mode(study, defn)
        aggs = aggregate(defn, per_run, sd_method(modes[exp_id]))
        aggs_all += aggs
        atts = study.attempts(exp_id)
        by_run: dict[str, list[RunAttempt]] = {}
        for a in atts:
            by_run.setdefault(a.run_key, []).append(a)
        all_tables += build_tables(defn, per_run, aggs, by_run, included_ids, excluded_map,
                                   sd_method(modes[exp_id]))
    limitations = _limitations(study, sel, extra_limitations or [])
    sd_texts = {sd_method(m) for m in modes.values()} or {SD_METHOD}
    agg_policy = ("mean across seeds; SD = " + next(iter(sd_texts)) if len(sd_texts) == 1 else
                  "mean across seeds; SD = " + "; ".join(f"{e}: {sd_method(m)}" for e, m in sorted(modes.items())))
    policy = {"imported_historical_runs": study.config.policy.imported_historical_runs,
              "rounding": ROUNDING_POLICY, "aggregation": agg_policy}
    content = {
        "experiments": [e.model_dump(mode="json") for e in sel["experiments"]],
        "included": sorted((a.id, sorted((o.path, o.sha256) for o in a.outputs)) for a in sel["included"]),
        "excluded": sel["excluded"],
        "records": sorted(r.model_dump_json() for r in sel["records"]),
        "aggregates": sorted(r.model_dump_json() for r in aggs_all),
        "tables": [{k: t[k] for k in ("id", "header", "rows_raw", "rows_display")} for t in all_tables],
        "limitations": limitations, "policy": policy,
    }
    content_digest = digest_obj(content)
    for existing in study.snapshots():
        if existing.content_digest == content_digest:
            return existing, False

    evd = study.p("evidence")
    evd.mkdir(parents=True, exist_ok=True)
    with study.state.transaction("ro evidence freeze", f"freeze {','.join(exp_ids)}") as st:
        for existing in study.snapshots():  # re-check under the lock (concurrent identical freeze)
            if existing.content_digest == content_digest:
                return existing, False
        snap_id = st.next_id("ev", 4)
        while (evd / snap_id).exists():
            snap_id = st.next_id("ev", 4)
        staging = evd / f".staging-{snap_id}"
        if staging.exists():
            make_writable(staging)
            shutil.rmtree(staging)
        try:
            supersedes = None
            prior = [s for s in study.snapshots() if {e.id for e in s.experiments} & set(exp_ids)]
            if prior:
                supersedes = sorted(prior, key=lambda s: s.created_at)[-1].id
            snap = _write_snapshot_dir(study, staging, snap_id, sel, all_tables, aggs_all, limitations, policy,
                                       content_digest, title, supersedes)
            staging.rename(evd / snap_id)
        except BaseException:
            if staging.exists():
                make_writable(staging)
                shutil.rmtree(staging, ignore_errors=True)
            raise
        make_read_only(evd / snap_id)
        deps = [run_item_id(a.experiment_id, a.run_key) for a in sel["included"]]
        st.upsert(StageItem(
            id=f"snapshot:{snap_id}", kind="evidence_snapshot", status="completed", depends_on=sorted(deps),
            fingerprint=content_digest, completed_at=snap.created_at,
            outputs={f"{study.config.paths.evidence}/{snap_id}/MANIFEST.json":
                     sha256_file(evd / snap_id / "MANIFEST.json")},
            revision={"researchorchestra": __version__},
            machine_validation={"status": "passed", "at": snap.created_at,
                                "scope": "required files, schemas, relationships and checksums"},
            scientific_review={"status": "not_reviewed"},
            detail={"experiments": exp_ids, "supersedes": supersedes}))
        if activate or not st.active_snapshot:
            st.active_snapshot = snap_id
    return snap, True


def activate_snapshot(study: Study, snap_id: str, by: str, rationale: str) -> dict:
    """Make an existing, verified and current snapshot the active one (a recorded researcher choice)."""
    if not by.strip() or not rationale.strip():
        raise ROError("--by and --rationale are required")
    snap = study.snapshot(snap_id)
    ver = verify_snapshot(study, snap_id)
    if not ver["ok"]:
        raise ValidationFailed(f"{snap_id} failed verification: {ver['problems']}")
    fresh = snapshot_freshness(study, snap)
    if not fresh["current"]:
        raise ROError(f"{snap_id} is not current: {fresh['stale_reasons'] or 'superseded by ' + str(fresh['superseded_by'])}",
                      hint="only a current snapshot can be active; freeze the experiments again")
    with study.state.transaction("ro evidence activate", f"activate {snap_id}") as st:
        prev = st.active_snapshot
        if prev == snap_id:
            return {"snapshot": snap_id, "previous": prev, "unchanged": True}
        entry = {"at": utcnow(), "snapshot": snap_id, "previous": prev, "by": by, "rationale": rationale}
        old = st.items.get("evidence:active_snapshot")
        st.upsert(StageItem(id="evidence:active_snapshot", kind="snapshot_activation", status="completed",
                            completed_at=entry["at"], detail={"changes": [
                                *((old.detail.get("changes") or []) if old else []), entry]}))
        st.active_snapshot = snap_id
    return entry


def _write_snapshot_dir(study, staging: Path, snap_id: str, sel: dict, tables: list[dict],
                        aggs: list[MetricRecord], limitations: list[str], policy: dict, content_digest: str,
                        title: str | None, supersedes: str | None) -> EvidenceSnapshot:
    (staging / "records").mkdir(parents=True)
    for d in ("tables", "figures", "raw", "records/definitions", "records/protocols", "records/datasets"):
        (staging / d).mkdir(parents=True, exist_ok=True)
    external: list[ArtifactReference] = []
    limit = study.config.evidence.materialize_max_bytes
    for exp_id, defn in sel["defs"].items():
        atomic_write_text(staging / "records" / "definitions" / f"{exp_id}.yaml",
                          dump_yaml(defn.model_dump(mode="json")))
        proto = study.abs(defn.protocol.path)
        shutil.copy2(proto, staging / "records" / "protocols" / f"{exp_id}--{proto.name}")
        dman = study.abs(defn.dataset.manifest)
        shutil.copy2(dman, staging / "records" / "datasets" / dman.name)
        if defn.config:
            (staging / "records" / "configs").mkdir(exist_ok=True)
            cfg = study.abs(defn.config)
            shutil.copy2(cfg, staging / "records" / "configs" / f"{exp_id}--{cfg.name}")
    atts = []
    for exp_id in sel["defs"]:
        atts += study.attempts(exp_id)
    atomic_write_json(staging / "records" / "attempts.json", [a.model_dump(mode="json") for a in atts])
    atomic_write_json(staging / "records" / "metric_records.json",
                      [r.model_dump(mode="json") for r in sel["records"]])
    atomic_write_json(staging / "records" / "aggregates.json", [r.model_dump(mode="json") for r in aggs])
    for att in sel["included"]:
        out_root = study.attempt_results_dir(att.experiment_id, att.run_key, att.id) / "outputs"
        for ref in att.outputs:
            src = study.abs(ref.path)
            if (ref.bytes or 0) <= limit:
                # Keep the output tree: same-named files in different folders (attn/i/x.npz, attn/ii/x.npz) must not
                # overwrite each other in the snapshot.
                try:
                    rel = src.relative_to(out_root)
                except ValueError:
                    rel = Path(src.name)
                dst = staging / "raw" / att.id / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            else:
                external.append(ArtifactReference(path=ref.path, sha256=ref.sha256, bytes=ref.bytes,
                                                  role=f"large output of {att.id}", storage="study",
                                                  note="referenced by content hash, not materialized"))
    trefs = []
    for t in tables:
        base = staging / "tables" / t["id"]
        atomic_write_text(base.with_suffix(".csv"), _csv_text(t["keys"], t["rows_raw"]))
        atomic_write_text(base.with_suffix(".md"), f"**{t['title']}**\n\n" + _md_table(t["header"], t["rows_display"]))
        atomic_write_text(base.with_suffix(".tex"), _tex_table(t["title"], t["header"], t["rows_display"]))
        atomic_write_json(staging / "tables" / f"{t['id']}.cells.json", t["cells"])
        trefs.append(TableRef(id=t["id"], title=t["title"], csv=f"tables/{t['id']}.csv",
                              markdown=f"tables/{t['id']}.md", latex=f"tables/{t['id']}.tex",
                              columns=t["keys"], rounding=ROUNDING_POLICY))
    figs = []
    for exp_id, defn in sel["defs"].items():
        per_run = [r for r in sel["records"] if r.experiment_id == exp_id]
        figs.append(build_figure(defn, per_run, staging / "figures", study.config.evidence.render_figures))
    atomic_write_text(staging / "LIMITATIONS.md",
                      "# Limitations\n\n" + "\n".join(f"- {x}" for x in limitations) + "\n")
    snap = EvidenceSnapshot(
        id=snap_id, created_at=utcnow(), title=title or f"Evidence snapshot {snap_id}",
        experiments=sel["experiments"], included_attempts=sorted(a.id for a in sel["included"]),
        excluded_attempts=sel["excluded"], unsuccessful_attempts=sel["unsuccessful"],
        records={"definitions": "records/definitions", "attempts": "records/attempts.json",
                 "metric_records": "records/metric_records.json", "aggregates": "records/aggregates.json",
                 "protocols": "records/protocols", "datasets": "records/datasets", "configs": "records/configs"},
        tables=trefs, figures=figs, limitations=limitations, external_artifacts=external, policy=policy,
        content_digest=content_digest, supersedes=supersedes,
        generator={"name": "researchorchestra", "version": __version__})
    atomic_write_json(staging / "snapshot.json", snap.model_dump(mode="json"))
    manifest = {f.relative_to(staging).as_posix(): sha256_file(f) for f in iter_files(staging)}
    atomic_write_json(staging / "MANIFEST.json", {"snapshot": snap_id, "files": manifest})
    return snap


# ======================================================================= verify, freshness, review


def verify_snapshot(study: Study, snap_id: str) -> dict[str, Any]:
    d = study.snapshot_dir(snap_id)
    problems: list[str] = []
    if not (d / "MANIFEST.json").exists():
        return {"snapshot": snap_id, "ok": False, "problems": ["MANIFEST.json missing"]}
    man = read_json(d / "MANIFEST.json")["files"]
    for rel, sha in man.items():
        p = d / rel
        if not p.is_file():
            problems.append(f"missing {rel}")
        elif sha256_file(p) != sha:
            problems.append(f"modified {rel}")
    on_disk = {f.relative_to(d).as_posix() for f in iter_files(d)} - {"MANIFEST.json"}
    for extra in sorted(on_disk - set(man)):
        problems.append(f"unexpected file {extra}")
    try:
        snap = study.snapshot(snap_id)
        for ext in snap.external_artifacts:
            p = study.abs(ext.path)
            if not p.is_file():
                problems.append(f"external artifact missing: {ext.path}")
            elif ext.sha256 and sha256_file(p) != ext.sha256:
                problems.append(f"external artifact changed: {ext.path}")
    except ROError as exc:
        problems.append(str(exc))
    return {"snapshot": snap_id, "ok": not problems, "problems": problems}


def snapshot_freshness(study: Study, snap: EvidenceSnapshot, all_snaps: list[EvidenceSnapshot] | None = None) -> dict:
    reasons = []
    for e in snap.experiments:
        try:
            defn = study.definition(e.id)
        except ROError:
            reasons.append(f"{e.id} no longer defined")
            continue
        current = {p.run_key: p.fingerprint for p in plan_runs(study, defn)}
        for rk, fp in e.run_fingerprints.items():
            if current.get(rk) != fp:
                reasons.append(f"{e.id}/{rk} inputs changed since freezing")
    all_snaps = all_snaps if all_snaps is not None else study.snapshots()
    superseded_by = [s.id for s in all_snaps if s.supersedes == snap.id]
    return {"snapshot": snap.id, "current": not reasons and not superseded_by, "stale_reasons": reasons,
            "superseded_by": superseded_by}


def review_snapshot(study: Study, snap_id: str, verdict: str, reviewer: str, reviewer_kind: str,
                    rationale: str) -> dict:
    if verdict not in {"accepted", "accepted_with_caveats", "rejected"}:
        raise ROError("verdict must be accepted, accepted_with_caveats or rejected")
    if not rationale.strip():
        raise ROError("a scientific review requires a rationale")
    study.snapshot(snap_id)
    rec = {"schema_version": "1.0", "snapshot_id": snap_id, "verdict": verdict, "reviewer": reviewer,
           "reviewer_kind": reviewer_kind, "rationale": rationale, "at": utcnow(), "label": "judgment",
           "scope": "protocol adequacy and interpretation; does not re-check artifacts"}
    rdir = study.p("evidence") / "reviews"
    rdir.mkdir(parents=True, exist_ok=True)
    with study.state.transaction("ro evidence review", f"review {snap_id}") as st:
        n = len(list(rdir.glob(f"{snap_id}-R*.yaml"))) + 1
        atomic_write_text(rdir / f"{snap_id}-R{n}.yaml", dump_yaml(rec))
        item = st.items.get(f"snapshot:{snap_id}")
        if item is not None:
            item.scientific_review = {"status": verdict, "reviewer": reviewer, "reviewer_kind": reviewer_kind,
                                      "at": rec["at"], "record": f"evidence/reviews/{snap_id}-R{n}.yaml"}
            st.upsert(item)
    return rec
