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


_AMEND_LOCKED = {"id", "status", "decision_id", "resulting_experiment_id", "created_at", "amendments", "schema_version"}


def amend_proposal(study: Study, pid: str, path: Path, by: str, kind: str, reason: str) -> dict[str, Any]:
    """Change fields of an undecided proposal. Each amendment keeps the earlier values of the fields it changes."""
    if kind not in ("human", "agent"):
        raise ROError("--kind must be human or agent")
    if not by.strip() or not reason.strip():
        raise ROError("an amendment requires --by and --reason")
    ppath = study.proposal_path(pid)
    if not ppath.exists():
        raise ROError(f"unknown proposal {pid}")
    changes = read_structured(path)
    if not isinstance(changes, dict) or not changes:
        raise ValidationFailed("the amendment file must be a non-empty mapping of proposal fields")
    locked = sorted(set(changes) & _AMEND_LOCKED)
    if locked:
        raise ValidationFailed(f"these fields cannot be amended: {locked}")
    with study.state.transaction("ro proposal amend", f"amend {pid}: {reason[:80]}"):
        prop = ExperimentProposal.model_validate(read_structured(ppath))
        if prop.status not in ("proposed", "deferred"):
            raise ROError(f"{pid} is already decided ({prop.status}); write a new proposal instead")
        known = {f.id for f in study.findings()}
        missing = [f for f in changes.get("motivating_findings", []) if f not in known]
        if missing:
            raise ValidationFailed(f"proposal cites unknown findings: {missing}")
        before = prop.model_dump(mode="json")
        unknown = sorted(set(changes) - set(before))
        if unknown:
            raise ValidationFailed(f"unknown proposal fields: {unknown}")
        previous = {k: before[k] for k in changes if before[k] != changes[k]}
        if not previous:
            return {"proposal": pid, "unchanged": True, "changed": []}
        body = {**before, **changes}
        try:
            new = ExperimentProposal.model_validate(body)
        except ValidationError as exc:
            raise ValidationFailed(f"invalid amended proposal: {exc}") from None
        if new.draft_definition is not None:
            draft = dict(new.draft_definition)
            draft.setdefault("id", "exp-999")
            try:
                ExperimentDefinition.model_validate(draft)
            except ValidationError as exc:
                raise ValidationFailed(f"draft_definition is not a valid ExperimentDefinition: {exc}") from None
        new.amendments = [*prop.amendments, {"at": utcnow(), "by": by, "kind": kind, "reason": reason,
                                              "previous": previous}]
        study.save_yaml(ppath, new)
    return {"proposal": pid, "unchanged": False, "changed": sorted(previous), "amendment": len(new.amendments)}


def link_findings(study: Study, finding_ids: list[str], manuscript: str | None, snapshot: str | None, by: str,
                  kind: str, rationale: str) -> list[dict[str, Any]]:
    """Set the manuscript and/or snapshot a finding is about (all or nothing, with a recorded history)."""
    if kind not in ("human", "agent"):
        raise ROError("--kind must be human or agent")
    if not manuscript and not snapshot:
        raise ROError("give --manuscript and/or --snapshot")
    if not by.strip() or not rationale.strip():
        raise ROError("a link requires --by and --rationale")
    if manuscript and not (study.manuscript_dir(manuscript) / "ro" / "export_manifest.json").exists():
        raise ROError(f"unknown manuscript {manuscript}")
    if snapshot and snapshot not in {s.id for s in study.snapshots()}:
        raise ROError(f"unknown snapshot {snapshot}")
    fdir = study.p("reviews") / "findings"
    by_id = {f.id: f for f in study.findings()}
    missing = [i for i in finding_ids if i not in by_id]
    if missing or not finding_ids:
        raise ROError(f"unknown findings: {missing or '(none given)'}")
    rows = []
    with study.state.transaction("ro review link", f"link {','.join(finding_ids)} -> "
                                                   f"{manuscript or ''}{'/' if manuscript and snapshot else ''}"
                                                   f"{snapshot or ''}"):
        for fid in finding_ids:
            f = by_id[fid]
            changed = []
            for field, value in (("manuscript_id", manuscript), ("snapshot_id", snapshot)):
                if value and getattr(f, field) != value:
                    f.link_history.append({"at": utcnow(), "field": field, "from": getattr(f, field), "to": value,
                                           "by": by, "kind": kind, "rationale": rationale})
                    setattr(f, field, value)
                    changed.append(field)
            if changed:
                study.save_yaml(fdir / f"{fid}.yaml", f)
            rows.append({"id": fid, "changed": changed, "manuscript_id": f.manuscript_id,
                         "snapshot_id": f.snapshot_id})
    return rows


def decide_proposal(study: Study, pid: str, outcome: str, decided_by: str, role: str,
                    rationale: str, recorded_by: str | None = None,
                    recorded_by_kind: str | None = None) -> dict[str, Any]:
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
                             scope=prop.changes_scope, budget=prop.exceeds_budget, recorded_by=recorded_by,
                             recorded_by_kind=recorded_by_kind)
        prop.status = outcome
        prop.decision_id = dec.id
        result["decision"] = dec.id
        if outcome == "accepted":
            from researchorchestra.research import allocate_experiment_id

            exp_id = allocate_experiment_id(study, st)  # skips stubs of earlier accepted proposals too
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
