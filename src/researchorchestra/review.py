"""Review findings, experiment proposals and decisions.

A review finding is a labeled judgment. A proposal is a typed plan derived from findings;
it never launches training. Accepting a proposal records a decision and creates a new
experiment definition (status ``defined`` only if the proposal carries a complete draft
definition; otherwise ``needs_definition``). Proposals that change the protected protocol,
scientific scope or budget can only be accepted by a researcher decision.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import ValidationError

from researchorchestra.errors import PolicyViolation, ROError, ValidationFailed
from researchorchestra.governance import check_definition_budget, write_decision
from researchorchestra.project import Study
from researchorchestra.schemas.records import ExperimentDefinition, ExperimentProposal, ReviewFinding
from researchorchestra.util import read_structured, utcnow


def import_findings(study: Study, path: Path, review_pass: str, reviewer: str, reviewer_kind: str,
                    manuscript_id: str | None = None, snapshot_id: str | None = None) -> list[ReviewFinding]:
    data = read_structured(path)
    items = data.get("findings") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise ValidationFailed(f"{path} must contain a non-empty 'findings' list")
    created = []
    existing = {(f.review_pass, f.text) for f in study.findings()}
    fdir = study.p("reviews") / "findings"
    with study.state.transaction("ro review import", f"import findings from {path.name}") as st:
        for raw in items:
            if not isinstance(raw, dict):
                raise ValidationFailed("each finding must be a mapping")
            if (review_pass, raw.get("text")) in existing:
                continue  # idempotent re-import
            fid = st.next_id("F")
            try:
                f = ReviewFinding(id=fid, review_pass=review_pass, reviewer=reviewer, reviewer_kind=reviewer_kind,
                                  manuscript_id=manuscript_id, snapshot_id=snapshot_id, created_at=utcnow(),
                                  **{k: v for k, v in raw.items() if k not in {"id"}})
            except ValidationError as exc:
                raise ValidationFailed(f"invalid finding {raw.get('text', '')[:60]!r}: {exc}") from None
            study.save_yaml(fdir / f"{fid}.yaml", f)
            created.append(f)
    return created


def create_proposal(study: Study, path: Path) -> ExperimentProposal:
    data = read_structured(path)
    if not isinstance(data, dict):
        raise ValidationFailed("proposal file must be a mapping")
    known = {f.id for f in study.findings()}
    missing = [f for f in data.get("motivating_findings", []) if f not in known]
    if missing:
        raise ValidationFailed(f"proposal cites unknown findings: {missing}")
    with study.state.transaction("ro proposal create", f"proposal from {path.name}") as st:
        pid = st.next_id("P")
        body = {k: v for k, v in data.items() if k not in {"id", "status", "decision_id", "resulting_experiment_id",
                                                           "created_at"}}
        try:
            prop = ExperimentProposal(id=pid, created_at=utcnow(), **body)
        except ValidationError as exc:
            raise ValidationFailed(f"invalid proposal: {exc}") from None
        if prop.draft_definition is not None:
            draft = dict(prop.draft_definition)
            draft.setdefault("id", "exp-999")
            try:
                ExperimentDefinition.model_validate(draft)
            except ValidationError as exc:
                raise ValidationFailed(f"draft_definition is not a valid ExperimentDefinition: {exc}") from None
        study.save_yaml(study.proposal_path(pid), prop)
    return prop


def decide_proposal(study: Study, pid: str, outcome: str, decided_by: str, role: str,
                    rationale: str) -> dict[str, Any]:
    path = study.proposal_path(pid)
    if not path.exists():
        raise ROError(f"unknown proposal {pid}")
    prop = ExperimentProposal.model_validate(read_structured(path))
    if prop.status != "proposed" and prop.status != "deferred":
        raise ROError(f"{pid} already decided ({prop.status})")
    protected = prop.changes_protected_protocol or prop.changes_scope or prop.exceeds_budget
    if outcome == "accepted" and protected and role != "researcher":
        raise PolicyViolation(
            f"{pid} changes the protected protocol, scope or budget; only a recorded researcher decision can accept it")
    result: dict[str, Any] = {"proposal": pid, "outcome": outcome}
    with study.state.transaction("ro proposal decide", f"{outcome} {pid}") as st:
        dec = write_decision(study, st, subject=pid, outcome=outcome, decided_by=decided_by, role=role,
                             rationale=rationale, protocol=prop.changes_protected_protocol,
                             scope=prop.changes_scope, budget=prop.exceeds_budget)
        prop.status = outcome
        prop.decision_id = dec.id
        result["decision"] = dec.id
        if outcome == "accepted":
            existing = {d.id for d in study.definitions()}
            n = 1
            while f"exp-{n:03d}" in existing:
                n += 1
            exp_id = f"exp-{n:03d}"
            origin = {"kind": "proposal", "proposal": pid, "decision": dec.id}
            if prop.draft_definition is not None:
                body = {**prop.draft_definition, "id": exp_id, "origin": origin, "status": "defined"}
                defn = ExperimentDefinition.model_validate(body)
                problems = check_definition_budget(study, defn)
                if problems and not prop.exceeds_budget:
                    raise PolicyViolation("accepted proposal's definition exceeds the budget but the proposal did not "
                                          "declare exceeds_budget: " + "; ".join(problems))
                result["status"] = "defined (not executed; run it explicitly with `ro run`)"
            else:
                defn = None
                result["status"] = "needs_definition (complete experiments/<id>/definition.yaml before running)"
            study.experiment_dir(exp_id).mkdir(parents=True, exist_ok=True)
            if defn is not None:
                study.save_yaml(study.definition_path(exp_id), defn)
            else:
                stub = {"note": f"Accepted proposal {pid}; definition must be completed by the researcher/agent.",
                        "proposal": prop.model_dump(mode="json")}
                from researchorchestra.util import atomic_write_yaml

                atomic_write_yaml(study.experiment_dir(exp_id) / "PROPOSAL_ACCEPTED.yaml", stub)
            prop.resulting_experiment_id = exp_id
            result["experiment"] = exp_id
        study.save_yaml(path, prop)
    return result
