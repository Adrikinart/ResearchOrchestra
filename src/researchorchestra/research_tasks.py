"""Task packets for agent-operated ResearchOrchestra stages (plan, implement, analyze,
methodology/manuscript review) and their deterministic completion validators."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from researchorchestra.claims import extract_numbers, number_matches
from researchorchestra.errors import ROError
from researchorchestra.project import Study
from researchorchestra.runs import preflight
from researchorchestra.schemas.records import ExperimentDefinition, ReviewFinding, TaskInstruction, TaskOutput
from researchorchestra.tasks import create_task, ref, register_validator
from researchorchestra.util import read_json, read_structured, utcnow

POLICY = ".researchorchestra/reference/scientific-policy.md"
CONTRACTS = ".researchorchestra/reference/data-contracts.md"
NR_REF = ".researchorchestra/vendor/nanoresearch/reference/.claude/commands"


def prepare(study: Study, kind: str, target: str | None = None) -> Any:
    if kind == "plan":
        if not target:
            raise ROError("plan needs a question id (e.g. q-001)")
        q = study.question(target)
        out = f"{study.config.paths.experiments}/_drafts/{q.id}-definition.yaml"
        return create_task(
            study, kind="research.plan", title=f"Plan an experiment for {q.id}", stage_item=f"plan:{q.id}",
            inputs=[ref(study, f"{study.config.paths.research}/questions/{q.id}.yaml", "research question")],
            instructions=[
                TaskInstruction(path=".claude/skills/research-plan/SKILL.md", description="ResearchOrchestra planning skill"),
                TaskInstruction(path=f"{NR_REF}/planning.md",
                                description="NanoResearch planning procedure (pinned, reference-only; adapted: "
                                            "no dataset downloads without budget approval, no SLURM)"),
                TaskInstruction(path=POLICY, description="scientific policy"),
                TaskInstruction(path=CONTRACTS, description="ExperimentDefinition contract")],
            expected_outputs=[
                TaskOutput(path=out, description="draft ExperimentDefinition (validated on completion)"),
                TaskOutput(path=f"{study.config.paths.research}/protocols", description="protocol document(s)")],
            constraints=["Record hypotheses with `ro hypothesis add` before writing the definition.",
                         "Declare protected splits, model-selection split, seeds and resource limits within budget.",
                         "Do not run experiments in this stage."],
            completion_checks=["the draft validates as an ExperimentDefinition and fits the budget"],
            recovery=["fix validation errors reported by `ro task complete` and re-run it"],
            related={"question": q.id, "draft": out})
    if kind == "implement":
        defn = study.definition(target or "")
        return create_task(
            study, kind="research.implement", title=f"Implement code for {defn.id}", stage_item=f"implement:{defn.id}",
            inputs=[ref(study, study.rel(study.definition_path(defn.id)), "experiment definition"),
                    ref(study, defn.protocol.path, "protocol")],
            instructions=[TaskInstruction(path=".claude/skills/research-implement/SKILL.md",
                                          description="ResearchOrchestra implementation skill"),
                          TaskInstruction(path=f"{NR_REF}/experiment.md",
                                          description="NanoResearch coding phase only (Phase 2); Phase 1 installs/"
                                                      "downloads and Phase 3 execution are replaced by `ro run`"),
                          TaskInstruction(path=POLICY, description="scientific policy")],
            expected_outputs=[TaskOutput(path=p, description="source tree") for p in defn.source_paths],
            constraints=["Write the run-metrics contract file (see data-contracts.md) to $RO_OUTPUT_DIR.",
                         "Never compute selection decisions on protected splits.",
                         "Do not execute full experiments here; use `ro run` afterwards."],
            completion_checks=["source paths exist; `ro` preflight for the experiment passes"],
            recovery=["address preflight problems and re-run `ro task complete`"],
            related={"experiment": defn.id})
    if kind == "analyze":
        snap = study.snapshot(target or "")
        out = f"{study.config.paths.research}/analysis/{snap.id}/analysis.md"
        return create_task(
            study, kind="research.analyze", title=f"Analyze evidence snapshot {snap.id}",
            stage_item=f"analyze:{snap.id}",
            inputs=[ref(study, f"{study.config.paths.evidence}/{snap.id}/MANIFEST.json", "snapshot manifest")],
            instructions=[TaskInstruction(path=".claude/skills/research-analyze/SKILL.md",
                                          description="ResearchOrchestra analysis skill"),
                          TaskInstruction(path=f"{NR_REF}/analysis.md",
                                          description="NanoResearch analysis procedure (reference; numbers only from "
                                                      "the snapshot)"),
                          TaskInstruction(path=POLICY, description="scientific policy")],
            expected_outputs=[TaskOutput(path=out, description="interpretation, explicitly labeled as such")],
            constraints=["Every number you write must be a recorded snapshot value (checked on completion).",
                         "Separate measurements from interpretation; label exploratory analyses.",
                         "No significance claims unless a test is part of the recorded evidence."],
            completion_checks=["every non-trivial number in analysis.md matches a snapshot table cell"],
            recovery=["remove or correct untraceable numbers and re-run `ro task complete`"],
            related={"snapshot": snap.id, "output": out})
    if kind in ("review-methodology", "review-manuscript"):
        role = "methodology-reviewer" if kind == "review-methodology" else "manuscript-reviewer"
        subject = target or ""
        out = f"{study.config.paths.reviews}/incoming/{kind}-{subject}.yaml"
        inputs = []
        if subject.startswith("ev-"):
            inputs.append(ref(study, f"{study.config.paths.evidence}/{subject}/MANIFEST.json", "snapshot"))
        elif subject.startswith("ms-"):
            em = read_json(study.manuscript_dir(subject) / "ro" / "export_manifest.json")
            inputs.append(ref(study, f"{study.config.paths.manuscript}/{subject}/ro/export_manifest.json", "export"))
            inputs.append(ref(study, f"{study.config.paths.evidence}/{em['snapshot_id']}/MANIFEST.json", "snapshot"))
        else:
            raise ROError("review target must be a snapshot (ev-NNNN) or manuscript (ms-NNNN) id")
        return create_task(
            study, kind=f"review.{kind.split('-')[1]}", title=f"{role} pass on {subject}",
            stage_item=f"{kind}:{subject}", inputs=inputs,
            instructions=[TaskInstruction(path=".claude/skills/research-review/SKILL.md",
                                          description="ResearchOrchestra review skill"),
                          TaskInstruction(path=f".claude/agents/{role}.md", description="reviewer role"),
                          TaskInstruction(path=POLICY, description="scientific policy")],
            expected_outputs=[TaskOutput(path=out, description="findings list (ReviewFinding fields)")],
            constraints=["This is a separate review pass, not guaranteed independent reasoning; say so.",
                         "Findings are judgments: give severity, category, text, rationale, affected claims.",
                         "Do not modify evidence, manuscripts or definitions in a review pass."],
            completion_checks=["file parses and every finding validates"],
            recovery=["fix the findings file and re-run `ro task complete`; then `ro review import`"],
            related={"subject": subject, "output": out, "role": role})
    raise ROError(f"unknown task kind {kind}",
                  hint="plan | implement | analyze | review-methodology | review-manuscript")


@register_validator("research.plan")
def _v_plan(study: Study, task) -> dict:
    p = study.abs(task.related["draft"])
    problems = []
    if p.exists():
        try:
            data = read_structured(p)
            data.setdefault("id", "exp-999")
            defn = ExperimentDefinition.model_validate(data)
            from researchorchestra.governance import check_definition_budget

            problems += check_definition_budget(study, defn)
        except (ValidationError, AttributeError) as exc:
            problems.append(f"draft definition invalid: {exc}")
    return {"problems": problems}


@register_validator("research.implement")
def _v_impl(study: Study, task) -> dict:
    defn = study.definition(task.related["experiment"])
    return {"problems": [f"preflight: {p}" for p in preflight(study, defn)]}


@register_validator("research.analyze")
def _v_analyze(study: Study, task) -> dict:
    snap_id = task.related["snapshot"]
    p = study.abs(task.related["output"])
    values = []
    for t in study.snapshot(snap_id).tables:
        for c in read_json(study.snapshot_dir(snap_id) / "tables" / f"{t.id}.cells.json"):
            if c["raw"] is not None:
                values.append(float(c["raw"]))
    problems = []
    if p.exists():
        for i, line in enumerate(p.read_text().splitlines(), start=1):
            for n in extract_numbers(line):
                if not n["trivial"] and not any(number_matches(n, v) for v in values):
                    problems.append(f"analysis.md line {i}: number {n['raw']} is not a recorded snapshot value")
    return {"problems": problems}


def _v_review(study: Study, task) -> dict:
    p = study.abs(task.related["output"])
    problems = []
    if p.exists():
        data = read_structured(p)
        items = data.get("findings") if isinstance(data, dict) else data
        if not isinstance(items, list) or not items:
            problems.append("no findings list")
        for raw in items or []:
            try:
                ReviewFinding(id="F-000", review_pass="check", reviewer="check", reviewer_kind="agent",
                              created_at=utcnow(), **{k: v for k, v in raw.items() if k != "id"})
            except (ValidationError, TypeError) as exc:
                problems.append(f"invalid finding: {exc}")
    return {"problems": problems}


register_validator("review.methodology")(_v_review)
register_validator("review.manuscript")(_v_review)
