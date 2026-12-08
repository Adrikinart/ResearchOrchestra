"""`researchorchestra` / `ro` command-line interface.

Every command supports ``--json`` for machine-readable output. Failed mandatory checks exit
non-zero (2 = validation failed, 3 = policy violation, 4 = incompatible upstream shape,
5 = upstream unavailable, 1 = other error). Commands that prepare agent work say so: they
never claim that an agent-operated stage ran.
"""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path
from typing import Any

import typer

from researchorchestra import __version__
from researchorchestra.errors import ROError
from researchorchestra.project import Study

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="ResearchOrchestra: provenance, evidence snapshots and validated Claude Code handoffs "
                       "between NanoResearch and PaperOrchestra.")
upstream_app = typer.Typer(no_args_is_help=True, help="Pinned upstream checkouts (explicit sync/update).")
integ_app = typer.Typer(no_args_is_help=True, help="Project-local installation of pinned upstream skills.")
question_app = typer.Typer(no_args_is_help=True, help="Research questions.")
hyp_app = typer.Typer(no_args_is_help=True, help="Hypotheses.")
exp_app = typer.Typer(no_args_is_help=True, help="Experiment definitions.")
data_app = typer.Typer(no_args_is_help=True, help="Dataset identity manifests.")
attempt_app = typer.Typer(no_args_is_help=True, help="Run attempts.")
evidence_app = typer.Typer(no_args_is_help=True, help="Evidence snapshots.")
ms_app = typer.Typer(no_args_is_help=True, help="PaperOrchestra manuscript exports.")
task_app = typer.Typer(no_args_is_help=True, help="Agent task packets (prepare / show / complete).")
nr_app = typer.Typer(no_args_is_help=True, help="NanoResearch workspaces (inspect / import / prepare).")
audit_app = typer.Typer(no_args_is_help=True, help="Claim audits and release conditions.")
claims_app = typer.Typer(no_args_is_help=True, help="Claim registry judgments.")
review_app = typer.Typer(no_args_is_help=True, help="Review findings.")
prop_app = typer.Typer(no_args_is_help=True, help="Experiment proposals and decisions.")
decide_app = typer.Typer(no_args_is_help=True, help="Recorded researcher decisions (budget, protocol).")
schemas_app = typer.Typer(no_args_is_help=True, help="JSON Schemas of the data contracts.")
demo_app = typer.Typer(no_args_is_help=True, help="Synthetic CPU demonstration.")
for name, sub in [("upstream", upstream_app), ("integrations", integ_app), ("question", question_app),
                  ("hypothesis", hyp_app), ("experiment", exp_app), ("data", data_app), ("attempt", attempt_app),
                  ("evidence", evidence_app), ("manuscript", ms_app), ("task", task_app),
                  ("nanoresearch", nr_app), ("audit", audit_app), ("claims", claims_app), ("review", review_app),
                  ("proposal", prop_app), ("decide", decide_app), ("schemas", schemas_app), ("demo", demo_app)]:
    app.add_typer(sub, name=name)

JsonOpt = typer.Option(False, "--json", help="Machine-readable JSON output.")


class _Ctx:
    study_path: Path | None = None


CTX = _Ctx()


