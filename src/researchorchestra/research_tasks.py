"""Task packets for agent-operated ResearchOrchestra stages (plan, implement, analyze,
methodology/manuscript review) and their deterministic completion validators."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from researchorchestra.claims import extract_numbers, number_matches
from researchorchestra.errors import ROError
from researchorchestra.project import Study
from researchorchestra.runs import command_scripts, preflight
from researchorchestra.schemas.records import ExperimentDefinition, ReviewFinding, TaskInstruction, TaskOutput
from researchorchestra.tasks import create_task, ref, register_validator
from researchorchestra.util import read_json, read_structured, utcnow

POLICY = ".researchorchestra/reference/scientific-policy.md"
CONTRACTS = ".researchorchestra/reference/data-contracts.md"
NR_REF = ".researchorchestra/vendor/nanoresearch/reference/.claude/commands"


def prepare(study: Study, kind: str, target: str | None = None, experiment: str | None = None) -> Any:
    if kind == "plan":
        if not target:
            raise ROError("plan needs a question id (e.g. q-001)")
        q = study.question(target)
        if experiment:  # one question, several accepted stubs: one plan task and one draft per experiment
            from researchorchestra.research import accepted_stub

            stub = accepted_stub(study, experiment)
            if stub is None:
                raise ROError(f"{experiment} has no accepted proposal stub (PROPOSAL_ACCEPTED.yaml)",
                              hint="--experiment names an experiment id that an accepted proposal reserved")
        out = (f"{study.config.paths.experiments}/_drafts/{q.id}-{experiment}-definition.yaml" if experiment
               else f"{study.config.paths.experiments}/_drafts/{q.id}-definition.yaml")
        inputs = [ref(study, f"{study.config.paths.research}/questions/{q.id}.yaml", "research question")]
        instructions = [TaskInstruction(path=".claude/skills/research-plan/SKILL.md",
                                        description="ResearchOrchestra planning skill")]
        constraints = ["Declare protected splits, model-selection split, seeds and resource limits within budget.",
                       "Do not run experiments in this stage."]
        related: dict[str, Any] = {"question": q.id, "draft": out}
        if experiment:
            related["experiment"] = experiment
            constraints.append(f"The draft fills the accepted stub {experiment} ({stub['proposal']}, "
                               f"{stub['decision']}): set `id: {experiment}`.")
        imported = imported_plans_for_question(study, q.id)
        if imported:
            d = imported[0]
            inputs += [ref(study, study.rel(study.definition_path(d.id)), "imported NanoResearch plan (not runnable)"),
                       ref(study, d.protocol.path, "protocol generated from the NanoResearch blueprint")]
            if d.origin.get("blueprint"):
                inputs.append(ref(study, d.origin["blueprint"], "preserved NanoResearch blueprint (byte-identical)"))
            constraints = [
                f"An imported NanoResearch plan exists: {d.id} (hypothesis {d.hypothesis_id}). Translate it into a "
                f"runnable definition: set `hypothesis_id: {d.hypothesis_id}` and keep its dataset, conditions, "
                "metrics, seeds and planned limitations unless they break the budget (say what you changed and why "
                "in the protocol). Do not re-plan and do not add hypotheses.",
                f"Set `origin: {{kind: manual, derived_from: {d.id}}}` in the draft so the imported plan is linked.",
                "If the plan needs more runs than budget.max_runs_per_experiment, this draft covers the confirmatory "
                "comparison; describe the remaining conditions in the protocol as a later, separate definition.",
                *constraints]
            related["derived_from"] = d.id
        else:
            instructions.append(TaskInstruction(
                path=f"{NR_REF}/planning.md", description="NanoResearch planning procedure (pinned, reference-only; "
                                                          "adapted: no dataset downloads without budget approval, "
                                                          "no SLURM)"))
            constraints.insert(0, "Record hypotheses with `ro hypothesis add` before writing the definition.")
        instructions += [TaskInstruction(path=POLICY, description="scientific policy"),
                         TaskInstruction(path=CONTRACTS, description="ExperimentDefinition contract")]
        return create_task(
            study, kind="research.plan",
            title=f"Plan {experiment} for {q.id}" if experiment else f"Plan an experiment for {q.id}",
            stage_item=f"plan:{q.id}:{experiment}" if experiment else f"plan:{q.id}",
            inputs=inputs, instructions=instructions,
            expected_outputs=[
                TaskOutput(path=out, description="draft ExperimentDefinition (validated on completion)"),
                TaskOutput(path=f"{study.config.paths.research}/protocols", description="protocol document(s)")],
            constraints=constraints,
            completion_checks=["the draft validates as an ExperimentDefinition and fits the budget"]
            + ([f"the draft uses hypothesis {imported[0].hypothesis_id} and origin.derived_from {imported[0].id}"]
               if imported else []),
            recovery=["fix validation errors reported by `ro task complete` and re-run it"],
            related=related)
    if kind == "implement":
        defn = study.definition(target or "")
        return create_task(
            study, kind="research.implement", title=f"Implement code for {defn.id}", stage_item=f"implement:{defn.id}",
            inputs=[ref(study, study.rel(study.definition_path(defn.id)), "experiment definition"),
                    ref(study, defn.protocol.path, "protocol")],
            instructions=[TaskInstruction(path=".claude/skills/research-implement/SKILL.md",
                                          description="ResearchOrchestra implementation skill"),
                          TaskInstruction(path=CONTRACTS, description="run-metrics contract ($RO_OUTPUT_DIR/"
                                                                      "metrics.json) and definition fields"),
                          TaskInstruction(path=f"{NR_REF}/experiment.md",
                                          description="NanoResearch coding phase (Phase 2) as code-organization "
                                                      "guidance only; Phase 1 installs/downloads and Phase 3 "
                                                      "execution are replaced by `ro run`"),
                          TaskInstruction(path=POLICY, description="scientific policy")],
            expected_outputs=[TaskOutput(path=p, description="source tree") for p in defn.source_paths]
            + [TaskOutput(path=p, description="entry point named in command.argv") for p in command_scripts(defn)]
            + ([TaskOutput(path=defn.config, description="base config passed as {config}")] if defn.config else []),
            constraints=[f"Write the code in the study ({', '.join(defn.source_paths)}), with the entry point(s) "
                         f"{', '.join(command_scripts(defn)) or 'named in command.argv'}. Do not write code, "
                         "run_all.sh, SLURM scripts, coding_output.json or manifest updates in a NanoResearch "
                         "workspace.",
                         "Keep the code as small as the definition requires; a single script is fine.",
                         "Write the run-metrics contract file (see data-contracts.md) to $RO_OUTPUT_DIR.",
                         "Never compute selection decisions on protected splits.",
                         "Do not execute full experiments here; use `ro run` afterwards. A quick smoke test "
                         "outside `ro run` is fine; its outputs are not results.",
                         "`ro run` passes {config} as resolved_config.json (base config merged with the condition's "
                         "overrides), so YAML integer keys arrive as strings: smoke-test with that JSON form."],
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


def imported_plans_for_question(study: Study, qid: str) -> list[ExperimentDefinition]:
    """Imported NanoResearch plans for this question that no definition has been derived from yet."""
    defs = study.definitions()
    derived = {(d.origin or {}).get("derived_from") for d in defs}
    out = []
    for d in defs:
        if (d.origin or {}).get("kind") != "nanoresearch_import" or d.id in derived or not d.hypothesis_id:
            continue
        try:
            if study.hypothesis(d.hypothesis_id).question_id == qid:
                out.append(d)
        except ROError:
            continue
    return out


@register_validator("research.plan")
def _v_plan(study: Study, task) -> dict:
    p = study.abs(task.related["draft"])
    problems = []
    if p.exists():
        try:
            data = read_structured(p)
            want_id = task.related.get("experiment")
            if want_id and data.get("id") != want_id:
                problems.append(f"draft must set id: {want_id} (the accepted stub this task plans)")
            data.setdefault("id", "exp-999")
            defn = ExperimentDefinition.model_validate(data)
            from researchorchestra.governance import check_definition_budget

            problems += check_definition_budget(study, defn)
            src = task.related.get("derived_from")
            if src:
                want = study.definition(src).hypothesis_id
                if defn.hypothesis_id != want:
                    problems.append(f"draft must test the imported plan's hypothesis {want}, not {defn.hypothesis_id}")
                if (defn.origin or {}).get("derived_from") != src:
                    problems.append(f"draft must declare origin.derived_from: {src}")
        except (ValidationError, AttributeError) as exc:
            problems.append(f"draft definition invalid: {exc}")
    return {"problems": problems}


@register_validator("research.implement")
def _v_impl(study: Study, task) -> dict:
    defn = study.definition(task.related["experiment"])
    from researchorchestra.runs import config_key_warnings

    return {"problems": [f"preflight: {p}" for p in preflight(study, defn)],
            "warnings": config_key_warnings(study, defn)}


def snapshot_number_values(study: Study, snap_id: str) -> list[float]:
    """Numbers an analysis may state: every cell value, and every cell's recorded unit count (an analysis must be
    able to say "over 26 object units" when the snapshot records n_units 26)."""
    values: set[float] = set()
    for t in study.snapshot(snap_id).tables:
        for c in read_json(study.snapshot_dir(snap_id) / "tables" / f"{t.id}.cells.json"):
            for v in (c.get("raw"), c.get("n_units")):
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    values.add(float(v))
    return sorted(values)


@register_validator("research.analyze")
def _v_analyze(study: Study, task) -> dict:
    p = study.abs(task.related["output"])
    values = snapshot_number_values(study, task.related["snapshot"])
    problems = []
    if p.exists():
        for i, line in enumerate(p.read_text().splitlines(), start=1):
            for n in extract_numbers(line, latex=False):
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
