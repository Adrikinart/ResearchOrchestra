"""NanoResearch adapter: compatibility inspection, read-only import with explicit provenance,
and agent task packets for Claude-mediated NanoResearch stages.

Verified against NanoResearch commit ``584fd06f295bda51712311794e63ee7b7a68f930``:

* Manifests come in two dialects: the Python pipeline (``schema_version "1.1"``, UPPERCASE stage
  keys, artifact objects; ``nanoresearch/schemas/manifest.py``) and the Claude command dialect
  (lowercase stage keys, artifact path strings; ``.claude/commands/research.md``, ``status.md``).
* Blueprints are the pydantic ``ExperimentBlueprint`` (``schemas/experiment.py``) or the command
  shape (``.claude/commands/planning.md``). Raw measurements live in ``<code dir>/results/``:
  ``metrics.json`` (``ExperimentResults``) and optionally ``run_manifest.json``.
* ``skills/nanoresearch-*/SKILL.md`` name ``papers/experiment_blueprint.json`` while the code and
  commands use ``plans/experiment_blueprint.json``; the latter is imported.

NanoResearch code is never imported or executed (its ``Workspace.manifest`` rewrites manifests on
load); every file is parsed here and the source workspace is never written. Analysis outputs are
narrative and are never converted into measurements. Shapes that are not recognized make the
import fail with :class:`IncompatibleUpstreamError` instead of guessing.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from researchorchestra import __version__
from researchorchestra.errors import IncompatibleUpstreamError, ROError
from researchorchestra.project import Study
from researchorchestra.research import add_hypothesis, add_question
from researchorchestra.runs import combine, fingerprint_parts, run_item_id, run_key
from researchorchestra.schemas.records import (
    AgentTask,
    ArtifactReference,
    AttemptProvenance,
    CommandSpec,
    Comparison,
    Condition,
    DatasetManifest,
    DatasetSpec,
    ExperimentDefinition,
    FailureInfo,
    MetricRecord,
    MetricSpec,
    ProtocolRef,
    RunAttempt,
    SourceLocation,
    SplitPolicy,
    TaskInstruction,
    TaskOutput,
    Uncertainty,
)
from researchorchestra.state import StageItem
from researchorchestra.tasks import create_task, register_validator
from researchorchestra.util import (
    atomic_write_json,
    atomic_write_text,
    digest_obj,
    is_finite_number,
    iter_files,
    make_read_only,
    read_json,
    sha256_file,
    utcnow,
)

NR_REVISION = "584fd06f295bda51712311794e63ee7b7a68f930"
UNKNOWN = "unknown (not recorded upstream)"
STAGES = ["ideation", "planning", "setup", "coding", "execution", "analysis", "figure_gen", "writing", "review"]
STAGE_STATUSES = {"pending", "running", "completed", "failed"}
RUN_OK = {"success", "completed", "ok"}  # upstream also counts "partial" as complete; imported as "unknown"
RUN_FAILED = {"failed", "failure", "error", "crashed", "timeout", "timed_out", "oom", "killed"}
STD_METHOD = "reported by NanoResearch output; computation method not recorded"
GAPS = ["argv (command not recorded)", "cwd", "start/end timestamps", "exit code", "code revision", "seed",
        "dataset identity (files and hashes)", "environment (python, packages)", "device", "evaluation split",
        "metric units", "metric aggregation and unit of analysis", "logs"]
VENDOR_CMDS = ".researchorchestra/vendor/nanoresearch/reference/.claude/commands"
POLICY = ".researchorchestra/reference/scientific-policy.md"
ARTIFACTS = {  # workspace-relative path -> kind (paths verified in the pinned code / command files)
    "manifest.json": "manifest", "papers/ideation_output.json": "ideation",
    "plans/experiment_blueprint.json": "blueprint", "plans/survey_blueprint.json": "survey_blueprint",
    "plans/setup_output.json": "setup", "plans/coding_output.json": "coding",
    "plans/execution_output.json": "execution", "plans/analysis_output.json": "analysis",
    "drafts/figure_output.json": "figure", "drafts/review_output.json": "review",
    "logs/experiment_output.json": "experiment_log",
}
RESULT_KINDS = {"metrics.json": "metrics", "run_manifest.json": "run_manifest", "final_metrics.json": "final_metrics"}
OUTPUT_RELS = ("plans/execution_output.json", "logs/experiment_output.json")
# stage -> (pinned command file, expected workspace output, required workspace inputs, stage-specific focus)
STAGE_TASKS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "ideation": ("ideation.md", "papers/ideation_output.json", (),
                 "Literature search via WebSearch/WebFetch only; record only papers actually found."),
    "planning": ("planning.md", "plans/experiment_blueprint.json", ("papers/ideation_output.json",),
                 "Verify dataset availability by search only; download nothing."),
    "coding": ("experiment.md", "plans/coding_output.json",
               ("papers/ideation_output.json", "plans/experiment_blueprint.json"),
               "Phase 2 (Coding) ONLY: write the experiment code and plans/coding_output.json. Phase 1 (venv "
               "creation, pip install, dataset downloads) and Phase 3 (execution, SLURM submission) are NOT part "
               "of this task; experiments are executed by ResearchOrchestra via `ro run`."),
    "analysis": ("analysis.md", "plans/analysis_output.json",
                 ("plans/experiment_blueprint.json", "plans/execution_output.json"),
                 "Every number must come from the imported execution artifacts listed as inputs; the output is "
                 "narrative/interpretation and is never imported as measurements."),
}

# ------------------------------------------------------------------ shapes


def _lod(x: Any, *keys: str) -> bool:
    """True for a list of dicts that all carry ``keys``."""
    return isinstance(x, list) and all(isinstance(e, dict) and all(k in e for k in keys) for e in x)


def _stage_keys(d: dict, case: Callable[[str], bool]) -> bool:
    st = d.get("stages")
    return isinstance(st, dict) and all(isinstance(k, str) and case(k) for k in st)


def _py_idea(d: dict) -> bool:
    return (isinstance(d.get("topic"), str) and "gaps" in d and _lod(d.get("hypotheses", []), "hypothesis_id", "statement")
            and isinstance(d.get("selected_hypothesis", ""), str))


def _cmd_idea(d: dict) -> bool:
    hyps = d.get("hypotheses", [])
    return (isinstance(d.get("topic"), str) and "gaps" not in d and _lod(hyps, "id")
            and all(h.get("title") or h.get("description") for h in hyps)
            and isinstance(d.get("selected_hypothesis", {}), dict) and (bool(hyps) or "gap_analysis" in d))


def _py_bp(d: dict) -> bool:
    return (isinstance(d.get("title"), str) and "hypothesis_ref" in d and isinstance(d.get("proposed_method", {}), dict)
            and all(_lod(d.get(k, []), n) for k, n in (("datasets", "name"), ("baselines", "name"), ("metrics", "name"),
                                                       ("ablation_groups", "group_name"), ("experiment_matrix", "run_id")))
            and all(_lod(g.get("variants", [])) for g in d.get("ablation_groups", [])))


def _cmd_bp(d: dict) -> bool:
    m = d.get("metrics")
    return (isinstance(d.get("hypothesis"), dict) and isinstance(d.get("proposed_method"), dict) and isinstance(m, dict)
            and _lod(m.get("primary", []), "name") and _lod(m.get("secondary", []), "name")
            and all(_lod(d.get(k, []), "name") for k in ("baselines", "ablations", "datasets")))


def _results_ok(d: dict) -> bool:
    return (bool({"main_results", "ablation_results", "training_log"} & set(d))
            and _lod(d.get("main_results", []), "method_name", "metrics")
            and _lod(d.get("ablation_results", []), "variant_name", "metrics")
            and all(_lod(e["metrics"], "metric_name") for k in ("main_results", "ablation_results") for e in d.get(k, []))
            and isinstance(d.get("training_log", []), list))


_ANY = (set(), set(), lambda d: True)
_MAN_USED = {"schema_version", "session_id", "topic", "pipeline_mode", "paper_mode", "current_stage", "stages", "artifacts"}
# kind -> [(shape name, schema keys, interpreted keys, predicate)]
SHAPES: dict[str, list[tuple[str, set[str], set[str], Callable[[dict], bool]]]] = {
    "manifest": [
        ("manifest:python_v1.1", _MAN_USED | {"config_snapshot", "created_at", "updated_at"}, _MAN_USED,
         lambda d: d.get("schema_version") == "1.1" and _stage_keys(d, str.isupper)),
        ("manifest:claude_command", _MAN_USED - {"schema_version", "pipeline_mode"} | {"created_at"}, _MAN_USED,
         lambda d: "schema_version" not in d and _stage_keys(d, str.islower))],
    "ideation": [
        ("ideation:python_pydantic", {"topic", "search_queries", "papers", "survey_summary", "gaps", "hypotheses",
                                      "selected_hypothesis", "rationale", "evidence", "reference_repos", "must_cites",
                                      "must_cite_matches", "theme_clusters", "key_challenges", "future_directions"},
         {"topic", "hypotheses", "selected_hypothesis", "rationale"}, _py_idea),
        ("ideation:claude_command", {"topic", "search_queries", "papers", "survey_summary", "gap_analysis",
                                     "hypotheses", "selected_hypothesis"},
         {"topic", "hypotheses", "selected_hypothesis"}, _cmd_idea),
        ("ideation:survey", {"topic", "paper_mode", "search_queries", "papers", "theme_clusters", "key_challenges",
                             "future_directions"}, {"topic"},
         lambda d: isinstance(d.get("topic"), str) and bool(d.get("theme_clusters")) and not d.get("hypotheses"))],
    "blueprint": [
        ("blueprint:python_pydantic", {"title", "hypothesis_ref", "datasets", "baselines", "proposed_method", "metrics",
                                       "ablation_groups", "compute_requirements", "evidence_summary",
                                       "data_provenance_note", "experiment_matrix", "required_artifacts",
                                       "minimum_success_criteria"},
         {"title", "hypothesis_ref", "datasets", "baselines", "proposed_method", "metrics", "ablation_groups",
          "compute_requirements", "experiment_matrix"}, _py_bp),
        ("blueprint:claude_command", {"hypothesis", "datasets", "baselines", "proposed_method", "metrics", "ablations",
                                      "resources"},
         {"hypothesis", "datasets", "baselines", "proposed_method", "metrics", "ablations", "resources"}, _cmd_bp)],
    "execution": [
        ("execution:python_pipeline", {"job_id", "execution_backend", "runtime_env", "remediation_ledger", "final_status",
                                       "code_dir", "debug_rounds", "execution_status", "quick_eval_status",
                                       "experiment_status", "result_contract", "experiment_results"},
         {"experiment_status", "code_dir"}, lambda d: "experiment_status" in d or "final_status" in d),
        ("execution:free_form", set(), set(), lambda d: True)],
    "coding": [("coding:python_pipeline", {"code_plan", "generated_files", "code_dir", "slurm_script", "train_command"},
                {"code_dir"}, lambda d: "code_dir" in d), ("coding:free_form", *_ANY)],
    "analysis": [
        ("analysis:python_pipeline", {"analysis", "computational_analysis", "figures", "execution_output",
                                      "experiment_summary", "experiment_summary_path"}, set(),
         lambda d: "analysis" in d and ("experiment_summary" in d or "computational_analysis" in d)),
        ("analysis:claude_command", {"comparison_matrix", "ablation_results", "key_findings", "limitations", "tables"},
         {"key_findings", "limitations"}, lambda d: "key_findings" in d or "comparison_matrix" in d)],
    "experiment_log": [("experiment_log:python_pipeline", {"experiment_status", "experiment_results"},
                        {"experiment_status"}, lambda d: True)],
    "metrics": [("results:experiment_results", {"main_results", "ablation_results", "training_log"},
                 {"main_results", "ablation_results"}, _results_ok)],
    "run_manifest": [("run_manifest:runs_object", {"runs"}, {"runs"}, lambda d: _lod(d.get("runs"), "run_id"))],
}


def _classify(kind: str, data: Any) -> dict[str, Any]:
    """Recognize the shape of one parsed upstream file (never guesses)."""
    found = sorted(data) if isinstance(data, dict) else []
    if kind == "run_manifest" and _lod(data, "run_id"):
        return {"shape": "run_manifest:list", "found_keys": [], "missing_fields": [], "unknown_fields": []}
    if kind not in SHAPES:  # preserved byte-identically, never interpreted: any JSON value is acceptable
        return {"shape": "json:uninterpreted", "found_keys": found, "missing_fields": [], "unknown_fields": found}
    shapes = SHAPES[kind]
    if isinstance(data, dict):
        for name, schema, used, pred in shapes:
            try:
                ok = pred(data)
            except (AttributeError, TypeError, KeyError):
                ok = False
            if ok:
                return {"shape": name, "found_keys": found, "missing_fields": sorted(schema - set(data)),
                        "unknown_fields": sorted(set(data) - used)}
    return {"shape": "unrecognized", "found_keys": found, "found_type": type(data).__name__,
            "expected": {n: sorted(s) or ["<any JSON object>"] for n, s, _u, _p in shapes}}


def _shape_problem(where: str, kind: str, c: dict[str, Any]) -> str:
    exp = "; ".join(f"{n} (keys: {', '.join(k)})" for n, k in c["expected"].items())
    return (f"{where}: unrecognized {kind} shape; expected one of {exp}; found {c['found_type']} with keys "
            f"{c['found_keys']}. Supported NanoResearch revision {NR_REVISION}.")


# ------------------------------------------------------------------ inspection


def _inside(ws: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(ws)
        return True
    except ValueError:
        return False


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._")[:80] or "session"


def _inspect_file(ws: Path, rel: str, kind: str, rep: dict) -> tuple[dict[str, Any], Any]:
    p = ws / rel
    if not p.is_file():
        return {"present": False, "kind": kind}, None
    if p.is_symlink() or not _inside(ws, p):
        rep["problems"].append(f"{rel} is a symlink or resolves outside the workspace; refusing to read it")
        return {"present": False, "kind": kind, "refused": "symlink"}, None
    raw = p.read_bytes()
    entry: dict[str, Any] = {"present": True, "kind": kind, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        entry["shape"] = "invalid_json"
        rep["problems"].append(f"{rel}: not valid JSON ({exc}); supported NanoResearch revision {NR_REVISION}")
        return entry, None
    entry.update(_classify(kind, data))
    if entry["shape"] == "unrecognized":
        rep["problems"].append(_shape_problem(rel, kind, entry))
    return entry, data


def _scan(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Inspect a workspace without writing anything. Returns (report, parsed data by relative path)."""
    ws = Path(path).expanduser().resolve()
    rep: dict[str, Any] = {
        "workspace": str(ws), "supported_revision": NR_REVISION, "dialect": None, "session_id": None, "topic": None,
        "paper_mode": None, "pipeline_mode": None, "current_stage": None, "stages": [], "skipped_stages": [],
        "artifacts": {}, "listed_artifacts": [], "results_dir": None, "results_files": {},
        "execution_status": "not_recorded", "experiment_status": None, "compatible": False, "problems": [],
        "notes": ["skills/nanoresearch-*/SKILL.md name papers/experiment_blueprint.json, but the pinned code and "
                  "commands use plans/experiment_blueprint.json; only the latter is read"]}
    datas: dict[str, Any] = {}
    if not (ws / "manifest.json").is_file():
        rep["problems"].append(f"{ws}/manifest.json not found: not a NanoResearch workspace (pass the session directory)")
        return rep, datas
    for rel, kind in ARTIFACTS.items():
        rep["artifacts"][rel], data = _inspect_file(ws, rel, kind, rep)
        if data is not None:
            datas[rel] = data
    man, ment = datas.get("manifest.json"), rep["artifacts"]["manifest.json"]
    if man is None or ment.get("shape") == "unrecognized":
        return rep, datas
    rep["dialect"] = "python_pipeline" if ment["shape"] == "manifest:python_v1.1" else "claude_command"
    rep["session_id"] = str(man.get("session_id") or "") or None
    if not rep["session_id"]:
        rep["notes"].append("manifest.json has no session_id; the workspace directory name labels the import")
    for k in ("topic", "paper_mode", "pipeline_mode"):
        rep[k] = man.get(k)
    rep["current_stage"] = str(man.get("current_stage") or "").lower() or None
    stages: dict[str, dict] = {}
    for key, rec in man["stages"].items():
        if not isinstance(rec, dict) or rec.get("status") not in STAGE_STATUSES:
            rep["problems"].append(f"manifest.json: stage {key!r} has no valid status (expected one of "
                                   f"{sorted(STAGE_STATUSES)}); found {str(rec)[:120]}")
            continue
        info = {"stage": key.lower(), "upstream_key": key, "status": rec["status"],
                "started_at": rec.get("started_at"), "completed_at": rec.get("completed_at")}
        if key.lower() in STAGES:
            stages[key.lower()] = info
        else:
            rep["skipped_stages"].append(info)
    rep["stages"] = [stages[s] for s in STAGES if s in stages]
    ex = stages.get("execution") or next((s for s in rep["skipped_stages"] if s["stage"] == "experiment"), None)
    if ex is not None:
        rep["execution_status"] = ex["status"]
        if ex["stage"] == "experiment":
            rep["notes"].append("no execution stage; the standard pipeline's EXPERIMENT stage status is used")
    for rel in OUTPUT_RELS:
        d = datas.get(rel)
        if isinstance(d, dict) and d.get("experiment_status") is not None and rep["experiment_status"] is None:
            rep["experiment_status"] = str(d["experiment_status"])
    for a in man.get("artifacts") if isinstance(man.get("artifacts"), list) else []:
        rel = a.get("path") if isinstance(a, dict) else a
        if not isinstance(rel, str):
            continue
        p = Path(rel) if Path(rel).is_absolute() else ws / rel
        ok = p.is_file() and _inside(ws, p)
        rep["listed_artifacts"].append({"path": rel, "present": ok})
        if ok and isinstance(a, dict) and a.get("checksum") and \
                hashlib.md5(p.read_bytes(), usedforsecurity=False).hexdigest() != a["checksum"]:
            rep["notes"].append(f"{rel}: md5 differs from the checksum registered in manifest.json (file changed later)")
    _scan_results(ws, rep, datas)
    if str(rep["paper_mode"] or "").startswith("survey"):
        rep["notes"].append("survey paper mode: no experiment blueprint or measurements are expected")
    rep["compatible"] = not rep["problems"]
    return rep, datas


