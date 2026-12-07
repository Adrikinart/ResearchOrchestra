"""Recorded researcher decisions for protected changes.

A change to the agreed resource budget or to an experiment's protected evaluation
protocol requires a recorded decision. Routine work inside the accepted plan does not.
The accepted digests live in the state store as ``gov:*`` items.
"""

from __future__ import annotations

from researchorchestra.errors import PolicyViolation, ROError
from researchorchestra.project import Study
from researchorchestra.schemas.records import Decision, ExperimentDefinition
from researchorchestra.state import StageItem, State
from researchorchestra.util import digest_obj, read_structured, sha256_file, utcnow


def budget_digest(study: Study) -> str:
    return digest_obj(study.config.budget.model_dump(mode="json"))


def protocol_digest(study: Study, defn: ExperimentDefinition) -> str:
    path = study.abs(defn.protocol.path)
    file_sha = sha256_file(path) if path.exists() else None
    return digest_obj({
        "protocol": defn.protocol.model_dump(mode="json"),
        "protocol_file_sha256": file_sha,
        "split_policy": defn.dataset.split_policy.model_dump(mode="json"),
        "metrics": [m.model_dump(mode="json") for m in defn.metrics],
        "dataset_id": defn.dataset.id,
    })


def _latest_decision(study: Study, subject: str) -> Decision | None:
    ddir = study.p("reviews") / "decisions"
    found = []
    for f in ddir.glob("D-*.yaml") if ddir.is_dir() else []:
        try:
            d = Decision.model_validate(read_structured(f))
        except Exception:  # noqa: BLE001 - a malformed record is reported by ro doctor, not here
            continue
        if d.subject == subject:
            found.append(d)
    return max(found, key=lambda d: (d.at, d.id)) if found else None


def record_decision(study: Study, st: State, *, subject: str, outcome: str, decided_by: str, role: str,
                    rationale: str, protocol: bool = False, scope: bool = False, budget: bool = False,
                    fingerprint: str | None = None, recorded_by: str | None = None,
                    recorded_by_kind: str | None = None) -> tuple[Decision, bool]:
    """Write a decision record. Returns ``(decision, created)``.

    Re-entering the decision that is already the latest on the same subject (same outcome, decider, role,
    rationale, flags and fingerprint) is a no-op: the existing record is returned with ``created=False``,
    so a repeated command does not leave a duplicate.
    """
    if not rationale.strip():
        raise ROError("a decision requires a rationale")
    if recorded_by is not None and not recorded_by.strip():
        raise ROError("--recorded-by needs a name")
    if recorded_by and recorded_by_kind not in ("human", "agent"):
        raise ROError("--recorded-by-kind must be human or agent")
    last = _latest_decision(study, subject)
    if last is not None and (last.outcome, last.decided_by, last.role, last.rationale.strip(),
                             last.changes_protected_protocol, last.changes_scope, last.changes_budget,
                             last.fingerprint) == (outcome, decided_by, role, rationale.strip(), protocol, scope,
                                                   budget, fingerprint):
        return last, False
    did = st.next_id("D")
    dec = Decision(id=did, subject=subject, outcome=outcome, decided_by=decided_by, role=role,
                   rationale=rationale, at=utcnow(), changes_protected_protocol=protocol,
                   changes_scope=scope, changes_budget=budget, fingerprint=fingerprint,
                   recorded_by=recorded_by or None, recorded_by_kind=recorded_by_kind if recorded_by else None)
    path = study.p("reviews") / "decisions" / f"{did}.yaml"
    study.save_yaml(path, dec)
    return dec, True


def write_decision(study: Study, st: State, **kw) -> Decision:
    """Backward-compatible wrapper of :func:`record_decision` returning only the decision."""
    return record_decision(study, st, **kw)[0]


def accept_budget(study: Study, st: State, decided_by: str, rationale: str, role: str = "researcher",
                  recorded_by: str | None = None, recorded_by_kind: str | None = None) -> Decision:
    if role != "researcher":
        raise PolicyViolation("budget changes require a researcher decision (role=researcher)")
    dec = write_decision(study, st, subject="budget", outcome="accepted", decided_by=decided_by, role=role,
                         rationale=rationale, budget=True, fingerprint=budget_digest(study),
                         recorded_by=recorded_by, recorded_by_kind=recorded_by_kind)
    st.upsert(StageItem(id="gov:budget", kind="governance", status="completed", fingerprint=budget_digest(study),
                        completed_at=utcnow(), detail={"decision": dec.id}))
    return dec


def accept_protocol(study: Study, st: State, defn: ExperimentDefinition, decided_by: str, rationale: str,
                    role: str = "researcher", recorded_by: str | None = None,
                    recorded_by_kind: str | None = None) -> Decision:
    if role != "researcher":
        raise PolicyViolation("protected protocol changes require a researcher decision (role=researcher)")
    dec = write_decision(study, st, subject=f"{defn.id}:protocol", outcome="accepted", decided_by=decided_by,
                         role=role, rationale=rationale, protocol=True, fingerprint=protocol_digest(study, defn),
                         recorded_by=recorded_by, recorded_by_kind=recorded_by_kind)
    st.upsert(StageItem(id=f"gov:protocol:{defn.id}", kind="governance", status="completed",
                        fingerprint=protocol_digest(study, defn), completed_at=utcnow(),
                        detail={"decision": dec.id}))
    return dec


def check_budget(study: Study, st: State) -> None:
    item = st.items.get("gov:budget")
    if item is None:
        raise PolicyViolation("no accepted resource budget is recorded",
                              hint="ro decide budget --by <name> --rationale <text>")
    if item.fingerprint != budget_digest(study):
        raise PolicyViolation(
            "the resource budget in researchorchestra.yaml differs from the last accepted budget",
            hint="record a researcher decision: ro decide budget --by <name> --rationale <text>")


def check_protocol(study: Study, st: State, defn: ExperimentDefinition) -> None:
    """First execution freezes the protocol; later changes need a recorded decision."""
    key = f"gov:protocol:{defn.id}"
    item = st.items.get(key)
    current = protocol_digest(study, defn)
    if item is None:
        st.upsert(StageItem(id=key, kind="governance", status="completed", fingerprint=current,
                            completed_at=utcnow(), detail={"frozen_on_first_execution": True}))
        return
    if item.fingerprint != current:
        raise PolicyViolation(
            f"the protected evaluation protocol of {defn.id} (protocol document, split policy, metric definitions "
            "or dataset id) changed after execution started",
            hint=f"record a researcher decision: ro decide protocol {defn.id} --by <name> --rationale <text>")


def check_definition_budget(study: Study, defn: ExperimentDefinition) -> list[str]:
    b = study.config.budget
    problems = []
    if len(defn.seeds) > b.max_seeds_per_condition:
        problems.append(f"{len(defn.seeds)} seeds exceed budget.max_seeds_per_condition={b.max_seeds_per_condition}")
    if defn.resources.timeout_seconds > b.max_run_timeout_seconds:
        problems.append(f"timeout {defn.resources.timeout_seconds}s exceeds budget.max_run_timeout_seconds="
                        f"{b.max_run_timeout_seconds}")
    n_runs = len(defn.seeds) * len(defn.conditions)
    if n_runs > b.max_runs_per_experiment:
        problems.append(f"{n_runs} runs exceed budget.max_runs_per_experiment={b.max_runs_per_experiment}")
    if defn.resources.device == "gpu" and not b.allow_gpu:
        problems.append("GPU execution requested but budget.allow_gpu is false")
    return problems