def _version(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit(0)


@app.callback()
def _main(study: Path = typer.Option(None, "--study", "-C", help="Study root (default: search upward from cwd)."),
          version: bool = typer.Option(False, "--version", callback=_version, is_eager=True,
                                       help="Show version and exit.")) -> None:
    CTX.study_path = study


def _study() -> Study:
    return Study(CTX.study_path) if CTX.study_path else Study.find()


def _emit(data: Any, as_json: bool, human: str | None = None) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        typer.echo(human if human is not None else json.dumps(data, indent=2, default=str))


def _fail_if(cond: bool, code: int = 2) -> None:
    if cond:
        raise typer.Exit(code)


# ----------------------------------------------------------------------------------- init / doctor


@app.command()
def init(path: Path = typer.Argument(..., help="Study directory (created if missing)."),
         name: str = typer.Option(None, help="Study name (default: directory name)."),
         profile: str = typer.Option("generic-ml", help="generic-ml | vision-attention"),
         python: str = typer.Option(None, help="Interpreter for {python} in experiment argv (default: current)."),
         researcher: str = typer.Option("invoking user (ro init defaults)",
                                        help="Who accepts the initial budget (recorded decision)."),
         no_integrations: bool = typer.Option(False, help="Skip installing pinned upstream skills."),
         as_json: bool = JsonOpt) -> None:
    """Initialize a study: layout, CLAUDE.md, skills, agents, config, state, pinned integrations."""
    from researchorchestra.scaffold import init_study

    rep = init_study(path, name=name, profile=profile, python=python, researcher=researcher,
                     install_integrations=not no_integrations)
    lines = [f"Initialized study at {rep['study']}", f"  created: {len(rep['created'])} items",
             *(f"  preserved: {p}" for p in rep["preserved"]), *(f"  skipped: {s}" for s in rep["skipped"]),
             f"  integrations: {json.dumps(rep['integrations'])}", *(f"  WARNING: {w}" for w in rep["warnings"]),
             "Next: cd into the study, run `ro doctor`, then `ro question add ...` or ask Claude to /research-init."]
    _emit(rep, as_json, "\n".join(lines))


@app.command()
def doctor(as_json: bool = JsonOpt) -> None:
    """Diagnose upstream pins, project-local installs, state, budget record and tooling."""
    from researchorchestra.status import doctor as _doctor

    try:
        st = _study()
    except ROError:
        st = None
    rep = _doctor(st)
    if not as_json:
        lines = [f"overall: {'ok' if rep['ok'] else 'PROBLEMS'}"]
        for n, u in rep["upstream"].items():
            lines.append(f"  upstream {n}: {'ok' if u.get('ok') else 'NOT OK'} head={str(u.get('head'))[:12]} "
                         f"locked={u.get('locked_commit', '')[:12]} {u.get('problem', '')}")
        for c in rep["checks"]:
            flag = "ok" if c["ok"] else "FAIL"
            if c.get("warning"):
                flag = "warn"
            lines.append(f"  [{flag}] {c['check']}" + (f": {c['detail']}" if c.get("detail") and not c["ok"] else ""))
            if c.get("note"):
                lines.append(f"         {c['note']}")
        _emit(rep, False, "\n".join(lines))
    else:
        _emit(rep, True)
    _fail_if(not rep["ok"], 1)


# ----------------------------------------------------------------------------------- upstream


@upstream_app.command("status")
def upstream_status(name: str = typer.Argument(None, help="nanoresearch | paperorchestra (default: both)"),
                    as_json: bool = JsonOpt) -> None:
    """Show locked vs checked-out revisions and verified-file hashes."""
    from researchorchestra.upstream import status

    names = [name] if name else ["nanoresearch", "paperorchestra"]
    rep = {n: status(n) for n in names}
    _emit(rep, as_json, "\n".join(f"{n}: {'ok' if r['ok'] else 'NOT OK'} locked={r['locked_commit']} "
                                  f"head={r.get('head')} checkout={r['checkout']} {r.get('problem', '')}"
                                  for n, r in rep.items()))
    _fail_if(not all(r["ok"] for r in rep.values()), 1)


@upstream_app.command("sync")
def upstream_sync(name: str = typer.Argument(None), as_json: bool = JsonOpt) -> None:
    """Clone if missing and check out exactly the locked commit (never edits upstream files)."""
    from researchorchestra.upstream import sync

    names = [name] if name else ["nanoresearch", "paperorchestra"]
    rep = {n: sync(n) for n in names}
    _emit(rep, as_json, "\n".join(f"{n}: {'ok' if r['ok'] else 'NOT OK'} at {r.get('head')}" for n, r in rep.items()))
    _fail_if(not all(r["ok"] for r in rep.values()), 1)


@upstream_app.command("update")
def upstream_update(name: str = typer.Argument(...), ref: str = typer.Option(..., "--ref"),
                    accept: bool = typer.Option(False, "--accept", help="Rewrite the lock if all checks pass."),
                    as_json: bool = JsonOpt) -> None:
    """Explicitly move a pin: check out REF, re-run compatibility checks, update the lock only with --accept."""
    from researchorchestra.upstream import update

    rep = update(name, ref, accept)
    bad = [c for c in rep["checks"] if not c["ok"]]
    _emit(rep, as_json, f"{name}: {rep['from'][:12]} -> {rep['to'][:12]}; {len(rep['checks']) - len(bad)}/"
                        f"{len(rep['checks'])} checks ok; changed verified files: {len(rep['changed_verified_files'])}"
                        f"; accepted={rep['accepted']}\n{rep['note']}")
    _fail_if(bool(bad), 4)


@integ_app.command("install")
def integrations_install(upgrade: bool = typer.Option(False, "--upgrade",
                                                      help="Replace installed copies (backed up) with the lock revision."),
                         as_json: bool = JsonOpt) -> None:
    """Install pinned PaperOrchestra skill trees and NanoResearch reference files into this study."""
    from researchorchestra.upstream import install_into_study

    st = _study()
    with st.state.lock():
        rep = install_into_study(st.root, upgrade=upgrade)
    with st.state.transaction("ro integrations install", "record revisions") as s:
        for k, v in rep.items():
            if v.get("commit"):
                s.integration_revisions[k] = v["commit"]
    _emit(rep, as_json)


# ----------------------------------------------------------------------------------- status / resume


@app.command()
def status(as_json: bool = JsonOpt) -> None:
    """Study status: experiments, snapshots (current/stale), manuscripts, tasks, proposals, next actions."""
    from researchorchestra.status import project_status

    s = project_status(_study())
    if as_json:
        _emit(s, True)
        return
    lines = [f"Study {s['project']['name']} ({s['project']['profile']}) at {s['study']}  [state rev {s['state_revision']}]"]
    lines.append("Experiments:" + ("" if s["experiments"] else " none"))
    for e in s["experiments"]:
        lines.append(f"  {e['id']} {e['title']!r} [{e['status']}] runs: {e['runs']} of {e['total_runs']}")
        for r in e.get("stale_runs", []):
            lines.append(f"     stale {r['run']}: {r['reason']}")
    lines.append(f"Snapshots (active: {s['active_snapshot']}):" if s["snapshots"] else "Snapshots: none")
    for sn in s["snapshots"]:
        cur = "current" if sn["current"] else "NOT current"
        lines.append(f"  {sn['id']} {sn['experiments']} {cur}; artifact validation={sn['artifact_validation']}; "
                     f"scientific review={sn['scientific_review']}"
                     + (f"; superseded by {sn['superseded_by']}" if sn["superseded_by"] else "")
                     + (f"; stale: {sn['stale_reasons']}" if sn["stale_reasons"] else ""))
    lines.append("Manuscripts:" + ("" if s["manuscripts"] else " none"))
    for m in s["manuscripts"]:
        lines.append(f"  {m['id']} uses {m['snapshot']} ({'current' if m['uses_current_snapshot'] else 'not current'}); "
                     f"writing={m['writing']}; audit={m['audit']}; release={m['release']}; "
                     f"PaperOrchestra {m['paperorchestra_revision'][:12]}"
                     + ("" if m["integration_revision_current"] else " (integration revision changed)"))
    lines.append("Tasks:" + ("" if s["tasks"] else " none"))
    for t in s["tasks"]:
        lines.append(f"  {t['id']} {t['kind']} [{t['status']}] {t['title']}")
    if s["proposals"]:
        lines.append("Proposals:")
        for p in s["proposals"]:
            lines.append(f"  {p['id']} [{p['status']}] {p['title']}" + (f" -> {p['experiment']}" if p["experiment"] else ""))
    rec = s.get("records") or {}
    if any(rec.values()):
        lines.append("Records: " + "; ".join(f"{k} {', '.join(f'{n} {st}' for st, n in v.items())}"
                                              for k, v in rec.items() if v))
    lines.append("Next actions:")
    lines += [f"  - {a}" for a in s["next_actions"]]
    _emit(s, False, "\n".join(lines))


@app.command()
def resume(as_json: bool = JsonOpt) -> None:
    """Reconcile interrupted work and list next actions. Never re-executes completed runs."""
    from researchorchestra.status import resume as _resume

    rep = _resume(_study())
    lines = [f"reconciled attempts: {rep['reconciled_attempts'] or 'none'}",
             f"orphans adopted/cleaned: {rep['orphans'] or 'none'}",
             f"id counters raised: {rep.get('counters') or 'none'}", f"staleness changes: {rep['staleness'] or 'none'}",
             "next actions:", *(f"  - {a}" for a in rep["next_actions"]), rep["note"]]
    _emit(rep, as_json, "\n".join(lines))


# ----------------------------------------------------------------------------------- research records


@question_app.command("add")
def question_add(text: str = typer.Option(..., "--text"), motivation: str = typer.Option("", "--motivation"),
                 scope: str = typer.Option("", "--scope"), contribution: str = typer.Option("", "--contribution"),
                 as_json: bool = JsonOpt) -> None:
    """Record a research question."""
    from researchorchestra.research import add_question

    q = add_question(_study(), text, motivation, scope, contribution)
    _emit(q.model_dump(mode="json"), as_json, f"recorded {q.id}")


@hyp_app.command("add")
def hypothesis_add(statement: str = typer.Option(..., "--statement"), question: str = typer.Option(None, "--question"),
                   rationale: str = typer.Option("", "--rationale"),
                   prediction: list[str] = typer.Option(None, "--prediction", help="Repeatable."),
                   exploratory: bool = typer.Option(False, "--exploratory"), as_json: bool = JsonOpt) -> None:
    """Record a hypothesis (labeled as a hypothesis, never as a finding)."""
    from researchorchestra.research import add_hypothesis

    h = add_hypothesis(_study(), statement, question, rationale, prediction or [], exploratory)
    _emit(h.model_dump(mode="json"), as_json, f"recorded {h.id}")


@question_app.command("set-status")
def question_set_status(qid: str = typer.Argument(...),
                        status: str = typer.Option(..., "--status", help="open | answered | retired"),
                        by: str = typer.Option(..., "--by"), kind: str = typer.Option(..., "--kind", help="human | agent"),
                        rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Change a question's status (a labeled judgment, appended to its status history)."""
    from researchorchestra.research import set_record_status

    rows = set_record_status(_study(), "question", [{"id": qid, "status": status, "rationale": rationale}], by, kind)
    _emit(rows, as_json, _status_lines(rows))


@hyp_app.command("set-status")
def hypothesis_set_status(hid: str = typer.Argument(...),
                          status: str = typer.Option(..., "--status", help="draft | active | retired"),
                          by: str = typer.Option(..., "--by"),
                          kind: str = typer.Option(..., "--kind", help="human | agent"),
                          rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Change a hypothesis's status (draft, active, retired). Its support is judged in analyses, not here."""
    from researchorchestra.research import set_record_status

    rows = set_record_status(_study(), "hypothesis", [{"id": hid, "status": status, "rationale": rationale}], by,
                             kind)
    _emit(rows, as_json, _status_lines(rows))


def _status_lines(rows: list[dict]) -> str:
    return "\n".join(f"{r['id']}: unchanged ({r['status']})" if r.get("unchanged")
                     else f"{r['id']}: {r['from']} -> {r['to']} (by {r['by']}, {r['kind']})" for r in rows)


@exp_app.command("add")
def experiment_add(file: Path = typer.Argument(..., exists=True), as_json: bool = JsonOpt) -> None:
    """Validate a definition file and store it as experiments/<exp-id>/definition.yaml."""
    from researchorchestra.research import add_experiment

    defn, warnings = add_experiment(_study(), file)
    _emit({"id": defn.id, "warnings": warnings}, as_json,
          f"recorded {defn.id}" + "".join(f"\n  warning: {w}" for w in warnings))


@exp_app.command("set-status")
def experiment_set_status(exp_id: str = typer.Argument(...),
                          status: str = typer.Option(..., "--status", help="retired | defined"),
                          by: str = typer.Option(..., "--by"),
                          kind: str = typer.Option(..., "--kind", help="human | agent"),
                          rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Retire an experiment that no longer feeds any evidence (or bring it back). Runs and records are kept;
    a retired experiment cannot run and drops out of the next actions."""
    from researchorchestra.research import set_record_status

    rows = set_record_status(_study(), "experiment", [{"id": exp_id, "status": status, "rationale": rationale}],
                             by, kind)
    _emit(rows, as_json, _status_lines(rows))


@exp_app.command("validate")
def experiment_validate(exp_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Validate a stored definition and run execution preflight (protocol, dataset hashes, budget, secrets)."""
    from researchorchestra.runs import preflight

    st = _study()
    defn = st.definition(exp_id)
    problems = preflight(st, defn)
    _emit({"id": exp_id, "ok": not problems, "problems": problems}, as_json,
          f"{exp_id}: {'ok' if not problems else 'PROBLEMS'}" + "".join(f"\n  - {p}" for p in problems))
    _fail_if(bool(problems), 2)


@exp_app.command("list")
def experiment_list(as_json: bool = JsonOpt) -> None:
    """List experiments and run counts."""
    from researchorchestra.runs import experiment_summary

    st = _study()
    rows = [experiment_summary(st, d) for d in st.definitions()]
    _emit(rows, as_json, "\n".join(f"{r['id']} [{r['status']}] {r['title']}: {r['runs']}" for r in rows) or "none")


@data_app.command("register")
def data_register(dataset_id: str = typer.Argument(...),
                  file: list[str] = typer.Option(..., "--file", help="Repeatable; hashed in full."),
                  nature: str = typer.Option(..., "--nature", help="synthetic | real_world | unknown"),
                  description: str = typer.Option(..., "--description"),
                  split_manifest: str = typer.Option(None, "--split-manifest"),
                  split_size: list[str] = typer.Option(None, "--split-size", help="name=count, repeatable"),
                  generated_by: str = typer.Option(None, "--generated-by", help="Declared generator command"),
                  as_json: bool = JsonOpt) -> None:
    """Register a dataset identity (full-byte sha256 of files and split manifest)."""
    from researchorchestra.runs import register_dataset

    sizes = {k: int(v) for k, v in (s.split("=", 1) for s in (split_size or []))}
    st = _study()
    with st.state.lock():
        man, changed = register_dataset(st, dataset_id, file, nature, description, split_manifest, sizes, generated_by)
    _emit(man.model_dump(mode="json"), as_json, f"{dataset_id}: {'registered' if changed else 'unchanged'} "
                                                f"(digest {man.digest[:16]})")


# ----------------------------------------------------------------------------------- execution


@app.command()
def run(exp_id: str = typer.Argument(...),
        condition: list[str] = typer.Option(None, "--condition", help="Repeatable; default all."),
        seed: list[int] = typer.Option(None, "--seed", help="Repeatable; default all."),
        rerun: bool = typer.Option(False, "--rerun", help="Execute again even if a current valid attempt exists."),
        no_retry_failed: bool = typer.Option(False, "--no-retry-failed"), as_json: bool = JsonOpt) -> None:
    """Execute an experiment with the bounded local executor. Completed runs are skipped."""
    from researchorchestra.runs import execute_experiment

    rep = execute_experiment(_study(), exp_id, condition or None, seed or None, rerun, not no_retry_failed)
    lines = [f"{r['run_key']}: {r['action']}" + (f" -> {r.get('attempt')} [{r.get('status')}]" if r.get("status") else
                                                 (f" ({r.get('attempt')})" if r.get("attempt") else ""))
             + (f" {r['failure']['kind']}: {r['failure']['message']}" if r.get("failure") else "")
             + (f" {r['message']}" if r.get("message") else "") for r in rep]
    _emit(rep, as_json, "\n".join(lines))
    executed = [r for r in rep if r["action"] == "executed"]
    _fail_if(any(r.get("status") != "succeeded" for r in executed), 2)


@attempt_app.command("exclude")
def attempt_exclude(exp_id: str = typer.Argument(...), attempt_id: str = typer.Argument(...),
                    reason: str = typer.Option(..., "--reason"), by: str = typer.Option(..., "--by"),
                    as_json: bool = JsonOpt) -> None:
    """Exclude an attempt from summaries (history and reason are preserved)."""
    from researchorchestra.runs import exclude_attempt

    att = exclude_attempt(_study(), exp_id, attempt_id, reason, by)
    _emit(att.model_dump(mode="json"), as_json, f"excluded {attempt_id}: {reason}")


@attempt_app.command("list")
def attempt_list(exp_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """List attempts of an experiment."""
    st = _study()
    atts = st.attempts(exp_id)
    _emit([a.model_dump(mode="json") for a in atts], as_json,
          "\n".join(f"{a.id} [{a.status}] exit={a.exit_code} {a.provenance.category}"
                    + (f" excluded: {a.exclusion.reason}" if a.exclusion else "")
                    + (f" {a.failure.kind}: {a.failure.message}" if a.failure else "") for a in atts) or "none")


@app.command()
def validate(exp_ids: list[str] = typer.Argument(None, help="Default: all experiments."),
             as_json: bool = JsonOpt) -> None:
    """Artifact validation of recorded runs (hashes, metrics, relationships). No snapshot is created."""
    from researchorchestra.errors import ValidationFailed
    from researchorchestra.evidence import select_evidence

    st = _study()
    ids = exp_ids or [d.id for d in st.definitions()]
    try:
        sel = select_evidence(st, ids)
        rep = {"ok": True, "included_attempts": [a.id for a in sel["included"]], "excluded": sel["excluded"],
               "unsuccessful": sel["unsuccessful"]}
    except ValidationFailed as exc:
        rep = {"ok": False, "problems": exc.details.get("problems", [exc.message])}
    _emit(rep, as_json, "artifact validation: " + ("passed" if rep["ok"] else "FAILED\n  - " + "\n  - ".join(rep["problems"])))
    _fail_if(not rep["ok"], 2)


# ----------------------------------------------------------------------------------- evidence


@evidence_app.command("freeze")
def evidence_freeze(exp_ids: list[str] = typer.Argument(...), title: str = typer.Option(None, "--title"),
                    limitation: list[str] = typer.Option(None, "--limitation", help="Researcher-provided, repeatable."),
                    keep_active: bool = typer.Option(False, "--keep-active",
                                                     help="Do not make the new snapshot the active one."),
                    as_json: bool = JsonOpt) -> None:
    """Freeze validated results into an immutable snapshot (idempotent for identical content)."""
    from researchorchestra.evidence import freeze
    from researchorchestra.status import _manuscripts

    study = _study()
    before = study.state.read().active_snapshot
    snap, created = freeze(study, list(exp_ids), title, limitation or [], activate=not keep_active)
    after = study.state.read().active_snapshot
    moved = [em["manuscript_id"] for em in _manuscripts(study)
             if before and after != before and em["snapshot_id"] == before]
    note = (f"\n  note: the active snapshot moved from {before} to {after}; {', '.join(moved)} use(s) {before} and "
            f"would fail release condition R3 until `ro evidence activate {before}`" if moved else "")
    _emit({"snapshot": snap.id, "created": created, "content_digest": snap.content_digest,
           "supersedes": snap.supersedes, "active_snapshot": after, "manuscripts_off_active": moved}, as_json,
          f"{'created' if created else 'unchanged (identical content)'} {snap.id}"
          + (f", supersedes {snap.supersedes}" if snap.supersedes and created else "")
          + f"; active snapshot: {after}" + note)


@evidence_app.command("activate")
def evidence_activate(snap_id: str = typer.Argument(...), by: str = typer.Option(..., "--by"),
                      rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Make a verified, current snapshot the active one (recorded with who and why)."""
    from researchorchestra.evidence import activate_snapshot

    rec = activate_snapshot(_study(), snap_id, by, rationale)
    _emit(rec, as_json, f"{snap_id} is already active" if rec.get("unchanged")
          else f"active snapshot: {rec['previous']} -> {snap_id} (by {by})")


@evidence_app.command("verify")
def evidence_verify(snap_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Re-hash a snapshot and its external artifacts; report freshness."""
    from researchorchestra.evidence import snapshot_freshness, verify_snapshot

    st = _study()
    rep = verify_snapshot(st, snap_id)
    rep["freshness"] = snapshot_freshness(st, st.snapshot(snap_id))
    _emit(rep, as_json, f"{snap_id}: artifacts {'ok' if rep['ok'] else 'FAILED ' + str(rep['problems'])}; "
                        f"{'current' if rep['freshness']['current'] else 'not current ' + str(rep['freshness'])}")
    _fail_if(not rep["ok"], 2)


@evidence_app.command("list")
def evidence_list(as_json: bool = JsonOpt) -> None:
    """List snapshots."""
    st = _study()
    rows = [{"id": s.id, "created_at": s.created_at, "experiments": [e.id for e in s.experiments],
             "supersedes": s.supersedes, "title": s.title} for s in st.snapshots()]
    _emit(rows, as_json, "\n".join(f"{r['id']} {r['created_at']} {r['experiments']} {r['title']}" for r in rows) or "none")


@evidence_app.command("review")
def evidence_review(snap_id: str = typer.Argument(...), verdict: str = typer.Option(..., "--verdict"),
                    reviewer: str = typer.Option(..., "--reviewer"),
                    kind: str = typer.Option("human", "--kind", help="human | agent"),
                    rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Record a scientific review (a judgment, separate from artifact validation)."""
    from researchorchestra.evidence import review_snapshot

    rec = review_snapshot(_study(), snap_id, verdict, reviewer, kind, rationale)
    _emit(rec, as_json, f"recorded scientific review of {snap_id}: {verdict} by {reviewer} ({kind})")


# ----------------------------------------------------------------------------------- manuscripts


@ms_app.command("export")
def manuscript_export(snapshot: str = typer.Option(..., "--snapshot"), title: str = typer.Option(None, "--title"),
                      as_json: bool = JsonOpt) -> None:
    """Export a snapshot as a new PaperOrchestra workspace (validated, atomic, never overwrites)."""
    from researchorchestra.adapters.paperorchestra import export

    ms_id, created, rep = export(_study(), snapshot, title=title)
    human = (f"exported {ms_id} from {snapshot}; upstream validators passed; "
             f"prepared writing task {rep['task']} (awaiting_agent: the manuscript has NOT been written)"
             if created else f"{ms_id}: identical export already exists; nothing overwritten")
    _emit({"manuscript": ms_id, "created": created, **rep}, as_json, human)


@ms_app.command("handoff")
def manuscript_handoff(ms_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """(Re)prepare the PaperOrchestra writing task packet for an exported manuscript."""
    from researchorchestra.adapters.paperorchestra import prepare_write_task

    t = prepare_write_task(_study(), ms_id)
    _emit(t.model_dump(mode="json"), as_json, f"prepared task {t.id} ({t.status}); see .researchorchestra/tasks/{t.id}/TASK.md")


@ms_app.command("list")
def manuscript_list(as_json: bool = JsonOpt) -> None:
    """List manuscripts and which snapshot each uses."""
    from researchorchestra.status import project_status

    ms = project_status(_study())["manuscripts"]
    _emit(ms, as_json, "\n".join(f"{m['id']} snapshot={m['snapshot']} current={m['uses_current_snapshot']} "
                                 f"writing={m['writing']}" for m in ms) or "none")


@ms_app.command("status")
def manuscript_status(ms_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Status of one manuscript."""
    from researchorchestra.status import project_status

    ms = [m for m in project_status(_study())["manuscripts"] if m["id"] == ms_id]
    if not ms:
        raise ROError(f"unknown manuscript {ms_id}")
    _emit(ms[0], as_json)


# ----------------------------------------------------------------------------------- tasks


@task_app.command("prepare")
def task_prepare(kind: str = typer.Argument(..., help="plan | implement | analyze | review-methodology | review-manuscript"),
                 target: str = typer.Argument(None, help="question / experiment / snapshot / manuscript id"),
                 experiment: str = typer.Option(None, "--experiment",
                                                help="plan only: the accepted stub to plan, when a question has "
                                                     "several (one draft per experiment)"),
                 as_json: bool = JsonOpt) -> None:
    """Prepare an agent task packet (the stage is NOT executed by this command)."""
    from researchorchestra.research_tasks import prepare

    if experiment and kind != "plan":
        raise ROError("--experiment applies to plan tasks only")
    t = prepare(_study(), kind, target, experiment=experiment)
    _emit(t.model_dump(mode="json"), as_json,
          f"prepared task {t.id} [{t.status}] — follow .researchorchestra/tasks/{t.id}/TASK.md, "
          f"then `ro task complete {t.id}`")


@task_app.command("list")
def task_list(status_filter: str = typer.Option(None, "--status"), as_json: bool = JsonOpt) -> None:
    """List task packets."""
    ts = [t for t in _study().tasks() if not status_filter or t.status == status_filter]
    _emit([t.model_dump(mode="json") for t in ts], as_json,
          "\n".join(f"{t.id} {t.kind} [{t.status}] {t.title}" for t in ts) or "none")


@task_app.command("show")
def task_show(task_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Print a task packet."""
    st = _study()
    t = st.task(task_id)
    _emit(t.model_dump(mode="json"), as_json, (st.tasks_dir / task_id / "TASK.md").read_text())


@task_app.command("complete")
def task_complete(task_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Validate the artifacts an agent produced for a task and record completion if they pass."""
    import researchorchestra.adapters.paperorchestra  # noqa: F401  (registers validators)
    import researchorchestra.research_tasks  # noqa: F401
    from researchorchestra.tasks import complete_task

    with contextlib.suppress(ImportError):
        import researchorchestra.adapters.nanoresearch  # noqa: F401
    rep = complete_task(_study(), task_id)
    if "passed" not in rep:
        _emit(rep, as_json, f"{task_id}: {rep.get('note')}")
        return
    _emit(rep, as_json, f"{task_id}: machine validation {'PASSED (scientific review is separate)' if rep['passed'] else 'FAILED'}"
                        + "".join(f"\n  - {p}" for p in rep["problems"])
                        + "".join(f"\n  warning: {w}" for w in (rep.get("kind_checks") or {}).get("warnings", [])))
    _fail_if(not rep["passed"], 2)


@task_app.command("cancel")
def task_cancel(task_id: str = typer.Argument(...), reason: str = typer.Option(..., "--reason"),
                as_json: bool = JsonOpt) -> None:
    """Cancel an open task packet (history is kept)."""
    from researchorchestra.tasks import cancel_task

    t = cancel_task(_study(), task_id, reason)
    _emit(t.model_dump(mode="json"), as_json, f"cancelled {task_id}")


# ----------------------------------------------------------------------------------- NanoResearch


@nr_app.command("inspect")
def nr_inspect(workspace: Path = typer.Argument(..., exists=True, file_okay=False), as_json: bool = JsonOpt) -> None:
    """Compatibility report for an explicitly selected NanoResearch workspace (read-only)."""
    from researchorchestra.adapters.nanoresearch import inspect_workspace

    rep = inspect_workspace(workspace)
    _emit(rep, as_json)
    _fail_if(not rep.get("compatible", False), 4)


@nr_app.command("import")
def nr_import(workspace: Path = typer.Argument(..., exists=True, file_okay=False), as_json: bool = JsonOpt) -> None:
    """Import supported NanoResearch artifacts with provenance (idempotent; source untouched)."""
    from researchorchestra.adapters.nanoresearch import import_workspace

    rep = import_workspace(_study(), workspace)
    _emit(rep, as_json)


@nr_app.command("prepare")
def nr_prepare(stage: str = typer.Argument(..., help="ideation | planning | coding | analysis"),
               workspace: Path = typer.Option(..., "--workspace", file_okay=False,
                                              help="Explicit NanoResearch workspace (created for ideation)"),
               topic: str = typer.Option(None, "--topic", help="Ideation topic (default: latest research question)"),
               as_json: bool = JsonOpt) -> None:
    """Prepare a task packet for a Claude-mediated NanoResearch stage (does NOT run it)."""
    from researchorchestra.adapters.nanoresearch import prepare_stage

    t = prepare_stage(_study(), stage, workspace, topic)
    _emit(t.model_dump(mode="json"), as_json,
          f"prepared task {t.id} [{t.status}] for NanoResearch {stage}; follow .researchorchestra/tasks/{t.id}/TASK.md")


# ----------------------------------------------------------------------------------- audits & claims


@audit_app.command("claims")
def audit_claims_cmd(ms_id: str = typer.Argument(...),
                     no_upstream: bool = typer.Option(False, "--no-upstream", help="Skip upstream heuristic scripts."),
                     as_json: bool = JsonOpt) -> None:
    """Deterministic claim checks plus retained upstream reports."""
    from researchorchestra.claims import audit_claims

    rep = audit_claims(_study(), ms_id, run_upstream=not no_upstream)
    lines = [f"audit of {ms_id} (snapshot {rep['snapshot']}): {rep['summary']}  report: {rep['report_path']}"]
    if rep.get("registry_error"):
        lines.append(f"  registry: {rep['registry_error']}")
    for c in rep["claims"]:
        lines.append(f"  {c['id']}{' [headline]' if c['headline'] else ''}: {c['deterministic_outcome']}; semantic="
                     f"{c['semantic_review'].get('verdict')}" + "".join(f"\n      - {r}" for r in c["reasons"]))
    for k, v in rep["manuscript_checks"].items():
        lines.append(f"  manuscript check {k}: {'ok' if v.get('passed') else 'FAILED'}")
    for k, v in rep["upstream"].items():
        lines.append(f"  upstream {k}: exit {v['exit_code']} (raw: {v['raw_output']})")
    _emit(rep, as_json, "\n".join(lines))
    _fail_if(any(c["deterministic_outcome"] == "unsupported" for c in rep["claims"]) or "registry_error" in rep, 2)


@audit_app.command("release")
def audit_release(ms_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Evaluate each configured release condition independently."""
    from researchorchestra.claims import release_check

    rep = release_check(_study(), ms_id)
    lines = [f"{ms_id}: {rep['status']}"]
    for c in rep["conditions"]:
        mark = "pass" if c["passed"] else ("FAIL" if c["enforced"] else "fail (not enforced)")
        lines.append(f"  [{mark}] {c['id']} {c['description']}")
    lines.append(rep["note"])
    _emit(rep, as_json, "\n".join(lines))
    _fail_if(rep["status"] != "release_ready", 2)


@claims_app.command("review")
def claims_review(ms_id: str = typer.Argument(...), claim_id: str = typer.Argument(...),
                  verdict: str = typer.Option(..., "--verdict",
                                              help="supported | partially_supported | not_supported | needs_review"),
                  reviewer: str = typer.Option(..., "--reviewer"), kind: str = typer.Option("human", "--kind"),
                  rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Record a semantic judgment on one claim (reviewer + rationale required)."""
    from researchorchestra.claims import record_claim_review

    rec = record_claim_review(_study(), ms_id, claim_id, verdict, reviewer, kind, rationale)
    _emit(rec, as_json, f"recorded {verdict} for {claim_id} by {reviewer} ({kind})")


# ----------------------------------------------------------------------------------- reviews & proposals


@review_app.command("import")
def review_import(file: Path = typer.Argument(..., exists=True), review_pass: str = typer.Option(..., "--pass"),
                  reviewer: str = typer.Option(..., "--reviewer"), kind: str = typer.Option(..., "--kind"),
                  manuscript: str = typer.Option(None, "--manuscript"), snapshot: str = typer.Option(None, "--snapshot"),
                  as_json: bool = JsonOpt) -> None:
    """Import review findings (labeled judgments). Re-importing identical findings is a no-op."""
    from researchorchestra.review import import_findings

    fs = import_findings(_study(), file, review_pass, reviewer, kind, manuscript, snapshot)
    _emit([f.model_dump(mode="json") for f in fs], as_json, f"imported {len(fs)} finding(s): {[f.id for f in fs]}")


@review_app.command("resolve")
def review_resolve(finding_ids: list[str] = typer.Argument(None, help="Finding ids (or use --from-file)."),
                   status: str = typer.Option(None, "--status", help="addressed | declined | open"),
                   rationale: str = typer.Option(None, "--rationale"),
                   from_file: Path = typer.Option(None, "--from-file", exists=True,
                                                  help="YAML/JSON list of {id, status, rationale}"),
                   by: str = typer.Option(..., "--by"), kind: str = typer.Option(..., "--kind", help="human | agent"),
                   as_json: bool = JsonOpt) -> None:
    """Record the status of review findings (labeled judgments, appended to each finding's history)."""
    from researchorchestra.research import set_record_status
    from researchorchestra.util import read_structured

    if from_file is not None:
        if finding_ids or status or rationale:
            raise typer.BadParameter("use either finding ids with --status/--rationale, or --from-file")
        changes = read_structured(from_file)
        if isinstance(changes, dict):
            changes = changes.get("resolutions", [])
        if not isinstance(changes, list):
            raise typer.BadParameter("--from-file must hold a list of {id, status, rationale}")
    else:
        if not finding_ids or not status or not rationale:
            raise typer.BadParameter("give finding ids, --status and --rationale (or --from-file)")
        changes = [{"id": f, "status": status, "rationale": rationale} for f in finding_ids]
    rows = set_record_status(_study(), "finding", changes, by, kind)
    _emit(rows, as_json, _status_lines(rows))


@review_app.command("link")
def review_link(finding_ids: list[str] = typer.Argument(..., help="Finding ids"),
                manuscript: str = typer.Option(None, "--manuscript"), snapshot: str = typer.Option(None, "--snapshot"),
                by: str = typer.Option(..., "--by"), kind: str = typer.Option(..., "--kind", help="human | agent"),
                rationale: str = typer.Option(..., "--rationale"), as_json: bool = JsonOpt) -> None:
    """Set the manuscript and/or snapshot that findings are about (all or nothing, recorded in each finding)."""
    from researchorchestra.review import link_findings

    rows = link_findings(_study(), finding_ids, manuscript, snapshot, by, kind, rationale)
    _emit(rows, as_json, "\n".join(f"{r['id']}: " + (f"set {', '.join(r['changed'])}" if r["changed"] else
                                                    "unchanged") for r in rows))


@review_app.command("list")
def review_list(as_json: bool = JsonOpt) -> None:
    """List findings."""
    fs = _study().findings()
    _emit([f.model_dump(mode="json") for f in fs], as_json,
          "\n".join(f"{f.id} [{f.severity}/{f.status}] {f.category}: {f.text}" for f in fs) or "none")


@prop_app.command("create")
def proposal_create(file: Path = typer.Argument(..., exists=True), as_json: bool = JsonOpt) -> None:
    """Create a typed experiment proposal from findings (never launches anything)."""
    from researchorchestra.review import create_proposal

    p = create_proposal(_study(), file)
    _emit(p.model_dump(mode="json"), as_json, f"recorded proposal {p.id} [proposed]; nothing was executed")


@prop_app.command("amend")
def proposal_amend(pid: str = typer.Argument(...), file: Path = typer.Argument(..., exists=True,
                                                                             help="YAML/JSON mapping of the fields "
                                                                                  "to change"),
                   by: str = typer.Option(..., "--by"), kind: str = typer.Option(..., "--kind", help="human | agent"),
                   reason: str = typer.Option(..., "--reason"), as_json: bool = JsonOpt) -> None:
    """Amend an undecided proposal; the earlier values of changed fields are kept in its history."""
    from researchorchestra.review import amend_proposal

    rep = amend_proposal(_study(), pid, file, by, kind, reason)
    _emit(rep, as_json, f"{pid}: unchanged" if rep["unchanged"] else
          f"{pid}: amendment {rep['amendment']} changed {', '.join(rep['changed'])}; nothing was executed")


@prop_app.command("list")
def proposal_list(as_json: bool = JsonOpt) -> None:
    """List proposals."""
    ps = _study().proposals()
    _emit([p.model_dump(mode="json") for p in ps], as_json,
          "\n".join(f"{p.id} [{p.status}] {p.title}" for p in ps) or "none")


@prop_app.command("decide")
def proposal_decide(pid: str = typer.Argument(...), accept: bool = typer.Option(False, "--accept"),
                    reject: bool = typer.Option(False, "--reject"), defer: bool = typer.Option(False, "--defer"),
                    by: str = typer.Option(..., "--by"), role: str = typer.Option(..., "--role", help="researcher | agent"),
                    rationale: str = typer.Option(..., "--rationale"),
                    recorded_by: str = typer.Option(None, "--recorded-by",
                                    help="Who enters the decision when that is not the decider, e.g. an agent "
                                         "acting on the researcher's explicit instruction"),
                    recorded_by_kind: str = typer.Option("agent", "--recorded-by-kind", help="human | agent"),
                    as_json: bool = JsonOpt) -> None:
    """Record a decision. Acceptance creates an experiment definition; it does not run it."""
    from researchorchestra.review import decide_proposal

    if sum([accept, reject, defer]) != 1:
        raise ROError("choose exactly one of --accept, --reject, --defer")
    outcome = "accepted" if accept else "rejected" if reject else "deferred"
    rep = decide_proposal(_study(), pid, outcome, by, role, rationale, recorded_by,
                          recorded_by_kind if recorded_by else None)
    _emit(rep, as_json, f"{pid}: {outcome} ({rep['decision']})" +
          (f"; created {rep['experiment']}: {rep['status']}" if rep.get("experiment") else ""))


@decide_app.command("budget")
def decide_budget(by: str = typer.Option(..., "--by"), rationale: str = typer.Option(..., "--rationale"),
                  recorded_by: str = typer.Option(None, "--recorded-by",
                                  help="Who enters the decision when that is not the decider, e.g. an agent "
                                       "acting on the researcher's explicit instruction"),
                  recorded_by_kind: str = typer.Option("agent", "--recorded-by-kind", help="human | agent"),
                  as_json: bool = JsonOpt) -> None:
    """Accept the budget currently in researchorchestra.yaml (researcher decision)."""
    from researchorchestra.governance import accept_budget

    st = _study()
    with st.state.transaction("ro decide budget", "accept budget") as s:
        before = s.counters.get("D", 0)
        d = accept_budget(st, s, by, rationale, recorded_by=recorded_by,
                          recorded_by_kind=recorded_by_kind if recorded_by else None)
        created = s.counters.get("D", 0) != before
    _emit(d.model_dump(mode="json"), as_json, f"recorded {d.id}: budget accepted by {by}" if created else
          f"unchanged: {d.id} already records this budget decision")


@decide_app.command("protocol")
def decide_protocol(exp_id: str = typer.Argument(...), by: str = typer.Option(..., "--by"),
                    rationale: str = typer.Option(..., "--rationale"),
                    recorded_by: str = typer.Option(None, "--recorded-by",
                                    help="Who enters the decision when that is not the decider, e.g. an agent "
                                         "acting on the researcher's explicit instruction"),
                    recorded_by_kind: str = typer.Option("agent", "--recorded-by-kind", help="human | agent"),
                    as_json: bool = JsonOpt) -> None:
    """Accept a changed protected evaluation protocol for an experiment (researcher decision)."""
    from researchorchestra.governance import accept_protocol
    from researchorchestra.runs import plan_runs

    st = _study()
    defn = st.definition(exp_id)
    with st.state.transaction("ro decide protocol", f"accept protocol {exp_id}") as s:
        prior = s.items.get(f"gov:protocol:{exp_id}")
        prior_fp = prior.fingerprint if prior else None
        before = s.counters.get("D", 0)
        d = accept_protocol(st, s, defn, by, rationale, recorded_by=recorded_by,
                            recorded_by_kind=recorded_by_kind if recorded_by else None)
        created = s.counters.get("D", 0) != before
    # Run fingerprints hold the protocol file, not the decision: a decision makes no run stale by itself.
    stale = [p.run_key for p in plan_runs(st, defn) if p.status == "stale"]
    if prior_fp is None:
        effect = "no run has executed yet; the first `ro run` checks the protocol against this decision"
    elif prior_fp == d.fingerprint:
        effect = "the protocol is unchanged since its first execution, so no run becomes stale (a retrospective decision)"
    else:
        effect = "the decision accepts a protocol changed since execution started; `ro run` is no longer blocked"
    if stale:
        effect += f"; stale runs (changed inputs): {', '.join(stale)}, re-run with `ro run {exp_id}`"
    _emit(d.model_dump(mode="json"), as_json,
          f"recorded {d.id}: protocol of {exp_id} accepted by {by}; {effect}" if created
          else f"unchanged: {d.id} already records this protocol decision")


# ----------------------------------------------------------------------------------- schemas & demo


@schemas_app.command("export")
def schemas_export(out_dir: Path = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Write JSON Schemas for every record type."""
    from researchorchestra.schemas.records import ALL_RECORD_MODELS
    from researchorchestra.util import atomic_write_json

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, model in ALL_RECORD_MODELS.items():
        atomic_write_json(out_dir / f"{name}.schema.json", model.model_json_schema())
        written.append(f"{name}.schema.json")
    _emit(written, as_json, f"wrote {len(written)} schemas to {out_dir}")


@demo_app.command("run")
def demo_run(path: Path = typer.Argument(..., help="Directory for the demo study (must not exist)."),
             as_json: bool = JsonOpt) -> None:
    """Run the synthetic CPU vertical slice and check its artifacts (acceptance command)."""
    from researchorchestra.demo import run_demo

    rep = run_demo(path)
    lines = [f"[{'ok' if s['ok'] else 'FAIL'}] {s['step']}: {s['summary']}" for s in rep["steps"]]
    lines.append(f"checks: {rep['checks_passed']}/{rep['checks_total']} passed")
    lines.append(rep["note"])
    _emit(rep, as_json, "\n".join(lines))
    _fail_if(rep["checks_passed"] != rep["checks_total"], 2)


@demo_app.command("check")
def demo_check(path: Path = typer.Argument(..., exists=True), as_json: bool = JsonOpt) -> None:
    """Re-check the artifacts of an existing demo study."""
    from researchorchestra.demo import check_demo

    rep = check_demo(path)
    _emit(rep, as_json, "\n".join(f"[{'ok' if c['ok'] else 'FAIL'}] {c['check']}" for c in rep["checks"]))
    _fail_if(not all(c["ok"] for c in rep["checks"]), 2)


def main() -> None:
    try:
        app()
    except ROError as exc:
        payload = exc.to_dict()
        if "--json" in sys.argv:
            typer.echo(json.dumps(payload, indent=2, default=str))
        else:
            typer.echo(f"error: {exc.message}", err=True)
            if exc.hint:
                typer.echo(f"hint: {exc.hint}", err=True)
        sys.exit(exc.exit_code)


if __name__ == "__main__":
    main()