def _scan_results(ws: Path, rep: dict, datas: dict) -> None:
    cands = []
    for rel in ("plans/execution_output.json", "plans/coding_output.json"):
        cd = datas.get(rel, {}).get("code_dir") if isinstance(datas.get(rel), dict) else None
        if isinstance(cd, str) and cd:
            p = Path(cd) if Path(cd).is_absolute() else ws / cd
            if _inside(ws, p):
                cands.append(p / "results")
            else:
                rep["notes"].append(f"{rel} records code_dir {cd!r} outside this workspace (moved or copied "
                                    "workspace); falling back to code/results or experiment/results")
    found: list[Path] = []
    for c in [*cands, ws / "code" / "results", ws / "experiment" / "results"]:
        if c.is_dir() and _inside(ws, c) and c.resolve() not in found:
            found.append(c.resolve())
    if not found:
        rep["notes"].append("no results directory (code/results or experiment/results); no measurements to import")
        return
    rdir = found[0]
    rep["results_dir"] = rdir.relative_to(ws).as_posix()
    if len(found) > 1:
        rep["notes"].append(f"several results directories exist; only {rep['results_dir']} is imported")
    for f in iter_files(rdir):
        rel = f.relative_to(ws).as_posix()
        kind = RESULT_KINDS.get(f.name) if f.parent == rdir else None
        if f.is_symlink():
            rep["notes"].append(f"{rel} is a symlink; not imported")
        elif kind:
            rep["results_files"][rel], data = _inspect_file(ws, rel, kind, rep)
            if data is not None:
                datas[rel] = data
        else:
            rep["results_files"][rel] = {"present": True, "kind": "raw_result_file", "sha256": sha256_file(f),
                                         "bytes": f.stat().st_size, "shape": "raw (preserved, not parsed)"}
    if not any(e["kind"] == "metrics" for e in rep["results_files"].values()):
        rep["notes"].append(f"{rep['results_dir']}/metrics.json missing: no measurements will be imported")


