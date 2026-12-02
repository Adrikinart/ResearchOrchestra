"""Synthetic CPU demonstration (vertical slice) and its artifact checks.

Everything executed here is real: the study code runs on CPU through the bounded executor and
all numbers come from those runs. The data are synthetic; the results say nothing about human
attention or any real dataset. The PaperOrchestra writing stage is *prepared* as an agent task and
left ``awaiting_agent`` — a Python command cannot perform it. The review finding and proposal used
in step 8 are scripted demonstration inputs and are labeled as such.
"""

from __future__ import annotations

import csv
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from researchorchestra.adapters.paperorchestra import LOG_HEADINGS, export
from researchorchestra.errors import ROError
from researchorchestra.evidence import freeze, select_evidence, verify_snapshot
from researchorchestra.project import Study
from researchorchestra.research import add_experiment, add_hypothesis, add_question
from researchorchestra.review import create_proposal, import_findings
from researchorchestra.runs import execute_experiment, register_dataset
from researchorchestra.scaffold import init_study
from researchorchestra.status import resume
from researchorchestra.upstream import load_lock
from researchorchestra.util import (
    atomic_write_text,
    dump_yaml,
    iter_files,
    read_json,
    round_display,
    sha256_file,
)

DEMO_NOTE = ("Synthetic demonstration: real CPU executions on generated data. Results are not evidence about human "
             "attention or real data. The PaperOrchestra writing task is prepared (awaiting_agent), not executed.")

DEFINITION = {
    "title": "L2 weight decay vs no weight decay for SGD linear regression (synthetic demo)",
    "hypothesis_id": "h-001",
    "protocol": {"id": "linreg-protocol", "version": "1", "path": "research/protocols/linreg-protocol-v1.md"},
    "analysis_kind": "confirmatory",
    "comparison": {"kind": "baseline_vs_variant", "description": "weight decay 0.05 versus no weight decay",
                   "baseline": "baseline", "treatments": ["ridge"]},
    "conditions": [
        {"id": "baseline", "label": "No weight decay", "role": "baseline",
         "description": "minibatch SGD without weight decay", "config_overrides": {"weight_decay": 0.0}},
        {"id": "ridge", "label": "Weight decay 0.05", "role": "treatment",
         "description": "minibatch SGD with L2 weight decay lambda = 0.05 fixed a priori",
         "config_overrides": {"weight_decay": 0.05}},
    ],
    "dataset": {"id": "synthetic-linear-v1", "manifest": "data/manifests/synthetic-linear-v1.json",
                "split_policy": {"method": "random permutation by generator seed 1234; index lists in "
                                           "data/splits_v1.json", "seed": 1234, "protected_splits": ["test"],
                                 "selection_split": "val", "grouping_keys": [], "frozen": True}},
    "command": {"argv": ["{python}", "src/train.py", "--config", "{config}", "--output-dir", "{output_dir}"],
                "cwd": ".", "output_contract": {"metrics_file": "metrics.json", "required_files": ["predictions.csv"]}},
    "config": "configs/base.yaml",
    "metrics": [
        {"name": "test_mse", "label": "Test MSE", "definition": "mean squared error on the test split",
         "units": "squared target units", "direction": "minimize", "split": "test",
         "aggregation": "mean over test examples", "unit_of_analysis": "test example", "primary": True,
         "display_decimals": 3},
        {"name": "test_mae", "label": "Test MAE", "definition": "mean absolute error on the test split",
         "units": "target units", "direction": "minimize", "split": "test",
         "aggregation": "mean over test examples", "unit_of_analysis": "test example", "display_decimals": 3},
        {"name": "val_mse", "label": "Validation MSE", "definition": "mean squared error on the validation split",
         "units": "squared target units", "direction": "minimize", "split": "val",
         "aggregation": "mean over validation examples", "unit_of_analysis": "validation example",
         "display_decimals": 3},
    ],
    "seeds": [0, 1, 2],
    "resources": {"device": "cpu", "timeout_seconds": 60, "max_attempts_per_run": 2, "cpu_threads": 1},
    "source_paths": ["src"],
}

DEMO_FINDINGS = {"findings": [{
    "severity": "major", "category": "generalization",
    "text": "The comparison uses a single synthetic data draw and split; the direction of the effect may not hold "
            "for other draws of the same generator.",
    "rationale": "Seeds vary only initialization and minibatch order, so the across-seed SD does not capture "
                 "variability over datasets (see snapshot limitations).",
    "affected_claims": []}]}

