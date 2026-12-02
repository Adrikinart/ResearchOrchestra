"""Fixture tests for the NanoResearch adapter.

All workspaces used here are CONSTRUCTED fixtures (tests/fixtures/nanoresearch/README.md) derived from
the pinned upstream schemas and command files; they are not outputs of a real NanoResearch run. Each
test copies a fixture into its own temporary directory so the repository copy is never at risk.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from researchorchestra.adapters.nanoresearch import (
    NR_REVISION,
    UNKNOWN,
    import_workspace,
    inspect_workspace,
    prepare_stage,
)
from researchorchestra.errors import IncompatibleUpstreamError, ROError, ValidationFailed
from researchorchestra.evidence import freeze
from researchorchestra.runs import exclude_attempt, plan_runs, preflight
from researchorchestra.tasks import complete_task
from researchorchestra.util import read_json, sha256_file

pytestmark = pytest.mark.adapter  # adapter checks against CONSTRUCTED schema fixtures

FIXTURES = Path(__file__).parent / "fixtures" / "nanoresearch"


def _ws(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / "workspaces" / name
    shutil.copytree(FIXTURES / name, dst)
    return dst


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): sha256_file(p) for p in sorted(root.rglob("*")) if p.is_file()}


def _records(study, exp_id: str) -> list:
    return [r for a in study.attempts(exp_id) for r in study.metric_records(a)]


# ------------------------------------------------------------------ inspection


def test_inspect_python_dialect(tmp_path):
    ws = _ws(tmp_path, "python_v11")
    before = _tree(ws)
    rep = inspect_workspace(ws)
    assert _tree(ws) == before  # inspection never writes
    assert rep["compatible"] and rep["problems"] == []
    assert rep["dialect"] == "python_pipeline" and rep["supported_revision"] == NR_REVISION
    assert [s["stage"] for s in rep["stages"]] == ["ideation", "planning", "setup", "coding", "execution",
                                                    "analysis", "figure_gen", "writing", "review"]
    assert {s["upstream_key"] for s in rep["skipped_stages"]} == {"INIT", "FORMAT_FIX"}
    assert rep["current_stage"] == "figure_gen"
    assert rep["execution_status"] == "completed" and rep["experiment_status"] == "success"
    bp = rep["artifacts"]["plans/experiment_blueprint.json"]
    assert bp["shape"] == "blueprint:python_pydantic" and len(bp["sha256"]) == 64
    assert "minimum_success_criteria" in bp["unknown_fields"]  # preserved, no meaning assigned
    assert rep["artifacts"]["drafts/review_output.json"] == {"present": False, "kind": "review"}
    # code_dir recorded upstream lies outside the (copied) workspace -> documented fallback to code/results
    assert rep["results_dir"] == "code/results"
    assert any("outside this workspace" in n for n in rep["notes"])
    assert rep["results_files"]["code/results/metrics.json"]["shape"] == "results:experiment_results"
    assert rep["results_files"]["code/results/run_manifest.json"]["shape"] == "run_manifest:runs_object"
    assert any("papers/experiment_blueprint.json" in n for n in rep["notes"])


def test_inspect_claude_command_dialect(tmp_path):
    ws = _ws(tmp_path, "claude_cmd")
    rep = inspect_workspace(ws)
    assert rep["compatible"] and rep["dialect"] == "claude_command"
    assert rep["artifacts"]["manifest.json"]["shape"] == "manifest:claude_command"
    assert rep["artifacts"]["papers/ideation_output.json"]["shape"] == "ideation:claude_command"
    assert rep["artifacts"]["plans/experiment_blueprint.json"]["shape"] == "blueprint:claude_command"
    assert rep["artifacts"]["plans/execution_output.json"]["shape"] == "execution:free_form"
    assert rep["results_dir"] == "experiment/results"
    assert rep["results_files"]["experiment/results/metrics.json"]["missing_fields"] == ["training_log"]


def test_inspect_reports_unrecognized_shape(tmp_path):
    rep = inspect_workspace(_ws(tmp_path, "unsupported"))
    assert not rep["compatible"]
    assert rep["artifacts"]["plans/experiment_blueprint.json"]["shape"] == "unrecognized"
    assert "experiment_name" in rep["artifacts"]["plans/experiment_blueprint.json"]["found_keys"]


# ------------------------------------------------------------------ import


def test_import_python_v11_records_and_provenance(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    before = _tree(ws)
    rep = import_workspace(study, ws)
    assert _tree(ws) == before  # the source workspace is untouched (no edits, no new files)
    assert rep["changed"] is True and rep["execution_status"] == "completed"

    # byte-identical preserved copies + import manifest
    src = study.root / rep["preserved_dir"]
    for rel, sha in before.items():
        assert sha256_file(src / rel) == sha
    man = read_json(src.parent / "import_manifest.json")
    assert man["source_workspace"] == str(ws.resolve()) and man["nanoresearch_revision_assumed"] == NR_REVISION
    assert man["dialect"] == "python_pipeline" and set(man["files"]) == set(before)

    # question + hypotheses with explicit origin
    (q,) = study.questions()
    assert q.origin["kind"] == "nanoresearch_import" and q.text.startswith("Adaptive dropout")
    hyps = study.hypotheses()
    assert len(hyps) == 2 and all(h.origin["kind"] == "nanoresearch_import" for h in hyps)
    selected = [h for h in hyps if h.origin["selected"]]
    assert len(selected) == 1 and selected[0].upstream_metadata["hypothesis_id"] == "HYP-002"

    # definition
    (defn,) = study.definitions()
    assert defn.id == rep["created"]["experiment"] == "exp-001"
    assert defn.hypothesis_id == selected[0].id
    assert defn.origin["kind"] == "nanoresearch_import" and defn.seeds == [None]
    assert defn.upstream_link["tool"] == "nanoresearch" and defn.upstream_link["execution_status"] == "completed"
    assert defn.command.argv == ["<not recorded: imported from NanoResearch>"] and defn.source_paths == []
    assert {c.id: c.role for c in defn.conditions} == {
        "adaptive-dropout": "treatment", "standard-dropout": "baseline", "no-dropout": "baseline",
        "w-o-schedule": "ablation", "w-o-gating": "ablation"}
    assert defn.comparison.baseline == "standard-dropout"
    assert [m.name for m in defn.metrics] == ["accuracy", "nll", "ece"]
    for m in defn.metrics:
        assert m.units == m.split == m.aggregation == m.unit_of_analysis == UNKNOWN
        assert m.required is False
    assert {m.name: m.direction for m in defn.metrics} == {"accuracy": "maximize", "nll": "minimize",
                                                           "ece": "minimize"}
    proto = (study.root / defn.protocol.path).read_text()
    assert "Derived document" in proto and rep["preserved_dir"] in proto
    dman = study.dataset_manifest(defn.dataset.manifest)
    assert dman.files == [] and dman.nature == "unknown"

    # attempts: imported_historical provenance with explicit gaps; the failed upstream run stays failed
    atts = {a.condition_id: a for a in study.attempts(defn.id)}
    assert len(atts) == 5
    for a in atts.values():
        assert a.provenance.category == "imported_historical" and a.provenance.data_nature == "unknown"
        assert {"argv (command not recorded)", "seed", "code revision", "device"} <= set(a.provenance.gaps)
        assert a.argv is None and a.started_at is None and a.seed is None and a.run_key.endswith("-sNA")
        for o in a.outputs:
            assert sha256_file(study.root / o.path) == o.sha256
    assert atts["w-o-gating"].status == "failed"
    assert "shape mismatch in gating layer" in atts["w-o-gating"].failure.message
    assert {a.status for c, a in atts.items() if c != "w-o-gating"} == {"succeeded"}
    assert not study.metric_records(atts["w-o-gating"])

    # metric records: units unknown, std/num_runs carried, missing values never zero
    recs = {(r.condition_id, r.metric): r for r in _records(study, defn.id)}
    acc = recs[("adaptive-dropout", "accuracy")]
    assert acc.value == 0.842 and acc.n_units == 3 and acc.unit_kind == "runs as reported upstream"
    assert acc.uncertainty.kind == "std" and acc.uncertainty.value == 0.011
    assert "computation method not recorded" in acc.uncertainty.method
    assert acc.units == UNKNOWN and acc.provenance_category == "imported_historical"
    assert acc.source.path.endswith("code/results/metrics.json")
    assert acc.source.pointer == "/main_results/0/metrics/0/value"
    assert acc.source.sha256 == before["code/results/metrics.json"]
    assert recs[("standard-dropout", "nll")].value == 0.42 and recs[("standard-dropout", "nll")].uncertainty is None
    for key in (("no-dropout", "nll"), ("adaptive-dropout", "ece")):
        assert recs[key].value is None and recs[key].missing_reason
    # the analysis narrative (0.99) is preserved but never becomes a measurement
    assert all(r.value != 0.99 for r in recs.values())
    assert rep["analysis_narrative"]["path"].endswith("plans/analysis_output.json")
    assert rep["action_required"] and "w-o-gating" in rep["action_required"][0]

    # run items visible in state
    items = study.state.read().items
    assert items["run:exp-001/adaptive-dropout-sNA"].status == "completed"
    assert items["run:exp-001/w-o-gating-sNA"].status == "failed"


def test_reimport_is_idempotent(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    first = import_workspace(study, ws)
    counts = (len(study.questions()), len(study.hypotheses()), len(study.definitions()),
              len(study.attempts("exp-001")))
    rev = study.state.read().revision
    second = import_workspace(study, ws)
    assert second["changed"] is False and second["import_id"] == first["import_id"]
    assert (len(study.questions()), len(study.hypotheses()), len(study.definitions()),
            len(study.attempts("exp-001"))) == counts
    assert study.state.read().revision == rev


def test_import_claude_command_dialect(study, tmp_path):
    ws = _ws(tmp_path, "claude_cmd")
    rep = import_workspace(study, ws)
    defn = study.definition(rep["created"]["experiment"])
    assert {c.id for c in defn.conditions} == {"gated-feature-mixer", "logistic-regression", "w-o-gate"}
    assert {m.name: m.direction for m in defn.metrics} == {"Accuracy": "unknown", "F1-macro": "unknown"}
    atts = study.attempts(defn.id)
    assert {a.status for a in atts} == {"succeeded"}
    assert all("inferred" in a.provenance.notes for a in atts)  # no per-run status recorded upstream
    hyps = study.hypotheses()
    assert {h.upstream_metadata["id"] for h in hyps} == {"H1", "H2"}
    assert defn.hypothesis_id == next(h.id for h in hyps if h.origin["selected"])
    recs = {(r.condition_id, r.metric): r for r in _records(study, defn.id)}
    assert recs[("w-o-gate", "F1-macro")].value is None
    snap, created = freeze(study, [defn.id])
    assert created and len(snap.included_attempts) == 3


def test_unsupported_blueprint_raises_actionable_error(study, tmp_path):
    ws = _ws(tmp_path, "unsupported")
    with pytest.raises(IncompatibleUpstreamError) as exc:
        import_workspace(study, ws)
    msg = str(exc.value)
    assert "plans/experiment_blueprint.json" in msg and "unrecognized blueprint shape" in msg
    assert "experiment_name" in msg and "hypothesis_ref" in msg and NR_REVISION in msg
    assert not study.definitions() and not study.hypotheses()
    assert not (study.ro_dir / "imports").exists()


def test_unrecognized_metrics_json_raises(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    (ws / "code/results/metrics.json").write_text(json.dumps({"variants": {"full": {"accuracy": {"mean": 0.8}}}}))
    with pytest.raises(IncompatibleUpstreamError, match="code/results/metrics.json: unrecognized metrics shape"):
        import_workspace(study, ws)


def test_ablation_runs_naming_the_base_method_are_not_attributed_to_the_proposed_condition(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    bp = json.loads((ws / "plans/experiment_blueprint.json").read_text())
    for row in bp["experiment_matrix"]:
        if row["role"] == "ablation":
            row["method"] = "Adaptive Dropout"  # ablation rows that name the base method
    (ws / "plans/experiment_blueprint.json").write_text(json.dumps(bp))
    rep = import_workspace(study, ws)
    atts = {a.condition_id: a for a in study.attempts(rep["created"]["experiment"])}
    assert atts["adaptive-dropout"].status == "succeeded"  # the failed ablation run is not misattributed
    assert atts["w-o-gating"].status == "unknown"  # no attributable run status and no values: not a success
    assert any("ablation_no_gating" in w and "matches no condition" in w for w in rep["warnings"])


def test_running_upstream_execution_creates_no_succeeded_attempts(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    man = json.loads((ws / "manifest.json").read_text())
    man["stages"]["EXECUTION"]["status"] = "running"
    (ws / "manifest.json").write_text(json.dumps(man))
    rep = import_workspace(study, ws)
    defn = study.definition(rep["created"]["experiment"])
    assert defn.upstream_link["execution_status"] == "running"
    assert study.attempts(defn.id) == []
    assert any("still running" in w for w in rep["warnings"])
    assert any("running" in p and "upstream" in p for p in preflight(study, defn))
    assert study.state.read().items[f"run:{defn.id}/adaptive-dropout-sNA"].status == "blocked"


# ------------------------------------------------------------------ execution refusal and evidence


def test_ro_execution_is_refused_for_imported_definition(study, tmp_path):
    rep = import_workspace(study, _ws(tmp_path, "python_v11"))
    problems = preflight(study, study.definition(rep["created"]["experiment"]))
    assert any("upstream" in p and "import its artifacts instead of executing again" in p for p in problems)


def test_evidence_freeze_requires_explicit_exclusion_of_failed_imported_run(study, tmp_path):
    rep = import_workspace(study, _ws(tmp_path, "python_v11"))
    exp = rep["created"]["experiment"]
    assert {p.run_key: p.status for p in plan_runs(study, study.definition(exp))}["w-o-gating-sNA"] == "failed"
    with pytest.raises(ValidationFailed, match="w-o-gating-sNA: no valid result"):
        freeze(study, [exp])
    exclude_attempt(study, exp, f"{exp}.w-o-gating.sNA.a1", "run failed upstream in NanoResearch (shape mismatch); "
                    "cannot be re-run by ResearchOrchestra", by="researcher (test)")
    snap, created = freeze(study, [exp])
    assert created and len(snap.included_attempts) == 4
    assert [e["attempt"] for e in snap.excluded_attempts] == [f"{exp}.w-o-gating.sNA.a1"]
    lim = " ".join(snap.limitations)
    assert "imported historical runs with incomplete execution provenance" in lim
    assert "argv (command not recorded)" in lim and "code revision" in lim
    assert any("exploratory" in x for x in snap.limitations)


# ------------------------------------------------------------------ agent task packets


def test_prepare_planning_creates_awaiting_agent_packet_and_validates(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    bp = ws / "plans/experiment_blueprint.json"
    good = bp.read_text()
    bp.unlink()
    task = prepare_stage(study, "planning", ws)
    assert task.status == "awaiting_agent" and task.kind == "nanoresearch.planning"
    assert task.workspace == str(ws.resolve())
    assert task.instructions[0].path.endswith("vendor/nanoresearch/reference/.claude/commands/planning.md")
    assert task.instructions[0].revision == NR_REVISION
    assert task.expected_outputs[0].path == str(ws.resolve() / "plans/experiment_blueprint.json")
    text = " ".join(task.constraints)
    assert "SLURM" in text and "~/.nanoresearch" in text and "fabricate" in text and "budget" in text
    assert study.state.read().items[task.stage_item].status == "awaiting_agent"
    bp.write_text(json.dumps({"experiment_name": "wrong shape"}))
    assert complete_task(study, task.id)["passed"] is False
    bp.write_text(good)
    report = complete_task(study, task.id)
    assert report["passed"] is True and report["kind_checks"]["shape"] == "blueprint:python_pydantic"


def test_prepare_coding_is_phase_two_only(study, tmp_path):
    task = prepare_stage(study, "coding", _ws(tmp_path, "python_v11"))
    assert task.instructions[0].path.endswith("experiment.md")
    assert "Phase 2 (Coding) ONLY" in task.instructions[0].description and "ro run" in " ".join(task.constraints)


def test_prepare_analysis_requires_imported_execution_artifacts(study, tmp_path):
    ws = _ws(tmp_path, "python_v11")
    with pytest.raises(ROError, match="imported into the study first"):
        prepare_stage(study, "analysis", ws)
    import_workspace(study, ws)
    task = prepare_stage(study, "analysis", ws)
    assert task.related["experiment"] == "exp-001"
    assert any(i.path.endswith("code/results/metrics.json") and i.storage == "study" for i in task.inputs)


def test_prepare_planning_in_survey_mode_expects_survey_blueprint(study, tmp_path):
    ws = _ws(tmp_path, "claude_cmd")
    man = json.loads((ws / "manifest.json").read_text())
    man["paper_mode"] = "survey_standard"
    (ws / "manifest.json").write_text(json.dumps(man))
    task = prepare_stage(study, "planning", ws)
    assert task.expected_outputs[0].path.endswith("plans/survey_blueprint.json")
    with pytest.raises(ROError, match="survey"):
        prepare_stage(study, "coding", ws)


def test_prepare_stage_pins_vendored_command_file(po_study, tmp_path):
    task = prepare_stage(po_study, "ideation", tmp_path / "fresh-workspace", topic="constructed test topic")
    instr = task.instructions[0]
    vendored = po_study.root / instr.path
    assert vendored.is_file() and instr.sha256 == sha256_file(vendored) and instr.revision == NR_REVISION
    assert not any("integrations install" in r for r in task.recovery)


def test_prepare_execution_is_refused(study, tmp_path):
    with pytest.raises(IncompatibleUpstreamError, match="SLURM") as exc:
        prepare_stage(study, "execution", _ws(tmp_path, "python_v11"))
    assert "ro run" in (exc.value.hint or "")


def test_status_suggests_the_next_nanoresearch_step(study, tmp_path):
    from researchorchestra.status import project_status

    def acts():
        return " | ".join(project_status(study)["next_actions"])

    ws = _ws(tmp_path, "claude_cmd")
    idea, bp = ws / "papers/ideation_output.json", ws / "plans/experiment_blueprint.json"
    idea_text, bp_text = idea.read_text(), bp.read_text()
    idea.unlink()
    bp.unlink()
    t1 = prepare_stage(study, "ideation", ws, topic="constructed test topic")
    idea.write_text(idea_text)
    assert complete_task(study, t1.id)["passed"]
    assert "ro nanoresearch prepare planning --workspace" in acts()
    t2 = prepare_stage(study, "planning", ws)
    assert "prepare planning" not in acts()
    bp.write_text(bp_text)
    assert complete_task(study, t2.id)["passed"]
    assert "ro nanoresearch import" in acts()
    import_workspace(study, ws)
    assert "ro nanoresearch import" not in acts()


def test_only_the_selected_hypothesis_is_imported_as_confirmatory(study, tmp_path):
    ws = _ws(tmp_path, "claude_cmd")
    import_workspace(study, ws)
    hs = {h.origin["upstream_id"]: h for h in study.hypotheses()}
    assert (hs["H1"].analysis_kind, hs["H1"].status) == ("confirmatory", "active")
    assert (hs["H2"].analysis_kind, hs["H2"].status) == ("exploratory", "draft")
    # an import made before this rule labelled every candidate confirmatory/active: re-import corrects it
    h2 = hs["H2"]
    h2.analysis_kind, h2.status = "confirmatory", "active"
    study.save_yaml(study.p("research") / "hypotheses" / f"{h2.id}.yaml", h2)
    rep = import_workspace(study, ws)
    assert rep["relabelled"]["hypotheses"][0]["id"] == h2.id
    h2 = study.hypothesis(h2.id)
    assert (h2.analysis_kind, h2.status) == ("exploratory", "draft")
    assert "relabelled" not in import_workspace(study, ws)
    man = read_json(next((study.ro_dir / "imports" / "nanoresearch").glob("*/*/import_manifest.json")))
    assert [c["id"] for c in man["corrections"]] == [h2.id]


def test_plan_packet_builds_on_an_imported_plan(study, tmp_path):
    from conftest import toy_definition
    from researchorchestra.research_tasks import prepare
    from researchorchestra.util import atomic_write_text, dump_yaml

    ws = _ws(tmp_path, "claude_cmd")  # keep ideation + planning only, like a freshly planned workspace
    shutil.rmtree(ws / "experiment")
    for name in ("coding_output.json", "execution_output.json", "analysis_output.json"):
        (ws / "plans" / name).unlink()
    rep = import_workspace(study, ws)
    exp = study.definition(rep["created"]["experiment"])
    qid = study.hypothesis(exp.hypothesis_id).question_id
    t = prepare(study, "plan", qid)
    md = (study.tasks_dir / t.id / "TASK.md").read_text()
    assert f"An imported NanoResearch plan exists: {exp.id}" in md and "ro hypothesis add" not in md
    assert not any(i.path.endswith("planning.md") for i in t.instructions)
    assert any(a.path == exp.origin["blueprint"] for a in t.inputs)
    draft = study.abs(t.related["draft"])
    d = toy_definition()
    d["hypothesis_id"] = "h-999"
    atomic_write_text(draft, dump_yaml(d))
    problems = " ".join(complete_task(study, t.id)["problems"])
    assert f"hypothesis {exp.hypothesis_id}" in problems and f"origin.derived_from: {exp.id}" in problems
    d.update(hypothesis_id=exp.hypothesis_id, origin={"kind": "manual", "derived_from": exp.id})
    atomic_write_text(draft, dump_yaml(d))
    assert complete_task(study, t.id)["passed"]
    from researchorchestra.research import add_experiment
    from researchorchestra.status import project_status

    nag = "is an imported NanoResearch plan"
    assert nag in " ".join(project_status(study)["next_actions"])
    add_experiment(study, draft)
    assert nag not in " ".join(project_status(study)["next_actions"])