def inspect_workspace(path: Path) -> dict[str, Any]:
    """Report dialect, stages, artifact shapes, results location and compatibility. Never writes."""
    return _scan(path)[0]


# ------------------------------------------------------------------ blueprint + results normalization


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _plan(rep: dict, datas: dict) -> dict[str, Any] | None:
    """Normalize blueprint (either dialect) and results into conditions, metric specs and values."""
    bp_rel = "plans/experiment_blueprint.json"
    bp, shape = datas.get(bp_rel), rep["artifacts"][bp_rel].get("shape")
    res_rel = next((r for r, e in rep["results_files"].items() if e["kind"] == "metrics"), None)
    res = datas.get(res_rel) if res_rel else None
    if bp is None and res is None:
        return None
    conds: list[dict[str, Any]] = []
    taken: set[str] = set()
    warns: list[str] = []

    def add(name: Any, role: str, desc: Any, *aliases: str) -> dict[str, Any]:
        base = re.sub(r"[^a-z0-9_-]+", "-", str(name).lower()).strip("-_")[:40] or "condition"
        cid, n = base, 2
        while cid in taken:
            cid, n = f"{base}-{n}", n + 1
        taken.add(cid)
        c = {"id": cid, "label": str(name), "role": role, "description": str(desc or ""),
             "aliases": {a for a in (_norm(name), _norm(cid), *map(_norm, aliases)) if a}}
        conds.append(c)
        return c

    def match(name: Any) -> dict[str, Any] | None:
        return next((c for c in conds if _norm(name) and _norm(name) in c["aliases"]), None)

    bp_metrics: list[dict[str, Any]] = []
    datasets: list[dict[str, Any]] = []
    proposed = title = hyp_ref = compute = None
    if shape == "blueprint:python_pydantic":
        pm = bp.get("proposed_method") or {}
        proposed = add(pm.get("name") or "proposed method", "treatment", pm.get("description"), "proposed")
        for b in bp.get("baselines", []):
            add(b["name"], "baseline", b.get("description"))
        for g in bp.get("ablation_groups", []):
            for i, v in enumerate(g.get("variants") or [None]):
                v = v or {}
                add(v.get("name") or v.get("variant_name") or (f"{g['group_name']} {i + 1}" if v else g["group_name"]),
                    "ablation", v.get("description") or g.get("description"))
        for r in bp.get("experiment_matrix", []):  # alias run ids only to a role-compatible condition
            want = {"proposed": "treatment", "baseline": "baseline", "ablation": "ablation"}.get(str(r.get("role")).lower())
            tgt = next((c for c in conds if c["role"] == want and _norm(r.get("method", "")) in c["aliases"]), None)
            if tgt or want == "treatment":
                (tgt or proposed)["aliases"].add(_norm(r["run_id"]))
        for m in bp.get("metrics", []):
            hib = m.get("higher_is_better")
            bp_metrics.append({"name": str(m["name"]), "definition": str(m.get("description") or ""),
                               "direction": ("maximize" if hib else "minimize") if isinstance(hib, bool) else "unknown",
                               "primary": bool(m.get("primary"))})
        datasets = [{"name": d["name"], "description": d.get("description", ""), "source": d.get("source_url", ""),
                     "size": d.get("size_info", "")} for d in bp.get("datasets", [])]
        title, hyp_ref, compute = bp.get("title"), bp.get("hypothesis_ref"), bp.get("compute_requirements")
    elif shape == "blueprint:claude_command":
        pm = bp["proposed_method"]
        proposed = add(pm.get("name") or "proposed method", "treatment", pm.get("description"), "proposed")
        for b in bp.get("baselines", []):
            add(b["name"], "baseline", b.get("description"))
        for a in bp.get("ablations", []):
            add(a["name"], "ablation", a.get("description"))
        bp_metrics = [{"name": str(x["name"]), "definition": str(x.get("definition") or ""), "direction": "unknown",
                       "primary": prim} for prim, key in ((True, "primary"), (False, "secondary"))
                      for x in bp["metrics"].get(key, [])]
        datasets = [{"name": d["name"], "description": "", "source": d.get("source", ""), "size": d.get("size", ""),
                     "splits": d.get("splits")} for d in bp.get("datasets", [])]
        h = bp["hypothesis"]
        title, hyp_ref, compute = h.get("title"), h.get("id"), bp.get("resources")
    # ---- results
    main = res.get("main_results", []) if res else []
    multi = len({str(e.get("dataset") or "") for e in main}) > 1
    specs: dict[str, dict[str, Any]] = {}
    used_bp: set[str] = set()
    values: dict[str, dict[str, tuple[str, dict]]] = {}

    def spec_for(mname: str, ds: str) -> str:
        idx = next((i for i, m in enumerate(bp_metrics) if _norm(m["name"]) == _norm(mname)), None)
        base = bp_metrics[idx] if idx is not None else None
        stem = base["name"] if base else str(mname)
        name = f"{stem} [{ds or 'dataset not recorded'}]" if multi else stem
        if base:
            used_bp.add(base["name"])
        specs.setdefault(name, {"definition": "", "direction": "unknown", "primary": False, **(base or {}),
                                "name": name, "rank": idx if idx is not None else len(bp_metrics) + len(specs)})
        return name

    for key, name_key in (("main_results", "method_name"), ("ablation_results", "variant_name")):
        for i, e in enumerate(res.get(key, []) if res else []):
            c = match(e[name_key])
            if c is None and e.get("is_proposed") and proposed is not None:
                c = proposed
                warns.append(f"result {e[name_key]!r} mapped to the proposed method by its is_proposed flag")
            if c is None:
                role = "ablation" if key == "ablation_results" else ("treatment" if e.get("is_proposed") else "baseline")
                c = add(e[name_key], role, "present in results/metrics.json but not declared in the blueprint")
                warns.append(f"result {e[name_key]!r} is not in the blueprint; added as condition {c['id']} ({role})")
            for j, me in enumerate(e["metrics"]):
                sname = spec_for(me["metric_name"], str(e.get("dataset") or ""))
                if sname in values.setdefault(c["id"], {}):
                    warns.append(f"duplicate value for {c['id']}/{sname} at /{key}/{i}/metrics/{j}; first one kept")
                    continue
                values[c["id"]][sname] = (f"/{key}/{i}/metrics/{j}", me)
    for i, m in enumerate(bp_metrics):
        if m["name"] not in used_bp:
            specs.setdefault(m["name"], {**m, "rank": i})
    metrics = sorted(specs.values(), key=lambda m: m["rank"])  # blueprint order first
    for m in metrics:
        m["definition"] = m["definition"] or f"'{m['name']}' as reported by NanoResearch (definition {UNKNOWN})"
    if not conds or not metrics:
        raise IncompatibleUpstreamError(
            f"{bp_rel}/{res_rel}: no conditions or no metrics can be derived (found {len(conds)} conditions, "
            f"{len(metrics)} metrics); expected a proposed method/baselines and metrics. Supported NanoResearch "
            f"revision {NR_REVISION}.")
    return {"title": title or f"NanoResearch experiment ({rep['session_id']})", "hyp_ref": hyp_ref, "conds": conds,
            "metrics": metrics, "datasets": datasets, "compute": compute, "values": values, "results_rel": res_rel,
            "shape": shape, "warnings": warns}


