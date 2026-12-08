"""Agent task packets.

A task packet tells the host Claude Code session exactly what to do: input artifacts
(with hashes), which pinned upstream instructions to load (with revision and hash),
expected outputs, constraints, completion checks and recovery steps. Creating a packet
puts the stage into ``awaiting_agent``; it never marks work as done. ``complete_task``
validates the produced artifacts and only then records completion (machine validation;
scientific review stays a separate, recorded judgment).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from researchorchestra.errors import ROError
from researchorchestra.project import Study
from researchorchestra.schemas.records import AgentTask, ArtifactReference, TaskInstruction, TaskOutput
from researchorchestra.state import StageItem
from researchorchestra.util import atomic_write_text, digest_obj, sha256_file, utcnow

Validator = Callable[[Study, AgentTask], dict[str, Any]]
VALIDATORS: dict[str, Validator] = {}


def register_validator(kind: str):
    def deco(fn: Validator) -> Validator:
        VALIDATORS[kind] = fn
        return fn
    return deco


def ref(study: Study, rel: str, role: str) -> ArtifactReference:
    p = study.abs(rel)
    return ArtifactReference(path=rel, sha256=sha256_file(p) if p.is_file() else None,
                             bytes=p.stat().st_size if p.is_file() else None, role=role)


def render_task_md(task: AgentTask, body: str = "") -> str:
    lines = [
        f"# Agent task {task.id}: {task.title}",
        "",
        f"- **Kind:** `{task.kind}`",
        f"- **Status:** `{task.status}` (this packet was *prepared*; the stage has not been executed)",
        f"- **Created:** {task.created_at}",
    ]
    if task.workspace:
        lines.append(f"- **Workspace:** `{task.workspace}`")
    shown = {k: v for k, v in task.related.items() if k != "packet_digest"}
    if shown:
        lines.append("- **Related:** " + ", ".join(f"{k}=`{v}`" for k, v in shown.items()))
    lines += ["", "## Instructions to load (pinned)", ""]
    for i in task.instructions:
        rev = f" @ `{i.revision[:12]}`" if i.revision else ""
        sha = f" (sha256 `{i.sha256[:16]}…`)" if i.sha256 else ""
        lines.append(f"- `{i.path}`{rev}{sha} — {i.description}")
    lines += ["", "## Input artifacts (read-only)", ""]
    for a in task.inputs:
        sha = f"sha256 `{a.sha256[:16]}…`" if a.sha256 else "no hash"
        lines.append(f"- `{a.path}` — {a.role} ({sha})")
    lines += ["", "## Expected outputs", ""]
    for o in task.expected_outputs:
        lines.append(f"- `{o.path}` — {'required' if o.required else 'optional'}; {o.description}")
    lines += ["", "## Constraints", ""] + [f"- {c}" for c in task.constraints]
    if body:
        lines += ["", body.rstrip()]
    lines += ["", "## Completion checks", ""] + [f"- {c}" for c in task.completion_checks]
    lines += ["", "## Recovery", ""] + [f"- {c}" for c in task.recovery]
    lines += ["", "When the work is done, run:", "", "```bash", f"ro task complete {task.id}", "```", ""]
    return "\n".join(lines)


def create_task(study: Study, *, kind: str, title: str, stage_item: str, depends_on: list[str] | None = None,
                workspace: str | None = None, inputs: list[ArtifactReference] | None = None,
                instructions: list[TaskInstruction] | None = None, expected_outputs: list[TaskOutput] | None = None,
                constraints: list[str] | None = None, completion_checks: list[str] | None = None,
                recovery: list[str] | None = None, related: dict | None = None, body: str = "") -> AgentTask:
    fields = dict(kind=kind, title=title, stage_item=stage_item, workspace=workspace,
                  inputs=inputs or [], instructions=instructions or [], expected_outputs=expected_outputs or [],
                  constraints=constraints or [], completion_checks=completion_checks or [],
                  recovery=recovery or [], related=related or {})
    # Digest of everything the agent will read, so a packet is reused only if it would be identical.
    packet_digest = digest_obj({k: [x.model_dump(mode="json") if hasattr(x, "model_dump") else x for x in v]
                                if isinstance(v, list) else v for k, v in fields.items()} | {"body": body})
    with study.state.transaction("ro task", f"prepare {kind}") as st:
        existing = st.items.get(stage_item)
        superseded: AgentTask | None = None
        if existing and existing.task_id and existing.status == "awaiting_agent":
            old = study.task(existing.task_id)
            if old.status == "awaiting_agent":
                if old.related.get("packet_digest") == packet_digest:
                    return old  # idempotent: one open packet per stage item
                superseded = old  # inputs, config or policy changed since it was prepared
        tid = st.next_id("T", 4)
        fields["related"] = {**fields["related"], "packet_digest": packet_digest}
        if superseded is not None:
            fields["related"]["supersedes_task"] = superseded.id
        task = AgentTask(id=tid, created_at=utcnow(), **fields)
        if superseded is not None:
            superseded.status = "superseded"
            superseded.completion = {"superseded_by": tid, "at": task.created_at,
                                     "reason": "the packet was prepared again and its content changed"}
            od = study.tasks_dir / superseded.id
            study.save_json(od / "task.json", superseded)
            old_md = (od / "TASK.md").read_text() if (od / "TASK.md").exists() else ""
            atomic_write_text(od / "TASK.md", f"> **SUPERSEDED by {tid}. Do not execute this packet;** "
                                              f"follow `.researchorchestra/tasks/{tid}/TASK.md`.\n\n" + old_md)
        d = study.tasks_dir / tid
        d.mkdir(parents=True, exist_ok=True)
        study.save_json(d / "task.json", task)
        atomic_write_text(d / "TASK.md", render_task_md(task, body))
        st.upsert(StageItem(id=stage_item, kind=f"agent:{kind}", status="awaiting_agent",
                            depends_on=depends_on or (existing.depends_on if existing else []),
                            task_id=tid, inputs={a.path: a.sha256 or "" for a in task.inputs},
                            detail={"task": tid, "title": title}))
    return task


# Task kinds whose outputs no later gate reads again: an analysis is traced to snapshot cells only when its task
# completes. Later edits of other kinds are caught elsewhere: code and configs by run fingerprints (implement),
# drafts by `ro experiment add` (plan), manuscripts by `ro audit` and the release hashes (write).
RECHECK_ON_EDIT = frozenset({"research.analyze"})


# Where the edits of a completed task of another kind are checked; `ro task complete` names it instead of claiming
# the outputs are unchanged.
CHECKED_ELSEWHERE = {
    "research.plan": "the edited draft is validated again by `ro experiment add`",
    "research.implement": "run fingerprints mark runs of edited code or configs as stale",
    "paperorchestra.write": "`ro audit` and the release hashes check the edited manuscript",
}


def changed_outputs(study: Study, task, *, any_kind: bool = False) -> list[str]:
    """Outputs of a completed task that changed or disappeared after its validation: only for RECHECK_ON_EDIT kinds,
    unless ``any_kind``."""
    if task.status != "completed" or not task.completion:
        return []
    if not any_kind and task.kind not in RECHECK_ON_EDIT:
        return []
    out = []
    for path, digest in (task.completion.get("outputs") or {}).items():
        p = study.abs(path)
        if not p.is_file() or sha256_file(p) != digest:
            out.append(path)
    return out


def complete_task(study: Study, task_id: str, *, completed_by: str = "host Claude Code session") -> dict[str, Any]:
    """Validate a task's outputs. A completed analysis whose output was edited afterwards (RECHECK_ON_EDIT) is
    validated again: the earlier completion is kept in ``completion["previous"]``, and a failed re-check sets
    ``failed_validation``."""
    task = study.task(task_id)
    if task.status in ("cancelled", "superseded"):
        return {"task": task_id, "status": task.status, "note": "already finalized; nothing to do"}
    changed: list[str] = []
    if task.status == "completed":
        changed = changed_outputs(study, task)
        if not changed:
            edited = changed_outputs(study, task, any_kind=True)
            if not edited:
                return {"task": task_id, "status": task.status,
                        "note": "already finalized; outputs unchanged since validation"}
            where = CHECKED_ELSEWHERE.get(task.kind, "this command does not re-check this kind of task")
            return {"task": task_id, "status": task.status, "edited_after_validation": edited,
                    "note": f"already finalized; edited since validation: {', '.join(edited)} ({where})"}
    previous: list[dict] = []
    if task.completion:  # earlier checks (failed ones, or a completion before an edit) stay on record
        earlier = dict(task.completion)
        previous = earlier.pop("previous", []) + [earlier]
    report: dict[str, Any] = {"task": task_id, "kind": task.kind, "checked_at": utcnow(), "problems": []}
    if changed:
        report["revalidated_changed_outputs"] = changed
    for o in task.expected_outputs:
        p = study.abs(o.path)
        if o.required and not p.exists():
            report["problems"].append(f"required output missing: {o.path}")
    for a in task.inputs:
        if a.sha256:
            p = study.abs(a.path)
            if not p.is_file():
                report["problems"].append(f"input artifact disappeared: {a.path}")
            elif sha256_file(p) != a.sha256:
                report["problems"].append(f"input artifact was modified (must stay read-only): {a.path}")
    validator = VALIDATORS.get(task.kind)
    if validator is not None:
        extra = validator(study, task)
        report["problems"] += extra.get("problems", [])
        report["kind_checks"] = extra
    outputs = {}
    for o in task.expected_outputs:
        p = study.abs(o.path)
        if p.is_file():
            outputs[o.path] = sha256_file(p)
    report["outputs"] = outputs
    report["passed"] = not report["problems"]
    task.completion = {**report, "completed_by": completed_by}
    if previous:
        task.completion["previous"] = previous
    task.status = "completed" if report["passed"] else "failed_validation"
    with study.state.transaction("ro task complete", f"complete {task_id}") as st:
        study.save_json(study.task_path(task_id), task)
        if task.stage_item:
            item = st.items.get(task.stage_item) or StageItem(id=task.stage_item, kind=f"agent:{task.kind}")
            item.status = "completed" if report["passed"] else "awaiting_agent"
            item.outputs = outputs
            item.completed_at = utcnow() if report["passed"] else None
            item.machine_validation = {"status": "passed" if report["passed"] else "failed",
                                       "at": report["checked_at"], "problems": report["problems"]}
            item.task_id = task_id
            st.upsert(item)
    return report


def cancel_task(study: Study, task_id: str, reason: str) -> AgentTask:
    task = study.task(task_id)
    if task.status == "completed":
        raise ROError(f"{task_id} is completed and cannot be cancelled")
    task.status = "cancelled"
    task.completion = {"cancelled_at": utcnow(), "reason": reason}
    with study.state.transaction("ro task cancel", f"cancel {task_id}") as st:
        study.save_json(study.task_path(task_id), task)
        if task.stage_item and task.stage_item in st.items:
            item = st.items[task.stage_item]
            item.status = "pending"
            st.upsert(item)
    return task
