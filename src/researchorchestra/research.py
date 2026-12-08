"""Recording research questions, hypotheses and experiment definitions."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, get_args

from pydantic import ValidationError

from researchorchestra.errors import ROError, ValidationFailed
from researchorchestra.governance import check_definition_budget
from researchorchestra.project import Study, load_model
from researchorchestra.schemas.records import (
    ExperimentDefinition,
    Hypothesis,
    ResearchQuestion,
    ReviewFinding,
)
from researchorchestra.state import StageItem, State
from researchorchestra.util import read_structured, utcnow

_EXP_ID = re.compile(r"^exp-(\d+)$")

# counter prefix -> (study path key, sub-directory, file pattern); used to reconcile counters with the records
# that exist on disk, so that `State.next_id` never issues an id whose record file is already there.
COUNTED_RECORDS: dict[str, tuple[str, str, re.Pattern]] = {
    "q": ("research", "questions", re.compile(r"^q-(\d+)\.yaml$")),
    "h": ("research", "hypotheses", re.compile(r"^h-(\d+)\.yaml$")),
    "F": ("reviews", "findings", re.compile(r"^F-(\d+)\.yaml$")),
    "P": ("reviews", "proposals", re.compile(r"^P-(\d+)\.yaml$")),
    "D": ("reviews", "decisions", re.compile(r"^D-(\d+)\.yaml$")),
}


def _highest_experiment_number(study: Study) -> int:
    nums = [int(m.group(1)) for d in study.definitions() if (m := _EXP_ID.match(d.id))]
    root = study.p("experiments")
    if root.is_dir():
        nums += [int(m.group(1)) for c in root.iterdir() if c.is_dir() and (m := _EXP_ID.match(c.name))]
    return max(nums, default=0)


def allocate_experiment_id(study: Study, st: State) -> str:
    """Next free ``exp-NNN``: above the state counter, every definition and every ``experiments/exp-NNN``
    folder (including accepted-proposal stubs without a definition). Advances the counter."""
    n = max(st.counters.get("exp", 0), _highest_experiment_number(study)) + 1
    st.counters["exp"] = n
    return f"exp-{n:03d}"


def reconcile_counters(study: Study, st: State) -> list[dict]:
    """Raise lagging id counters to the highest record that exists on disk (never lowers a counter)."""
    changes = []
    highest = {"exp": _highest_experiment_number(study)}
    for prefix, (key, sub, rx) in COUNTED_RECORDS.items():
        d = study.p(key) / sub
        highest[prefix] = max((int(m.group(1)) for f in d.glob("*.yaml") if (m := rx.match(f.name))), default=0) \
            if d.is_dir() else 0
    tdir = study.tasks_dir
    highest["T"] = max((int(m.group(1)) for c in tdir.iterdir() if c.is_dir() and (m := re.match(r"^T-(\d+)$", c.name))),
                       default=0) if tdir.is_dir() else 0
    for prefix, n in sorted(highest.items()):
        if n > st.counters.get(prefix, 0):
            changes.append({"counter": prefix, "from": st.counters.get(prefix, 0), "to": n})
            st.counters[prefix] = n
    return changes


def add_question(study: Study, text: str, motivation: str = "", scope: str = "",
                 expected_contribution: str = "", origin: dict | None = None) -> ResearchQuestion:
    with study.state.transaction("ro question add", "add question") as st:
        qid = st.next_id("q")
        q = ResearchQuestion(id=qid, text=text, motivation=motivation, scope=scope,
                             expected_contribution=expected_contribution, created_at=utcnow(),
                             origin=origin or {"kind": "manual"})
        study.save_yaml(study.p("research") / "questions" / f"{qid}.yaml", q)
    return q


def add_hypothesis(study: Study, statement: str, question_id: str | None = None, rationale: str = "",
                   predictions: list[str] | None = None, exploratory: bool = False,
                   origin: dict | None = None, upstream_metadata: dict | None = None,
                   status: str = "active") -> Hypothesis:
    if question_id:
        study.question(question_id)
    with study.state.transaction("ro hypothesis add", "add hypothesis") as st:
        hid = st.next_id("h")
        h = Hypothesis(id=hid, question_id=question_id, statement=statement, rationale=rationale,
                       predictions=predictions or [], analysis_kind="exploratory" if exploratory else "confirmatory",
                       created_at=utcnow(), origin=origin or {"kind": "manual"},
                       upstream_metadata=upstream_metadata, status=status)
        study.save_yaml(study.p("research") / "hypotheses" / f"{hid}.yaml", h)
    return h


def validate_definition_data(study: Study, data: dict[str, Any]) -> tuple[ExperimentDefinition, list[str]]:
    try:
        defn = ExperimentDefinition.model_validate(data)
    except ValidationError as exc:
        raise ValidationFailed(f"invalid experiment definition:\n{exc}") from None
    warnings = []
    try:
        study.hypothesis(defn.hypothesis_id)
    except ROError:
        warnings.append(f"hypothesis {defn.hypothesis_id} is not recorded (ro hypothesis add)")
    warnings += [f"budget: {p}" for p in check_definition_budget(study, defn)]
    if not study.abs(defn.protocol.path).is_file():
        warnings.append(f"protocol document {defn.protocol.path} does not exist yet")
    if not study.abs(defn.dataset.manifest).is_file():
        warnings.append(f"dataset manifest {defn.dataset.manifest} does not exist yet (ro data register)")
    from researchorchestra.runs import config_key_warnings

    warnings += config_key_warnings(study, defn)
    return defn, warnings


def accepted_stub(study: Study, exp_id: str) -> dict[str, Any] | None:
    """The accepted proposal behind an experiment stub that has no definition yet, if any."""
    stub = study.experiment_dir(exp_id) / "PROPOSAL_ACCEPTED.yaml"
    if not stub.is_file():
        return None
    prop = (read_structured(stub) or {}).get("proposal") or {}
    return {"experiment": exp_id, "proposal": prop.get("id"), "decision": prop.get("decision_id"),
            "title": prop.get("title", ""), "has_definition": study.definition_path(exp_id).exists()}


def add_experiment(study: Study, path: Path) -> tuple[ExperimentDefinition, list[str]]:
    data = read_structured(path)
    if not isinstance(data, dict):
        raise ValidationFailed(f"{path} must contain a mapping")
    with study.state.transaction("ro experiment add", f"add {path.name}") as st:
        if not data.get("id"):
            data["id"] = allocate_experiment_id(study, st)
        elif study.definition_path(data["id"]).exists():
            raise ROError(f"{data['id']} already exists",
                          hint="edit experiments/<id>/definition.yaml directly (changes make affected runs stale)")
        elif m := _EXP_ID.match(str(data["id"])):
            st.counters["exp"] = max(st.counters.get("exp", 0), int(m.group(1)))
        stub = accepted_stub(study, str(data["id"]))
        if stub is not None:  # fill the stub an accepted proposal left; keep the link to that decision
            origin = data.get("origin") or {}
            want = {"kind": "proposal", "proposal": stub["proposal"], "decision": stub["decision"]}
            if origin.get("kind") in (None, "manual"):
                data["origin"] = {**origin, **want}
            elif origin.get("kind") == "proposal" and origin.get("proposal") != stub["proposal"]:
                raise ValidationFailed(f"{data['id']} is the stub of {stub['proposal']}, but the definition's "
                                       f"origin names {origin.get('proposal')}")
        defn, warnings = validate_definition_data(study, data)
        study.experiment_dir(defn.id).mkdir(parents=True, exist_ok=True)
        study.save_yaml(study.definition_path(defn.id), defn)
    return defn, warnings


# ======================================================================= record status changes

_STATUS_TARGETS: dict[str, tuple[type, str, str]] = {
    "question": (ResearchQuestion, "research", "questions"),
    "hypothesis": (Hypothesis, "research", "hypotheses"),
    "finding": (ReviewFinding, "reviews", "findings"),
    "experiment": (ExperimentDefinition, "experiments", ""),
}


def allowed_statuses(kind: str) -> tuple[str, ...]:
    if kind == "experiment":  # needs_definition is set by ro, never by hand
        return ("defined", "retired")
    model = _STATUS_TARGETS[kind][0]
    return get_args(model.model_fields["status"].annotation)


def _record_path(study: Study, kind: str, rid: str) -> Path:
    if kind == "experiment":
        return study.definition_path(rid)
    _, key, sub = _STATUS_TARGETS[kind]
    return study.p(key) / sub / f"{rid}.yaml"


def set_record_status(study: Study, kind: str, changes: list[dict], by: str, by_kind: str) -> list[dict]:
    """Change the status of questions, hypotheses or review findings.

    ``changes`` is a list of ``{"id", "status", "rationale"}``. Every change is a labeled judgment: it is
    appended to the record's ``status_history`` (never overwritten) and recorded as a state item, so it
    appears in ``history.jsonl``. All records are checked before any is written. A change to the current
    status is reported as unchanged and not recorded.
    """
    if kind not in _STATUS_TARGETS:
        raise ROError(f"unknown record kind {kind}", hint="question | hypothesis | finding")
    if by_kind not in ("human", "agent"):
        raise ROError(f"--kind must be human or agent, not {by_kind!r}")
    if not by.strip():
        raise ROError("--by is required (who records the change)")
    if not changes:
        raise ROError("no change given")
    model = _STATUS_TARGETS[kind][0]
    allowed = allowed_statuses(kind)
    loaded = []
    for ch in changes:
        rid, status, rationale = ch.get("id"), ch.get("status"), (ch.get("rationale") or "").strip()
        if status not in allowed:
            raise ROError(f"{rid}: status {status!r} is not one of {list(allowed)}")
        if not rationale:
            raise ROError(f"{rid}: a rationale is required")
        path = _record_path(study, kind, rid)
        if not path.is_file():
            raise ROError(f"{kind} {rid} not found ({study.rel(path)})")
        rec = load_model(model, path)
        if kind == "experiment" and status == "retired":
            from researchorchestra.evidence import snapshot_freshness

            snaps = study.snapshots()
            holding = [sn.id for sn in snaps if any(e.id == rid for e in sn.experiments)
                       and snapshot_freshness(study, sn, snaps)["current"]]
            if holding:
                raise ROError(f"{rid} is in current snapshot(s) {holding}; retire it once they are superseded")
        loaded.append((path, rec, status, rationale))
    out = []
    with study.state.transaction(f"ro {kind} status", f"{kind} status: " + ", ".join(
            f"{rec.id}->{status}" for _, rec, status, _ in loaded)) as st:
        for path, rec, status, rationale in loaded:
            if rec.status == status:
                out.append({"id": rec.id, "status": status, "unchanged": True})
                continue
            entry = {"at": utcnow(), "from": rec.status, "to": status, "by": by, "kind": by_kind,
                     "rationale": rationale}
            rec.status_history = [*rec.status_history, entry]
            rec.status = status
            study.save_yaml(path, rec)
            prev = st.items.get(f"status:{rec.id}")
            st.upsert(StageItem(id=f"status:{rec.id}", kind=f"{kind}_status", status="completed",
                                completed_at=entry["at"],
                                detail={"record": study.rel(path), "changes": [
                                    *((prev.detail.get("changes") or []) if prev else []), entry]}))
            out.append({"id": rec.id, **entry})
    return out