def _attempt_status(runs: list[dict], rep: dict, has_values: bool) -> tuple[str, str]:
    """(attempt status, basis) for one imported condition; never infers success without a recorded basis."""
    if runs:
        sts = {str(r.get("status") or "").lower() for r in runs}
        if sts <= RUN_OK:
            return "succeeded", f"run_manifest status {sorted(sts)}"
        if sts <= RUN_FAILED:
            return "failed", f"run_manifest status {sorted(sts)}"
        return "unknown", f"run_manifest statuses {sorted(sts)} (partial, mixed or unrecognized)"
    es = str(rep["experiment_status"] or "").lower()
    if es == "success" and has_values:
        return "succeeded", "execution output experiment_status 'success' (no per-run status recorded)"
    if es == "failed" or (not es and rep["execution_status"] == "failed"):
        return "failed", f"upstream experiment_status {es!r} / execution stage {rep['execution_status']!r}"
    if not es and rep["execution_status"] == "completed" and has_values:
        return "succeeded", ("inferred: manifest execution stage 'completed' and values present in results/metrics.json "
                             "(no per-run status recorded upstream)")
    return "unknown", (f"no per-run status; experiment_status {es or 'not recorded'!r}, execution stage "
                       f"{rep['execution_status']!r}, values {'present' if has_values else 'absent'}")


# ------------------------------------------------------------------ import


def import_workspace(study: Study, path: Path) -> dict[str, Any]:
    """Import a NanoResearch workspace into ``study`` (idempotent; the source is never modified)."""
    rep, datas = _scan(path)
    if not rep["compatible"]:
        raise IncompatibleUpstreamError(
            f"NanoResearch workspace {rep['workspace']} cannot be imported:\n  - " + "\n  - ".join(rep["problems"]),
            hint=f"supported NanoResearch revision {NR_REVISION}; inspect the workspace for details and convert or "
                 "re-run the stage that produced the unrecognized file", details={"inspection": rep})
    ws = Path(rep["workspace"])
    files = {rel: e for rel, e in {**rep["artifacts"], **rep["results_files"]}.items() if e["present"]}
    digest = digest_obj(sorted((rel, e["sha256"]) for rel, e in files.items()))
    sid = _safe(rep["session_id"] or ws.name)
    idir = study.ro_dir / "imports" / "nanoresearch" / sid / digest[:12]
    with study.state.lock():
        if (idir / "import_manifest.json").exists():
            old = read_json(idir / "import_manifest.json")
            if old.get("digest") == digest:
                return _with_relabels(study, sid, idir, {**old["report"], "changed": False})
        plan = _plan(rep, datas)  # validates before anything is written
        src = idir / "source"
        for rel, e in files.items():
            dst = src / rel
            if not (dst.is_file() and sha256_file(dst) == e["sha256"]):
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ws / rel, dst)
                if sha256_file(dst) != e["sha256"]:
                    raise ROError(f"{ws / rel} changed while it was being imported", hint="re-run the import")
        make_read_only(src)
        report = _create_records(study, rep, datas, plan, idir, digest, sid)
        report["preserved_dir"] = study.rel(src)
        manifest = {"schema": "researchorchestra.nanoresearch_import/1", "digest": digest,
                    "digest_scope": "sha256 over sorted (workspace-relative path, sha256) pairs of copied files",
                    "import_id": report["import_id"], "session_id": rep["session_id"], "source_workspace": str(ws),
                    "dialect": rep["dialect"], "nanoresearch_revision_assumed": NR_REVISION,
                    "researchorchestra_version": __version__, "imported_at": utcnow(),
                    "files": {rel: {"sha256": e["sha256"], "bytes": e["bytes"], "shape": e.get("shape")}
                              for rel, e in files.items()},
                    "inspection": rep, "report": report}
        atomic_write_json(idir / "import_manifest.json", manifest)
    return _with_relabels(study, sid, idir, {**report, "changed": True})