DEMO_PROPOSAL = {
    "title": "Repeat the weight-decay comparison over independent synthetic data draws",
    "motivating_findings": ["F-001"],
    "affected_claims": [],
    "hypothesis": "The sign of the test-MSE difference between weight decay 0.05 and no weight decay is the same "
                  "across independent draws of the synthetic generator.",
    "comparison": "baseline (weight decay 0.0) versus ridge (weight decay 0.05), per data draw",
    "datasets_splits": "five new draws of src/make_dataset.py with generator seeds to be fixed before running; "
                       "same split sizes; test split protected",
    "metrics": ["test_mse", "test_mae", "val_mse"],
    "estimated_resources": {"cpu_seconds": {"estimate": 15, "low": 8, "high": 60, "unit": "CPU seconds"}},
    "resource_uncertainty_note": "Estimate scaled from the six recorded demo runs (sub-second each); process "
                                 "start-up dominates, so the range is wide.",
    "expected_artifacts": ["dataset manifests for each draw", "30 run attempts", "evidence snapshot with per-draw tables"],
    "changes_protected_protocol": False, "changes_scope": True, "exceeds_budget": False,
}


def _resource_dir() -> Path:
    return Path(str(resources.files("researchorchestra.resources").joinpath("demo_study")))


def run_demo(path: Path) -> dict[str, Any]:
    path = path.resolve()
    if path.exists() and any(path.iterdir()):
        raise ROError(f"{path} exists and is not empty", hint="choose a new directory for the demo study")
    steps: list[dict[str, Any]] = []

    def step(name: str, ok: bool, summary: str, **extra):
        steps.append({"step": name, "ok": ok, "summary": summary, **extra})

    # 1. initialize study + local Claude instructions
    rep = init_study(path, name="synthetic-linreg-demo", profile="generic-ml", python=sys.executable,
                     researcher="demo operator (ro demo run)")
    study = Study(path)
    integ = rep.get("integrations", {})
    step("1 init", "error" not in integ, f"study at {path}; integrations: "
         + ", ".join(f"{k}@{str(v.get('commit'))[:12]}" for k, v in integ.items() if isinstance(v, dict)))
    # 2. question, hypothesis, protocol, data, definition
    src = _resource_dir()
    for f in iter_files(src):
        dst = path / f.relative_to(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    add_question(study, "Does L2 weight decay reduce held-out error of an SGD-trained linear model when training "
                        "data are scarce and features are correlated? (synthetic demonstration)",
                 motivation="Demonstrates the ResearchOrchestra workflow end to end on a CPU-only synthetic task.",
                 scope="One synthetic generator, one data draw, two conditions, three seeds.",
                 expected_contribution="A reproducible, provenance-tracked demonstration of the workflow; no "
                                       "scientific contribution about real data is claimed.",
                 origin={"kind": "demo"})
    add_hypothesis(study, "With 40 training examples and 30 correlated features, adding L2 weight decay "
                          "(lambda = 0.05) lowers mean test MSE relative to no weight decay.",
                   question_id="q-001", rationale="Weight decay shrinks high-variance directions of the fit.",
                   predictions=["mean test MSE (ridge) < mean test MSE (baseline) across seeds"],
                   origin={"kind": "demo"})
    gen = subprocess.run([sys.executable, "src/make_dataset.py", "--out", "data", "--seed", "1234"], cwd=path,
                         capture_output=True, text=True, timeout=120)
    if gen.returncode != 0:
        raise ROError(f"dataset generation failed: {gen.stderr}")
    register_dataset(study, "synthetic-linear-v1", ["data/synthetic_linear_v1.csv"], "synthetic",
                     "Synthetic linear-regression data: 30 correlated features from 5 latent factors, sparse "
                     "ground-truth weights, Gaussian noise.", split_manifest="data/splits_v1.json",
                     split_sizes={"train": 40, "val": 100, "test": 500},
                     generated_by="python src/make_dataset.py --out data --seed 1234")
    draft = path / "experiments" / "_drafts" / "exp-001.yaml"
    atomic_write_text(draft, dump_yaml(DEFINITION))
    defn, warnings = add_experiment(study, draft)
    step("2 record", not warnings, f"q-001, h-001, {defn.id}, dataset synthetic-linear-v1"
         + (f"; warnings {warnings}" if warnings else ""))
    # 3. execute
    runs = execute_experiment(study, defn.id)
    ok = all(r.get("status") == "succeeded" for r in runs)
    step("3 execute", ok, f"{sum(r['action'] == 'executed' for r in runs)} runs executed on CPU: "
         + ", ".join(f"{r['run_key']}={r.get('status')}" for r in runs))
    # 4. validate + freeze
    sel = select_evidence(study, [defn.id])
    snap, created = freeze(study, [defn.id], title="Synthetic weight-decay demonstration")
    step("4 freeze", created and verify_snapshot(study, snap.id)["ok"],
         f"artifact validation passed for {len(sel['included'])} attempts; snapshot {snap.id}")
    # 5. export to PaperOrchestra
    ms_id, ms_created, ex = export(study, snap.id)
    vi = ex["upstream"]["validate_inputs"]
    step("5 export", ms_created and vi["exit_code"] == 0,
         f"{ms_id}: upstream validate_inputs.py exit {vi['exit_code']}, check_idea_density exit "
         f"{ex['upstream']['check_idea_density']['exit_code']}, log_provenance --strict exit "
         f"{ex['upstream']['log_provenance_strict']['exit_code']}; strict log checks "
         f"{'passed' if not ex['strict']['experimental_log'] else ex['strict']['experimental_log']}")
    # 6. tables + figure
    figs = [f for f in snap.figures if f.status == "rendered"]
    step("6 tables/figure", bool(snap.tables) and bool(figs),
         f"{len(snap.tables)} tables (csv/md/tex + cell maps), {len(figs)} figure(s) rendered by recorded scripts")
    # 7. handoff
    task = study.task(ex["task"])
    step("7 handoff", task.status == "awaiting_agent",
         f"prepared {task.id} ({task.kind}) -> {task.status}; execute it in a Claude Code session following "
         f".researchorchestra/tasks/{task.id}/TASK.md, then `ro task complete {task.id}`")
    # 8. review finding -> proposal (scripted demo inputs, labeled)
    fpath = path / "reviews" / "incoming" / "demo-findings.yaml"
    atomic_write_text(fpath, "# Scripted demonstration finding (not produced by a review pass)\n" + dump_yaml(DEMO_FINDINGS))
    fs = import_findings(study, fpath, review_pass="demo scripted finding (not a real review pass)",
                         reviewer="ro demo script", reviewer_kind="agent", snapshot_id=snap.id)
    ppath = path / "reviews" / "incoming" / "demo-proposal.yaml"
    atomic_write_text(ppath, "# Scripted demonstration proposal\n" + dump_yaml(DEMO_PROPOSAL))
    prop = create_proposal(study, ppath)
    step("8 review->proposal", prop.status == "proposed" and len(study.definitions()) == 1,
         f"{[f.id for f in fs]} -> {prop.id} [{prop.status}] (changes scope: needs a researcher decision; "
         "nothing executed)")
    # 9. resume + repeat export / run do not redo or overwrite work
    before = {f.relative_to(path).as_posix(): sha256_file(f) for f in iter_files(path / "manuscript" / ms_id)}
    n_att = len(study.attempts(defn.id))
    rs = resume(study)
    again = execute_experiment(study, defn.id)
    snap2, created2 = freeze(study, [defn.id], title="Synthetic weight-decay demonstration")
    ms2, created_ms2, _ = export(study, snap.id)
    after = {f.relative_to(path).as_posix(): sha256_file(f) for f in iter_files(path / "manuscript" / ms_id)}
    ok9 = (all(r["action"] == "skipped_completed" for r in again) and len(study.attempts(defn.id)) == n_att
           and not created2 and snap2.id == snap.id and not created_ms2 and ms2 == ms_id and before == after)
    step("9 resume/idempotence", ok9, f"resume reconciled {len(rs['reconciled_attempts'])} attempts; re-run: "
         f"{[r['action'] for r in again]}; re-freeze -> {snap2.id} (created={created2}); re-export -> {ms2} "
         f"(created={created_ms2}); manuscript files unchanged={before == after}")
    checks = check_demo(path)
    return {"study": str(path), "steps": steps, "checks": checks["checks"],
            "checks_passed": sum(c["ok"] for c in checks["checks"]) + sum(s["ok"] for s in steps),
            "checks_total": len(checks["checks"]) + len(steps), "snapshot": snap.id, "manuscript": ms_id,
            "writing_task": task.id, "note": DEMO_NOTE}


def check_demo(path: Path) -> dict[str, Any]:
    study = Study(path)
    checks: list[dict[str, Any]] = []

    def chk(name: str, ok: bool, detail: Any = None):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    lock = load_lock()
    vj = read_json(study.ro_dir / "vendor" / "paperorchestra" / "VENDOR.json")
    chk("PaperOrchestra skills installed project-locally at the locked commit",
        vj["commit"] == lock["upstreams"]["paperorchestra"]["commit"]
        and (path / ".claude/skills/paper-orchestra/SKILL.md").exists() and (path / ".claude/skills/shared").is_dir())
    from researchorchestra.scaffold import AGENTS, SKILLS

    chk(f"{len(SKILLS)} ResearchOrchestra skills and {len(AGENTS)} roles present",
        len(list((path / ".claude/skills").glob("research-*/SKILL.md"))) == len(SKILLS)
        and len(list((path / ".claude/agents").glob("*.md"))) == len(AGENTS))
    defn = study.definition("exp-001")
    atts = study.attempts("exp-001")
    chk("six fresh CPU attempts succeeded with full provenance",
        len(atts) == 6 and all(a.status == "succeeded" and a.provenance.category == "fresh_execution"
                               and a.provenance.data_nature == "synthetic" and a.argv and a.cwd and a.code
                               and a.code.source_digest and a.dataset and a.dataset.manifest_digest
                               and a.exit_code == 0 and a.outputs and a.environment and a.device for a in atts))
    recs = [r for a in atts for r in study.metric_records(a)]
    chk("metric records keep units, split, aggregation, n and bootstrap CI method",
        len(recs) == 18 and all(r.units and r.split and r.aggregation and r.n_units for r in recs)
        and all(r.uncertainty and "bootstrap" in r.uncertainty.method for r in recs if r.metric == "test_mse"))
    snaps = study.snapshots()
    snap = snaps[0]
    chk("exactly one snapshot, verifying, read-only files",
        len(snaps) == 1 and verify_snapshot(study, snap.id)["ok"]
        and not (study.snapshot_dir(snap.id) / "snapshot.json").stat().st_mode & 0o222)
    sdir = study.snapshot_dir(snap.id)
    with open(sdir / "tables" / "exp-001_main.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    md = (sdir / "tables" / "exp-001_main.md").read_text()
    spec = {m.name: m for m in defn.metrics}
    shown = all(round_display(float(r["test_mse_mean"]), spec["test_mse"].display_decimals) in md for r in rows)
    chk("rendered table values equal raw CSV values under the rounding policy", shown and len(rows) == 2)
    fig = [f for f in snap.figures if f.image]
    chk("figure rendered from recorded data by a stored script",
        bool(fig) and (sdir / fig[0].image).exists() and (sdir / fig[0].script).exists())
    ms_dirs = sorted(study.p("manuscript").glob("ms-*"))
    chk("exactly one manuscript export", len(ms_dirs) == 1)
    ms = ms_dirs[0]
    em = read_json(ms / "ro" / "export_manifest.json")
    rep = read_json(ms / "ro" / "validation_report.json")
    log = (ms / "workspace" / "inputs" / "experimental_log.md").read_text()
    chk("upstream validate_inputs.py passed (exit 0) and is retained", rep["upstream"]["validate_inputs"]["exit_code"] == 0)
    chk("experimental log has the exact numbered sections in order",
        all(h in log for h in LOG_HEADINGS) and log.index(LOG_HEADINGS[0]) < log.index(LOG_HEADINGS[1])
        < log.index(LOG_HEADINGS[2]))
    cm = read_json(ms / "ro" / "cell_map.json")
    chk("every exported numeric cell maps to a record and original artifact",
        bool(cm) and all(c["snapshot_sources"] for c in cm)
        and all(c["original_sources"] for c in cm if c["record"]))
    chk("export manifest names snapshot and PaperOrchestra revision",
        em["snapshot_id"] == snap.id and em["paperorchestra"]["commit"] == vj["commit"])
    wt = [t for t in study.tasks() if t.kind == "paperorchestra.write"]
    final_exists = (ms / "workspace" / "final" / "paper.tex").exists()
    chk("writing handoff state is honest (awaiting_agent without a draft, or validated completion)",
        len(wt) == 1 and ((wt[0].status == "awaiting_agent" and not final_exists)
                          or (wt[0].status == "completed" and final_exists)),
        wt[0].status if wt else None)
    props = study.proposals()
    chk("proposal recorded and unexecuted", len(props) == 1 and props[0].status == "proposed"
        and props[0].resulting_experiment_id is None and len(study.definitions()) == 1)
    return {"study": str(path), "checks": checks}
