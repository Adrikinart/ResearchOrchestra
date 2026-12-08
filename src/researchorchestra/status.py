"""Project status, staleness propagation and resume.

``resume`` never re-executes completed work. It reconciles interrupted attempts with
their recorded process identity, adopts artifacts that were atomically published but not
yet recorded (a crash between publish and state update), removes unpublished staging
directories, marks stale work, and lists the next valid actions.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from researchorchestra.errors import ROError
from researchorchestra.evidence import snapshot_freshness, verify_snapshot
from researchorchestra.governance import latest_decision
from researchorchestra.project import Study
from researchorchestra.runs import experiment_summary, missing_code, plan_runs, reconcile, stale_reason
from researchorchestra.state import StageItem
from researchorchestra.tasks import changed_outputs
from researchorchestra.upstream import verify_study_install
from researchorchestra.util import make_writable, read_json, sha256_file, utcnow


def _manuscripts(study: Study) -> list[dict]:
    out = []
    for em_path in sorted(study.p("manuscript").glob("ms-*/ro/export_manifest.json")):
        out.append(read_json(em_path))
    return out


def project_status(study: Study) -> dict[str, Any]:
    st = study.state.read()
    snaps = study.snapshots()
    snap_info = []
    for s in snaps:
        fr = snapshot_freshness(study, s, snaps)
        item = st.items.get(f"snapshot:{s.id}")
        snap_info.append({"id": s.id, "created_at": s.created_at, "experiments": [e.id for e in s.experiments],
                          "current": fr["current"], "stale_reasons": fr["stale_reasons"],
                          "superseded_by": fr["superseded_by"], "active": st.active_snapshot == s.id,
                          "artifact_validation": (item.machine_validation or {}).get("status") if item else "unrecorded",
                          "scientific_review": (item.scientific_review or {}).get("status") if item else "unrecorded"})
    current_snaps = {s["id"] for s in snap_info if s["current"]}
    try:
        install = verify_study_install(study.root)
    except Exception as exc:  # lock missing etc.
        install = {"error": str(exc)}
    po_installed = install.get("paperorchestra", {}).get("commit") if isinstance(install, dict) else None
    ms_info = []
    for em in _manuscripts(study):
        ms = em["manuscript_id"]
        w = st.items.get(f"manuscript:{ms}:write")
        a = st.items.get(f"manuscript:{ms}:audit")
        r = st.items.get(f"manuscript:{ms}:release")
        ms_info.append({
            "id": ms, "snapshot": em["snapshot_id"], "uses_current_snapshot": em["snapshot_id"] in current_snaps,
            "uses_active_snapshot": em["snapshot_id"] == st.active_snapshot,
            "paperorchestra_revision": em["paperorchestra"]["commit"],
            "integration_revision_current": po_installed == em["paperorchestra"]["commit"],
            "writing": w.status if w else "not prepared", "writing_task": w.task_id if w else None,
            "audit": (a.machine_validation or {}).get("summary") if a else None,
            "release": (r.detail or {}).get("status") if r else None,
        })
    exps = []
    for d in study.definitions():
        summ = experiment_summary(study, d)
        stale = []
        for p in plan_runs(study, d):
            if p.status != "stale":
                continue
            item = st.items.get(f"run:{d.id}/{p.run_key}")
            recorded = item.inputs if item and item.inputs else {}
            stale.append({"run": p.run_key, "reason": stale_reason(recorded, p.parts) if recorded
                          else "inputs changed since the last valid attempt"})
        summ["stale_runs"] = stale
        dec = latest_decision(study, f"{d.id}:protocol")
        summ["protocol_decision"] = dec.id if dec else None
        exps.append(summ)
    tasks = []
    for t in study.tasks():
        rel = t.related or {}
        entry = {"id": t.id, "kind": t.kind, "title": t.title, "status": t.status,
                 "subject": rel.get("snapshot") or rel.get("subject"),
                 "packet": study.rel(study.tasks_dir / t.id / "TASK.md")}
        changed = changed_outputs(study, t)
        if changed:
            entry["outputs_changed_since_validation"] = changed
        tasks.append(entry)
    props = [{"id": p.id, "title": p.title, "status": p.status, "experiment": p.resulting_experiment_id}
             for p in study.proposals()]
    records = {}
    for name, recs in (("questions", study.questions()), ("hypotheses", study.hypotheses()),
                       ("findings", study.findings())):
        counts: dict[str, int] = {}
        for r in recs:
            counts[r.status] = counts.get(r.status, 0) + 1
        records[name] = dict(sorted(counts.items()))
    status = {
        "study": str(study.root), "project": study.config.project.model_dump(), "state_revision": st.revision,
        "active_snapshot": st.active_snapshot, "experiments": exps, "snapshots": snap_info,
        "manuscripts": ms_info, "tasks": tasks, "proposals": props, "records": records, "integrations": install,
        "uncommitted_journal_entries": len(study.state.uncommitted_journal_entries()),
    }
    from researchorchestra.research import accepted_stub

    stubs = []
    for p in study.proposals():
        if p.status == "accepted" and p.resulting_experiment_id:
            stub = accepted_stub(study, p.resulting_experiment_id)
            if stub is not None and not stub["has_definition"]:
                stubs.append(stub)
    status["definition_stubs"] = stubs
    status["next_actions"] = next_actions(study, status)
    return status


def _nanoresearch_chain_actions(study: Study, s: dict) -> list[str]:
    """Suggest the next Claude-mediated NanoResearch step per workspace (ideation -> planning -> import)."""
    stages: dict[str, dict[str, str]] = {}
    for t in s["tasks"]:
        if t["kind"].startswith("nanoresearch.") and t["status"] in ("completed", "awaiting_agent", "failed_validation"):
            rel = study.task(t["id"]).related
            if rel.get("workspace") and rel.get("stage"):
                stages.setdefault(rel["workspace"], {})[rel["stage"]] = t["status"]
    if not stages:
        return []
    imported = {read_json(p).get("source_workspace")
                for p in (study.ro_dir / "imports" / "nanoresearch").glob("*/*/import_manifest.json")}
    acts = []
    for ws, done in stages.items():
        if done.get("ideation") == "completed" and "planning" not in done:
            acts.append(f"NanoResearch ideation is done: `ro nanoresearch prepare planning --workspace {ws}`, "
                        "then `/research-task <new task id>` in Claude Code")
        if done.get("planning") == "completed" and ws not in imported:
            acts.append(f"NanoResearch planning is done: `ro nanoresearch import {ws}` "
                        "(records the blueprint with provenance; nothing is executed)")
    return acts


def next_actions(study: Study, s: dict) -> list[str]:
    acts: list[str] = []
    if s["uncommitted_journal_entries"]:
        acts.append("inspect .researchorchestra/history.jsonl: a transaction did not commit (state was kept)")
    for t in s["tasks"]:
        if t["status"] in ("awaiting_agent", "failed_validation"):
            acts.append(f"agent task {t['id']} ({t['kind']}) is {t['status']}: follow {t['packet']}, "
                        f"then `ro task complete {t['id']}`")
        elif t.get("outputs_changed_since_validation"):
            acts.append(f"`ro task complete {t['id']}` ({t['kind']}): edited after validation, check again: "
                        + ", ".join(t["outputs_changed_since_validation"]))
    acts += _nanoresearch_chain_actions(study, s)
    snapped = set()
    for sn in s["snapshots"]:
        if sn["current"]:
            snapped |= set(sn["experiments"])
    derived = {(d.origin or {}).get("derived_from") for d in study.definitions()}
    for e in s["experiments"]:
        if e["status"] == "retired":
            continue  # recorded as retired (ro experiment set-status); nothing to run or freeze
        runs = e["runs"]
        todo = {k: v for k, v in runs.items() if k in ("pending", "stale", "failed")}
        if e.get("origin") == "nanoresearch_import" and e["id"] in derived:
            continue  # a runnable definition was derived from this imported plan
        if e.get("origin") == "nanoresearch_import" and (todo or e["status"] == "needs_definition"):
            acts.append(f"{e['id']} is an imported NanoResearch plan (never executed by ro): write a runnable "
                        f"definition from it with `/research-plan` (ro task prepare plan <question-id>)")
        elif e["status"] == "needs_definition":
            acts.append(f"complete the definition of {e['id']}")
        elif todo and missing_code(study, study.definition(e["id"])):
            acts.append(f"{e['id']} has no code yet ({', '.join(missing_code(study, study.definition(e['id'])))} "
                        f"missing): `ro task prepare implement {e['id']}`, then `/research-implement {e['id']}` "
                        "in Claude Code")
        elif todo:
            note = ""
            if not e.get("protocol_decision") and not runs.get("done"):
                note = (f"; no protocol decision is recorded, so the first run freezes the protocol as it is: if the "
                        f"protocol asks for the researcher's decision, record `ro decide protocol {e['id']}` first")
            acts.append(f"`ro run {e['id']}` ({', '.join(f'{v} {k}' for k, v in todo.items())}){note}")
        elif runs.get("done") == e["total_runs"] and e["id"] not in snapped:
            on_active = [m["id"] for m in s["manuscripts"] if m["uses_active_snapshot"]]
            if on_active:
                acts.append(f"`ro evidence freeze {e['id']} --keep-active` (all runs complete, no current snapshot; "
                            f"--keep-active keeps {s['active_snapshot']} active for {', '.join(on_active)}: "
                            "a plain freeze makes the new snapshot active and their release check fails R3)")
            else:
                acts.append(f"`ro evidence freeze {e['id']}` (all runs complete, no current snapshot)")
    for e in s["experiments"]:
        if e["status"] != "retired" and e["runs"].get("done") and not e.get("protocol_decision"):
            acts.append(f"{e['id']}: its protocol was frozen on its first run and no researcher decision is recorded: "
                        f"`ro decide protocol {e['id']} --by ... --rationale ...` (researcher judgment; finished runs "
                        "stay valid while the protocol is unchanged)")
    task_kinds: dict[str, dict[str, set]] = {}
    for t in s["tasks"]:
        if t.get("subject"):
            task_kinds.setdefault(t["subject"], {}).setdefault(t["status"], set()).add(t["kind"])
    for sn in s["snapshots"]:
        if not sn["current"]:
            continue
        kinds = task_kinds.get(sn["id"], {})
        done = kinds.get("completed", set())
        pending = kinds.get("awaiting_agent", set()) | kinds.get("failed_validation", set())
        if "research.analyze" not in done | pending:
            acts.append(f"`ro task prepare analyze {sn['id']}` (current snapshot without an analysis)")
        elif "research.analyze" in done and "review.methodology" not in done | pending:
            acts.append(f"`ro task prepare review-methodology {sn['id']}` (analysed; no methodology review pass)")
        if sn["scientific_review"] in ("not_reviewed", None):
            acts.append(f"record a scientific review: `ro evidence review {sn['id']} --verdict ... --reviewer ... "
                        "--rationale ...` (researcher judgment" + ("" if sn["active"] else
                                                                 "; a current snapshot, not the active one") + ")")
        if sn["active"] and sn["current"] and not any(m["snapshot"] == sn["id"] for m in s["manuscripts"]):
            acts.append(f"`ro manuscript export --snapshot {sn['id']}`")
    for m in s["manuscripts"]:
        if not m["uses_current_snapshot"]:
            continue
        if m["writing"] == "completed" and not m["audit"]:
            acts.append(f"`ro audit claims {m['id']}` then `ro audit release {m['id']}`")
    for p in s["proposals"]:
        if p["status"] == "proposed":
            acts.append(f"decide proposal {p['id']}: `ro proposal decide {p['id']} --accept|--reject ...`")
    for stub in s.get("definition_stubs", []):
        acts.append(f"complete the definition of {stub['experiment']} (accepted {stub['proposal']}, "
                    f"{stub['decision']}): plan it with `/research-plan` (protocol, hypothesis, dataset; "
                    f"`ro task prepare plan <question> --experiment {stub['experiment']}` when the question has "
                    f"several stubs), then `ro experiment add <definition.yaml>` with `id: {stub['experiment']}`")
    return acts or ["nothing pending"]


def refresh_staleness(study: Study) -> list[dict]:
    changes = []
    snaps = study.snapshots()
    with study.state.transaction("ro resume", "refresh staleness") as st:
        for s in snaps:
            item = st.items.get(f"snapshot:{s.id}")
            if item is None:
                continue
            fr = snapshot_freshness(study, s, snaps)
            if not fr["current"] and item.status == "completed":
                item.status = "stale"
                item.stale_reason = "; ".join(fr["stale_reasons"] or [f"superseded by {fr['superseded_by']}"])
                st.upsert(item)
                changes.append({"item": item.id, "now": "stale", "reason": item.stale_reason})
            elif fr["current"] and item.status == "stale":
                item.status = "completed"
                item.stale_reason = None
                st.upsert(item)
                changes.append({"item": item.id, "now": "completed (inputs restored)"})
        for em in _manuscripts(study):
            ms = em["manuscript_id"]
            item = st.items.get(f"manuscript:{ms}:export")
            if item is None:
                continue
            snap_item = st.items.get(f"snapshot:{em['snapshot_id']}")
            if snap_item and snap_item.status == "stale" and item.status == "completed":
                item.status = "stale"
                item.stale_reason = f"snapshot {em['snapshot_id']} is stale or superseded (manuscript preserved)"
                st.upsert(item)
                changes.append({"item": item.id, "now": "stale", "reason": item.stale_reason})
    return changes


def adopt_orphans(study: Study) -> list[dict]:
    """Register snapshots/manuscripts published by rename whose state update was lost, and
    remove unpublished staging directories."""
    actions = []
    with study.state.transaction("ro resume", "adopt orphans") as st:
        for base in (study.p("evidence"), study.p("manuscript")):
            if not base.exists():
                continue
            for staging in sorted(base.glob(".staging-*")):
                make_writable(staging)
                shutil.rmtree(staging, ignore_errors=True)
                actions.append({"removed_unpublished_staging": study.rel(staging)})
        for s in study.snapshots():
            iid = f"snapshot:{s.id}"
            if iid in st.items:
                continue
            ver = verify_snapshot(study, s.id)
            if not ver["ok"]:
                actions.append({"snapshot": s.id, "adopted": False, "problems": ver["problems"]})
                continue
            n = int(s.id.split("-")[1])
            st.counters["ev"] = max(st.counters.get("ev", 0), n)
            st.upsert(StageItem(id=iid, kind="evidence_snapshot", status="completed", fingerprint=s.content_digest,
                                completed_at=s.created_at,
                                machine_validation={"status": "passed", "at": utcnow(), "note": "adopted on resume"},
                                scientific_review={"status": "not_reviewed"},
                                detail={"experiments": [e.id for e in s.experiments], "adopted": True}))
            st.active_snapshot = st.active_snapshot or s.id
            actions.append({"snapshot": s.id, "adopted": True})
        for em in _manuscripts(study):
            ms = em["manuscript_id"]
            iid = f"manuscript:{ms}:export"
            if iid in st.items:
                continue
            n = int(ms.split("-")[1])
            st.counters["ms"] = max(st.counters.get("ms", 0), n)
            st.upsert(StageItem(id=iid, kind="paperorchestra_export", status="completed",
                                depends_on=[f"snapshot:{em['snapshot_id']}"], fingerprint=em["export_digest"],
                                completed_at=em["created_at"], outputs=em["inputs"],
                                machine_validation={"status": "passed", "note": "adopted on resume"},
                                detail={"snapshot": em["snapshot_id"], "adopted": True}))
            actions.append({"manuscript": ms, "adopted": True,
                            "note": "writing task not re-created automatically; run `ro manuscript handoff " + ms + "`"})
    return actions


def resume(study: Study) -> dict[str, Any]:
    out: dict[str, Any] = {"at": utcnow()}
    out["reconciled_attempts"] = reconcile(study)
    out["orphans"] = adopt_orphans(study)
    from researchorchestra.research import reconcile_counters

    with study.state.transaction("ro resume", "reconcile id counters") as st:
        out["counters"] = reconcile_counters(study, st)
    out["staleness"] = refresh_staleness(study)
    s = project_status(study)
    out["next_actions"] = s["next_actions"]
    out["note"] = "resume does not re-execute completed runs; it only reconciles state and lists next actions"
    return out


def doctor(study: Study | None) -> dict[str, Any]:
    from researchorchestra.upstream import personal_skill_conflicts
    from researchorchestra.upstream import status as up_status

    rep: dict[str, Any] = {"upstream": {}, "checks": []}
    for name in ("nanoresearch", "paperorchestra"):
        try:
            rep["upstream"][name] = up_status(name)
        except Exception as exc:  # pragma: no cover
            rep["upstream"][name] = {"ok": False, "problem": str(exc)}
    conflicts = personal_skill_conflicts()
    if conflicts:
        rep["checks"].append({"check": "personal skills with PaperOrchestra names", "ok": True, "warning": True,
                              "detail": conflicts,
                              "note": ("personal skills (~/.claude/skills) can shadow project skills of the same "
                                       "name; ResearchOrchestra handoffs therefore name the pinned project-local "
                                       "SKILL.md by explicit path")})
    if study is not None:
        inst = verify_study_install(study.root)
        rep["study"] = str(study.root)
        rep["install"] = inst
        venue = study.config.manuscript.venue
        if venue:
            missing = [p for p in (venue.template, venue.guidelines, *venue.files) if not study.abs(p).exists()]
            rep["checks"].append({"check": f"venue files present ({venue.name})", "ok": True,
                                  "warning": bool(missing),
                                  "detail": f"missing {missing}: `ro manuscript export` stops until they exist"
                                  if missing else None})
        for name, info in inst.items():
            if info.get("installed"):
                rep["checks"].append({"check": f"{name} install intact", "ok": not info["problems"],
                                      "detail": info["problems"]})
                if not info["matches_lock"]:
                    rep["checks"].append({"check": f"{name} installed revision matches lock", "ok": False,
                                          "detail": f"study {info['commit']} vs lock {info['lock_commit']}: upgrade "
                                                    "explicitly with `ro integrations install --upgrade`; this marks "
                                                    "manuscripts exported at the old revision as not current"})
            else:
                rep["checks"].append({"check": f"{name} installed in study", "ok": False,
                                      "detail": "run `ro integrations install`"})
        try:
            st = study.state.read()
            rep["checks"].append({"check": "state readable", "ok": True, "revision": st.revision})
            from researchorchestra.governance import budget_digest

            b = st.items.get("gov:budget")
            rep["checks"].append({"check": "budget matches last recorded decision",
                                  "ok": bool(b and b.fingerprint == budget_digest(study))})
        except ROError as exc:
            rep["checks"].append({"check": "state readable", "ok": False, "detail": str(exc)})
        skills = sorted(p.parent.name for p in (study.root / ".claude" / "skills").glob("*/SKILL.md"))
        agents = sorted(p.stem for p in (study.root / ".claude" / "agents").glob("*.md"))
        rep["checks"].append({"check": "project skills discoverable (SKILL.md files)", "ok": bool(skills),
                              "detail": skills})
        rep["checks"].append({"check": "project agents present", "ok": bool(agents), "detail": agents})
        for f in study.root.glob(".claude/skills/*/SKILL.md"):
            text = f.read_text()
            if not text.startswith("---\n") or "\nname:" not in text.split("---", 2)[1] \
                    or "\ndescription:" not in text.split("---", 2)[1]:
                rep["checks"].append({"check": f"frontmatter {study.rel(f)}", "ok": False})
        manifest_ok = True
        for d in study.definitions():
            try:
                plan_runs(study, d)
            except Exception as exc:
                manifest_ok = False
                rep["checks"].append({"check": f"definition {d.id}", "ok": False, "detail": str(exc)})
        rep["checks"].append({"check": "definitions load", "ok": manifest_ok})
    try:
        import matplotlib  # noqa: F401

        rep["checks"].append({"check": "matplotlib available for figure rendering", "ok": True})
    except ImportError:
        rep["checks"].append({"check": "matplotlib available for figure rendering", "ok": False,
                              "detail": "install the demo extra: uv sync --extra demo"})
    if study is not None:
        import subprocess as _sp

        py = study.config.execution.python
        py_found = shutil.which(py) if not Path(py).is_absolute() else (py if Path(py).exists() else None)
        rep["checks"].append({"check": "execution.python exists (runs your experiment code)", "ok": True,
                              "warning": not py_found, "detail": py_found or
                              f"{py} not found yet; create that environment before `/research-implement` and "
                              "`ro run` (it is not needed for ideation and planning)"})
        probe = _sp.run([py, "-c", "import jsonschema, Levenshtein"], capture_output=True, text=True) \
            if py_found else _sp.CompletedProcess([py], 127, "", "interpreter not found")
        rep["checks"].append({"check": "PaperOrchestra helper deps (jsonschema, python-Levenshtein) importable by "
                                       "execution.python", "ok": True, "warning": probe.returncode != 0,
                              "detail": None if probe.returncode == 0 else
                              "install with `uv sync --extra paperorchestra` (needed by outline validation and "
                              "citation title matching during the writing handoff)"})
    import os as _os

    from researchorchestra.adapters.paperorchestra import SERVICE_ENV

    set_names = [k for k in SERVICE_ENV if _os.environ.get(k)]
    rep["checks"].append({"check": "external-service environment variables visible to this shell (names only)",
                          "ok": True, "warning": "SEMANTIC_SCHOLAR_API_KEY" not in set_names,
                          "detail": {"set": set_names, "unset": [k for k in SERVICE_ENV if k not in set_names]},
                          "note": "launch `claude` from a shell where these are exported; values are never printed"})
    if study is not None and study.config.manuscript.figure_backend == "paperbanana":
        from researchorchestra.adapters.paperorchestra import paperbanana_checks

        rep["checks"].extend(paperbanana_checks(study))
    latexmk = shutil.which("latexmk")
    rep["checks"].append({"check": "latexmk available (PDF compilation)", "ok": bool(latexmk), "detail": latexmk})
    rep["ok"] = all(c["ok"] for c in rep["checks"]) and all(u.get("ok") for u in rep["upstream"].values())
    return rep


def sha_or_none(p) -> str | None:
    return sha256_file(p) if p.is_file() else None