def _with_relabels(study: Study, sid: str, idir: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Imports made before 2026-12-02 labelled every candidate hypothesis confirmatory/active. Relabel the
    candidates that were neither selected upstream nor used by an experiment definition, and append the
    correction to the import manifest (the provenance record of this import)."""
    used = {d.hypothesis_id for d in study.definitions()}
    fixed = []
    for h in study.hypotheses():
        o = h.origin
        if (o.get("kind") == "nanoresearch_import" and _safe(str(o.get("session_id") or "")) == sid
                and not o.get("selected") and h.id not in used
                and h.analysis_kind == "confirmatory" and h.status == "active"):
            with study.state.lock():
                h.analysis_kind, h.status = "exploratory", "draft"
                study.save_yaml(study.p("research") / "hypotheses" / f"{h.id}.yaml", h)
            fixed.append({"id": h.id, "from": "confirmatory/active", "to": "exploratory/draft", "at": utcnow(),
                          "reason": "not selected upstream and not used by an experiment definition"})
    if not fixed:
        return report
    mpath = idir / "import_manifest.json"
    if mpath.exists():
        with study.state.lock():
            man = read_json(mpath)
            man.setdefault("corrections", []).extend(fixed)
            atomic_write_json(mpath, man)
    return {**report, "relabelled": {"hypotheses": fixed}}


def _create_records(study: Study, rep: dict, datas: dict, plan: dict | None, idir: Path, digest: str,
                    sid: str) -> dict[str, Any]:
    files = {**rep["artifacts"], **rep["results_files"]}

    def src_rel(rel: str) -> str:
        return study.rel(idir / "source" / rel)

    origin = {"kind": "nanoresearch_import", "session_id": rep["session_id"], "import_digest": digest,
              "nanoresearch_revision": NR_REVISION}
    out: dict[str, Any] = {"import_id": f"nanoresearch/{sid}/{digest[:12]}", "workspace": rep["workspace"],
                           "session_id": rep["session_id"], "dialect": rep["dialect"],
                           "execution_status": rep["execution_status"], "created": {"question": None, "hypotheses": [],
                           "experiment": None, "attempts": [], "metric_records": 0}, "reused": {"hypotheses": []},
                           "attempt_status": {}, "gaps": [], "warnings": list(plan["warnings"]) if plan else [],
                           "action_required": [], "analysis_narrative": None}
    # ---- question + hypotheses
    idea = datas.get("papers/ideation_output.json")
    ishape = files["papers/ideation_output.json"].get("shape")
    topic = rep["topic"] or (idea or {}).get("topic")
    qid = None
    if topic:
        q = next((q for q in study.questions() if q.text == topic), None)
        if q is None:
            q = add_question(study, str(topic), origin={**origin, "source": src_rel("manifest.json")})
            out["created"]["question"] = q.id
        qid = q.id
    items: list[tuple[str, str, str, list[str], str, dict, bool]] = []
    just = None
    if ishape == "ideation:python_pydantic":
        sel = idea.get("selected_hypothesis")
        items = [(str(h["hypothesis_id"]), str(h["statement"]), str(h.get("novelty_justification") or ""), [],
                  f"/hypotheses/{i}", h, sel == h["hypothesis_id"]) for i, h in enumerate(idea["hypotheses"])]
        just = idea.get("rationale")
    elif ishape == "ideation:claude_command":
        sel, just = (idea.get("selected_hypothesis") or {}).get("id"), (idea.get("selected_hypothesis") or {}).get("justification")
        items = [(str(h["id"]), ": ".join(str(x) for x in (h.get("title"), h.get("description")) if x),
                  str(h.get("rationale") or ""), [str(h["expected_outcome"])] if h.get("expected_outcome") else [],
                  f"/hypotheses/{i}", h, sel == h["id"]) for i, h in enumerate(idea["hypotheses"])]
    hyp_src = {it[0]: "papers/ideation_output.json" for it in items}
    if plan and plan["shape"] == "blueprint:claude_command" and str(plan["hyp_ref"]) not in hyp_src:
        h = datas["plans/experiment_blueprint.json"]["hypothesis"]
        items.append((str(h.get("id")), ": ".join(str(x) for x in (h.get("title"), h.get("description")) if x), "",
                      [], "/hypothesis", h, False))
        hyp_src[str(h.get("id"))] = "plans/experiment_blueprint.json"
    hmap: dict[str, str] = {}
    selected = None
    existing = [h for h in study.hypotheses() if h.origin.get("kind") == "nanoresearch_import"
                and h.origin.get("session_id") == rep["session_id"]]
    plan_ref = str(plan["hyp_ref"]) if plan else None
    for uid, stmt, rationale, preds, ptr, raw, is_sel in items:
        # Only the hypothesis the upstream selected (or the plan tests) is confirmatory; the other candidates
        # stay exploratory drafts until the researcher decides otherwise.
        tested = is_sel or uid == plan_ref
        old = next((h for h in existing if h.origin.get("upstream_id") == uid and h.statement == stmt), None)
        if old is None:
            rel = hyp_src[uid]
            old = add_hypothesis(study, stmt or f"(statement not recorded upstream for {uid})", question_id=qid,
                                 rationale=rationale, predictions=preds, upstream_metadata=raw,
                                 exploratory=not tested, status="active" if tested else "draft", origin={
                                     **origin, "upstream_id": uid, "selected": is_sel,
                                     "selection_justification": just if is_sel else None,
                                     "source": {"path": src_rel(rel), "sha256": files[rel]["sha256"], "pointer": ptr}})
            out["created"]["hypotheses"].append(old.id)
        else:
            out["reused"]["hypotheses"].append(old.id)
        hmap[uid] = old.id
        selected = old.id if is_sel else selected
    # ---- analysis narrative (never measurements)
    an = files["plans/analysis_output.json"]
    if an["present"]:
        a = datas["plans/analysis_output.json"]
        out["analysis_narrative"] = {"path": src_rel("plans/analysis_output.json"), "sha256": an["sha256"],
                                     "shape": an["shape"], "key_findings": [str(x) for x in a.get("key_findings") or []
                                                                            if isinstance(x, str)][:10],
                                     "note": "narrative/interpretation only; its numbers are NOT measurements and "
                                             "were not imported as metric records"}
    if plan is None:
        out["warnings"].append("no experiment blueprint and no results/metrics.json: no experiment imported")
        return out
    hyp_id = hmap.get(str(plan["hyp_ref"])) or selected or next(iter(hmap.values()), None)
    _, defn = _write_definition(study, rep, plan, hyp_id, origin, files, src_rel, out)
    _import_runs(study, rep, datas, plan, defn, idir, files, out)
    return out


def _write_definition(study: Study, rep: dict, plan: dict, hyp_id: str | None, origin: dict, files: dict,
                      src_rel: Callable[[str], str], out: dict) -> tuple[str, ExperimentDefinition]:
    prior = next((d for d in study.definitions() if d.origin.get("kind") == "nanoresearch_import"
                  and d.origin.get("import_digest") == origin["import_digest"]), None)
    if prior is not None:  # resumed import of identical content
        out["created"]["experiment"] = prior.id
        return prior.id, prior
    conds = plan["conds"]
    base = next((c for c in conds if c["role"] == "baseline"), None)
    status = "defined"
    if base is None:
        out["warnings"].append("blueprint declares no baseline: definition marked needs_definition")
        status = "needs_definition"
    if rep["execution_status"] not in ("completed", "running"):
        out["warnings"].append(f"upstream execution status is {rep['execution_status']!r} and no runnable command "
                               "was recorded: definition marked needs_definition")
        status = "needs_definition"
    if not hyp_id:
        out["warnings"].append("no upstream hypothesis could be linked: definition hypothesis_id is 'not-recorded'")
    base = base or conds[0]
    treatments = [c["id"] for c in conds if c is not base]
    bp_rel = "plans/experiment_blueprint.json"
    with study.state.transaction("ro nanoresearch import", f"import experiment from {rep['session_id']}") as st:
        existing = {d.id for d in study.definitions()}
        n = st.counters.get("exp", 0) + 1
        while f"exp-{n:03d}" in existing or study.experiment_dir(f"exp-{n:03d}").exists():
            n += 1
        st.counters["exp"] = n
        exp = f"exp-{n:03d}"
        proto = study.p("research") / "protocols" / f"{exp}-nanoresearch-blueprint.md"
        atomic_write_text(proto, _protocol_md(exp, rep, plan, src_rel(bp_rel) if files[bp_rel]["present"] else None,
                                              files[bp_rel].get("sha256"), files[bp_rel].get("unknown_fields", [])))
        ds_id = f"nanoresearch-{exp}"
        names = [str(d["name"]) for d in plan["datasets"]]
        desc = "; ".join(f"{d['name']}" + (f" ({d['description']})" if d["description"] else "")
                         + (f", source: {d['source']}" if d["source"] else "") for d in plan["datasets"])
        dman = DatasetManifest(
            id=ds_id, nature="unknown", files=[], registered_at=utcnow(),
            description=f"Datasets named by the NanoResearch blueprint; identity not recorded upstream, no files "
                        f"registered: {desc or 'none named'}", identity_fields={"nanoresearch_dataset_names": names},
            hashing_scope="no files recorded upstream; the digest covers only the upstream dataset declaration",
            digest=digest_obj({"files": [], "split": None, "nanoresearch_datasets": plan["datasets"]}))
        study.save_json(study.dataset_manifest_path(ds_id), dman)
        splits = {d["name"]: d["splits"] for d in plan["datasets"] if d.get("splits")}
        defn = ExperimentDefinition(
            id=exp, title=str(plan["title"]), hypothesis_id=hyp_id or "not-recorded", analysis_kind="exploratory",
            protocol=ProtocolRef(id=f"{exp}-nanoresearch-blueprint", version="1", path=study.rel(proto)),
            comparison=Comparison(kind="baseline_vs_variant" if len(treatments) == 1 else "multi_condition",
                                  description="Imported from a NanoResearch blueprint: proposed method and ablations "
                                              f"vs. the first baseline ({base['label']})",
                                  baseline=base["id"], treatments=treatments),
            conditions=[Condition(id=c["id"], label=c["label"], role=c["role"], description=c["description"])
                        for c in conds],
            dataset=DatasetSpec(id=ds_id, manifest=study.rel(study.dataset_manifest_path(ds_id)), split_policy=SplitPolicy(
                method=UNKNOWN, protected_splits=[], selection_split=None, frozen=False,
                notes=f"split policy not recorded upstream; split sizes declared in the blueprint: {splits or 'none'}")),
            command=CommandSpec(argv=["<not recorded: imported from NanoResearch>"]),
            metrics=[MetricSpec(name=m["name"], definition=m["definition"], units=UNKNOWN, direction=m["direction"],
                                split=UNKNOWN, aggregation=UNKNOWN, unit_of_analysis=UNKNOWN, primary=m["primary"],
                                required=False) for m in plan["metrics"]],
            seeds=[None], source_paths=[], status=status,
            origin={**origin, "blueprint_shape": plan["shape"], "blueprint": src_rel(bp_rel) if files[bp_rel]["present"]
                    else None, "results": src_rel(plan["results_rel"]) if plan["results_rel"] else None},
            upstream_link={"tool": "nanoresearch", "session_id": rep["session_id"], "workspace": rep["workspace"],
                           "execution_status": rep["execution_status"]},
            notes="Imported historical NanoResearch experiment (exploratory: no protocol was frozen in "
                  "ResearchOrchestra before execution). Units, split, aggregation, seeds and command were not recorded "
                  "upstream. ResearchOrchestra must not re-execute it.")
        study.experiment_dir(exp).mkdir(parents=True, exist_ok=True)
        study.save_yaml(study.definition_path(exp), defn)
    out["created"].update({"experiment": exp, "protocol": study.rel(proto),
                           "dataset_manifest": study.rel(study.dataset_manifest_path(ds_id))})
    return exp, defn


def _protocol_md(exp: str, rep: dict, plan: dict, bp_copy: str | None, bp_sha: str | None, unknown: list[str]) -> str:
    lines = [f"# {exp}: imported NanoResearch blueprint (derived summary)", "",
             "> Derived document written by ResearchOrchestra from NanoResearch artifacts; it is a summary, not the "
             "original and not a protocol frozen before execution.",
             f"> Byte-identical copy of the blueprint: `{bp_copy or 'none (no blueprint in the workspace)'}`"
             + (f" (sha256 `{bp_sha}`)" if bp_sha else "") + f". NanoResearch revision assumed: `{NR_REVISION}`.", "",
             f"- Session: `{rep['session_id']}`; workspace: `{rep['workspace']}`; dialect: {rep['dialect']}",
             f"- Blueprint shape: {plan['shape'] or 'none'}; title: {plan['title']}",
             f"- Hypothesis reference: {plan['hyp_ref']}; upstream execution status: {rep['execution_status']}", "",
             "## Conditions", ""]
    lines += [f"- `{c['id']}` ({c['role']}): {c['label']}" + (f" — {c['description']}" if c["description"] else "")
              for c in plan["conds"]]
    lines += ["", f"## Metrics (units, split, aggregation and unit of analysis: {UNKNOWN})", ""]
    lines += [f"- `{m['name']}`{' (primary)' if m['primary'] else ''}: {m['definition']}; direction {m['direction']}"
              for m in plan["metrics"]]
    lines += ["", "## Datasets (identity not recorded; no files registered)", ""]
    lines += [f"- {d['name']}: {d['description'] or '-'} (source: {d['source'] or 'not recorded'}; size: "
              f"{d['size'] or 'not recorded'})" for d in plan["datasets"]] or ["- none named"]
    lines += ["", "## Compute requirements stated upstream (not verified)", "", "```json",
              json.dumps(plan["compute"], indent=2, ensure_ascii=False, default=str), "```", "",
              f"Blueprint keys preserved but not interpreted: {', '.join(unknown) or 'none'}.", ""]
    return "\n".join(lines)


def _import_runs(study: Study, rep: dict, datas: dict, plan: dict, defn: ExperimentDefinition, idir: Path,
                 files: dict, out: dict) -> None:
    exp = defn.id
    defn = study.definition(exp)  # fingerprints from the stored definition, protocol and dataset manifest
    rm_rel = next((r for r, e in rep["results_files"].items() if e["kind"] == "run_manifest"), None)
    if rep["execution_status"] == "running" or (plan["results_rel"] is None and rm_rel is None):
        why = ("NanoResearch execution is still running upstream; re-import after it finishes"
               if rep["execution_status"] == "running" else "no raw results found; no run attempts created")
        out["warnings"].append(why)
        with study.state.transaction("ro nanoresearch import", f"record pending runs {exp}") as st:
            for c in defn.conditions:
                st.upsert(StageItem(id=run_item_id(exp, run_key(c.id, None)), kind="run", status="blocked",
                                    detail={"experiment": exp, "reason": why, "imported_from": "nanoresearch"}))
        return
    rm = datas.get(rm_rel) if rm_rel else None
    runs = (rm.get("runs") if isinstance(rm, dict) else rm) or []
    by_cond: dict[str, list[dict]] = {}
    for k, r in enumerate(runs):  # run ids map via condition names/ids and the blueprint's experiment_matrix
        cid = next((c["id"] for c in plan["conds"] if _norm(r["run_id"]) in c["aliases"]), None)
        if cid is None:
            out["warnings"].append(f"run_manifest entry {r['run_id']!r} matches no condition; preserved, not imported")
        else:
            by_cond.setdefault(cid, []).append({**r, "_pointer": f"/runs/{k}" if isinstance(rm, dict) else f"/{k}"})
    outputs = [ArtifactReference(path=study.rel(idir / "source" / rel), sha256=files[rel]["sha256"],
                                 bytes=files[rel]["bytes"], role="preserved NanoResearch artifact",
                                 note=f"byte-identical copy of NanoResearch workspace file {rel}")
               for rel in [plan["results_rel"], rm_rel, *[r for r in rep["results_files"]
                                                          if r.endswith("/final_metrics.json")], *OUTPUT_RELS]
               if rel and files.get(rel, {}).get("present")]
    res_rel = plan["results_rel"]
    res_path, res_sha = (study.rel(idir / "source" / res_rel), files[res_rel]["sha256"]) if res_rel else (None, None)
    recovered = (datas.get(res_rel) or {}).get("_nanoresearch_meta", {}) if res_rel else {}
    notes = [f"metrics were recovered by NanoResearch from {recovered.get('recovered_from')!r}, not written by the "
             "experiment"] if isinstance(recovered, dict) and recovered.get("recovered_from") else []
    out["gaps"] = list(GAPS)
    out["warnings"] += notes
    items = []
    for c in defn.conditions:
        rk, aid = run_key(c.id, None), f"{exp}.{c.id}.sNA.a1"
        vals = plan["values"].get(c.id, {})
        status, basis = _attempt_status(by_cond.get(c.id, []), rep, bool(vals))
        parts = fingerprint_parts(study, defn, c.id, None)
        if not study.attempt_path(exp, aid).exists():
            failed_runs = [r for r in by_cond.get(c.id, []) if str(r.get("status", "")).lower() not in RUN_OK]
            reason = "; ".join(f"{r['run_id']}: {r.get('status')} ({r.get('failure_reason') or r.get('error') or 'no reason recorded'})"
                               for r in failed_runs) or basis
            att = RunAttempt(
                id=aid, experiment_id=exp, experiment_version=defn.version, condition_id=c.id, seed=None,
                definition_digest=digest_obj(defn.model_dump(mode="json")), run_key=rk, attempt_number=1, argv=None,
                cwd=None, started_at=None, status=status, outputs=outputs, fingerprint=combine(parts),
                failure=None if status == "succeeded" else FailureInfo(kind="unknown", message=f"NanoResearch: {reason}"),
                output_validation={"checked_at": utcnow(), "passed": status == "succeeded", "issues": [],
                                   "scope": "import-time shape validation of NanoResearch artifacts (not an RO output "
                                            "contract)"},
                provenance=AttemptProvenance(
                    category="imported_historical", data_nature="unknown", gaps=list(GAPS),
                    executor="nanoresearch (imported; execution not observed by ResearchOrchestra)",
                    notes="; ".join([f"status basis: {basis}", *notes])),
                upstream_metadata={"session_id": rep["session_id"], "workspace": rep["workspace"],
                                   "run_manifest_entries": by_cond.get(c.id, []),
                                   "result_pointers": {k: v[0] for k, v in vals.items()}})
            if status == "succeeded":
                recs = [_record(defn, spec, aid, c.id, vals.get(spec.name), res_path, res_sha) for spec in defn.metrics]
                atomic_write_json(study.attempt_results_dir(exp, rk, aid) / "metric_records.json",
                                  [r.model_dump(mode="json") for r in recs])
                out["created"]["metric_records"] += len(recs)
            study.save_json(study.attempt_path(exp, aid), att)
            out["created"]["attempts"].append(aid)
        att = study.attempt(exp, aid)
        out["attempt_status"][aid] = att.status
        if att.status == "succeeded" and not vals:
            out["warnings"].append(f"{aid} succeeded upstream but results/metrics.json has no values for it")
        if att.status != "succeeded":
            out["action_required"].append(
                f"{aid} ({c.label}) is {att.status} upstream and blocks evidence freezing for {exp}: "
                "exclude it with a recorded reason (`ro attempt exclude <exp> <attempt> --reason ... --by ...`) after review; it cannot be re-run by "
                "ResearchOrchestra")
        items.append(StageItem(
            id=run_item_id(exp, rk), kind="run", fingerprint=att.fingerprint, inputs=parts,
            status={"succeeded": "completed", "failed": "failed"}.get(att.status, "blocked"),
            outputs={o.path: o.sha256 or "" for o in att.outputs}, revision={"nanoresearch": NR_REVISION},
            completed_at=utcnow() if att.status == "succeeded" else None,
            detail={"attempt": aid, "experiment": exp, "attempt_status": att.status, "imported_from": "nanoresearch",
                    "import": out["import_id"]}))
    with study.state.transaction("ro nanoresearch import", f"record imported runs {exp}") as st:
        for it in items:
            st.upsert(it)
        st.upsert(StageItem(id=f"import:{out['import_id']}", kind="import", status="completed", completed_at=utcnow(),
                            revision={"nanoresearch": NR_REVISION}, detail={"experiment": exp,
                                                                            "workspace": rep["workspace"]}))


def _record(defn: ExperimentDefinition, spec: MetricSpec, aid: str, cid: str, found: tuple[str, dict] | None,
            path: str | None, sha: str | None) -> MetricRecord:
    ptr, me = found if found else (None, {})
    raw = me.get("value")
    value = float(raw) if is_finite_number(raw) else None
    reason = None
    if value is None:
        reason = ("not reported for this condition in NanoResearch results/metrics.json" if found is None else
                  "no value field in the upstream entry" if "value" not in me else
                  "reported as null upstream" if raw is None else f"non-numeric or non-finite value {raw!r} upstream")
    nr = me.get("num_runs")
    return MetricRecord(
        id=f"m:{aid}:{spec.name}", experiment_id=defn.id, attempt_id=aid, condition_id=cid, seed=None, metric=spec.name,
        metric_version=spec.version, definition=spec.definition, value=value, missing_reason=reason, units=spec.units,
        direction=spec.direction, split=spec.split, aggregation=spec.aggregation, unit_kind="runs as reported upstream",
        n_units=nr if isinstance(nr, int) and not isinstance(nr, bool) and nr >= 0 else None,
        uncertainty=Uncertainty(kind="std", value=float(me["std"]), method=STD_METHOD)
        if is_finite_number(me.get("std")) else None,
        source=SourceLocation(path=path or "not recorded", sha256=sha, pointer=f"{ptr}/value" if ptr else None),
        provenance_category="imported_historical", data_nature="unknown", analysis_kind=defn.analysis_kind,
        display_decimals=spec.display_decimals, notes="imported from NanoResearch; std/num_runs as reported upstream")


# ------------------------------------------------------------------ agent task packets


def _latest_import(study: Study, ws: Path) -> dict[str, Any] | None:
    mans = [read_json(p) for p in (study.ro_dir / "imports" / "nanoresearch").glob("*/*/import_manifest.json")]
    mine = [m for m in mans if m.get("source_workspace") == str(ws) and m["report"]["attempt_status"]]
    return max(mine, key=lambda m: m["imported_at"]) if mine else None


def prepare_stage(study: Study, stage: str, workspace: Path, topic: str | None = None) -> AgentTask:
    """Prepare an agent task packet for a Claude-mediated NanoResearch stage (never runs it).

    For ``ideation`` the explicitly given workspace directory is created if missing and the research
    topic defaults to the study's most recent research question.
    """
    stage = stage.strip().lower()
    if stage == "execution":
        raise IncompatibleUpstreamError(
            "the NanoResearch execution stage is not supported in ResearchOrchestra V1: its upstream path submits "
            "SLURM jobs with 30-day limits (#SBATCH --time=30-00:00:00) and performs unbounded environment installs "
            "and dataset downloads",
            hint="run experiments with `ro run <exp>` under a ResearchOrchestra ExperimentDefinition, or import the "
                 "results of a NanoResearch execution that already finished with import_workspace")
    if stage not in STAGE_TASKS:
        raise ROError(f"unsupported NanoResearch stage {stage!r}",
                      hint="ideation | planning | coding | analysis (execution: use `ro run`)")
    if not study.config.integrations.nanoresearch_enabled:
        raise ROError("the NanoResearch integration is disabled", hint="set integrations.nanoresearch_enabled: true")
    ws = Path(workspace).expanduser().resolve()
    cmd, out_rel, needed, focus = STAGE_TASKS[stage]
    if stage == "ideation":
        if topic is None:
            qs = study.questions()
            if not qs:
                raise ROError("the ideation stage needs a research topic",
                              hint="pass --topic or record one with `ro question add --text ...`")
            topic = qs[-1].text
        ws.mkdir(parents=True, exist_ok=True)
    elif not ws.is_dir():
        raise ROError(f"NanoResearch workspace {ws} does not exist", hint="run the ideation stage first")
    try:
        survey = str(json.loads((ws / "manifest.json").read_bytes()).get("paper_mode") or "").startswith("survey")
    except (OSError, ValueError, AttributeError):
        survey = False
    if survey and stage in ("coding", "analysis"):
        raise ROError(f"{ws} is a NanoResearch survey workspace; survey mode skips the {stage} stage")
    if survey and stage == "planning":  # planning.md "Survey Path"
        out_rel = "plans/survey_blueprint.json"
    missing = [r for r in needed if not (ws / r).is_file()]
    if missing:
        raise ROError(f"the {stage} stage needs {', '.join(missing)} in {ws}",
                      hint="prepare and complete the preceding NanoResearch stage first")
    inputs = [ArtifactReference(path=str(ws / r), sha256=sha256_file(ws / r), bytes=(ws / r).stat().st_size,
                                role=f"NanoResearch {ARTIFACTS[r]} artifact (read-only)", storage="external")
              for r in needed]
    related: dict[str, Any] = {"workspace": str(ws), "stage": stage, "output": str(ws / out_rel),
                               "kind": ARTIFACTS[out_rel], "nanoresearch_revision": NR_REVISION}
    if topic:
        related["topic"] = topic
    if stage == "analysis":
        imp = _latest_import(study, ws)
        if imp is None:
            raise ROError(f"the analysis stage needs the execution artifacts of {ws} imported into the study first",
                          hint="import the workspace (import_workspace) after its execution finished")
        src = study.ro_dir / "imports" / "nanoresearch" / imp["import_id"].split("/", 1)[1] / "source"
        inputs += [ArtifactReference(path=study.rel(src / r), sha256=f["sha256"], bytes=f["bytes"],
                                     role="imported execution artifact (preserved copy)")
                   for r, f in imp["files"].items() if r.startswith(f"{imp['inspection']['results_dir']}/")]
        related.update(import_id=imp["import_id"], experiment=imp["report"]["created"]["experiment"])
    instr = f"{VENDOR_CMDS}/{cmd}"
    vendored = study.abs(instr).is_file()
    b = study.config.budget
    constraints = [
        f"Use exactly the NanoResearch workspace {ws} as the command's workspace argument; do not discover or create "
        "workspaces under ~/.nanoresearch (ignore the command file's 'most recent workspace' fallback).",
        "No SLURM: do not write or submit sbatch scripts and do not call sbatch/squeue/sinfo; do not execute "
        "experiments (ResearchOrchestra executes them with `ro run`).",
        "Do not import or run the NanoResearch Python package or CLI; follow the pinned command file manually.",
        "Never fabricate numbers, results or citations: every number must come from a recorded artifact.",
        f"Respect the study budget: device={b.device}, allow_gpu={b.allow_gpu}, allow_network_downloads="
        f"{b.allow_network_downloads}, paid services: {', '.join(b.paid_services) or 'none'}; budget changes need a "
        "recorded researcher decision.",
        "Update only this stage's entry in manifest.json, as the command file describes.", focus]
    return create_task(
        study, kind=f"nanoresearch.{stage}", title=f"NanoResearch {stage} stage for workspace {ws.name}",
        stage_item=f"nanoresearch.{stage}:{_safe(ws.name)[:40]}-{digest_obj(str(ws))[:8]}", workspace=str(ws),
        inputs=inputs, constraints=constraints, related=related,
        instructions=[TaskInstruction(path=instr, revision=NR_REVISION,
                                      sha256=sha256_file(study.abs(instr)) if vendored else None,
                                      description=f"NanoResearch {cmd} (pinned, reference-only). {focus}"),
                      TaskInstruction(path=POLICY, description="ResearchOrchestra scientific policy")],
        expected_outputs=[TaskOutput(path=str(ws / out_rel), description=f"NanoResearch {stage} output "
                                     "(shape validated on completion)")],
        completion_checks=[f"{out_rel} parses as JSON and has a recognized NanoResearch shape",
                           "input artifacts are unchanged"],
        recovery=["fix the output and re-run `ro task complete`"] + ([] if vendored else [
            "the vendored NanoResearch reference files are missing in this study: run `ro integrations install` "
            "(after `ro upstream sync nanoresearch`)"]),
        body=(f"## NanoResearch stage `{stage}`\n\nLoad `{instr}` and treat `$ARGUMENTS` as `{ws}`. {focus}\n"
              + (f"\nResearch topic (from the study, use verbatim): {topic}\n\nThe workspace directory already "
                 "exists; create its subdirectories and manifest.json there as the command describes "
                 "(Workspace Setup steps 1-2, with this path instead of ~/.nanoresearch).\n"
                 if stage == "ideation" else "")))


def _validate_stage_output(study: Study, task: AgentTask) -> dict[str, Any]:
    """Completion validator: the stage output parses and has a recognized NanoResearch shape."""
    p, kind = Path(task.related["output"]), task.related["kind"]
    if not p.is_file():
        return {"problems": []}  # reported by complete_task as a missing required output
    try:
        c = _classify(kind, json.loads(p.read_bytes()))
    except (ValueError, UnicodeDecodeError) as exc:
        return {"problems": [f"{p}: not valid JSON ({exc})"]}
    probs = [_shape_problem(str(p), kind, c)] if c["shape"] == "unrecognized" else []
    return {"problems": probs, "shape": c["shape"], "missing_fields": c.get("missing_fields", [])}


for _stage in STAGE_TASKS:
    register_validator(f"nanoresearch.{_stage}")(_validate_stage_output)
