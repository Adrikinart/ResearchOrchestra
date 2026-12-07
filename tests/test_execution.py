"""Offline core tests: bounded executor, run recording, failure modes, governance, reconciliation."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import UTC
from pathlib import Path

import pytest

from conftest import setup_toy, toy_definition
from researchorchestra.envinfo import process_identity
from researchorchestra.errors import PolicyViolation
from researchorchestra.executor import run_bounded
from researchorchestra.runs import execute_experiment, plan_runs, reconcile
from researchorchestra.schemas.records import AttemptStatus
from researchorchestra.util import atomic_write_text


def _cond(cid, role, **over):
    return {"id": cid, "label": cid.title(), "role": role, "description": cid, "config_overrides": over}


def test_success_failure_and_timeout_are_recorded_differently(study):
    d = toy_definition(conditions=[_cond("base", "baseline", mode="ok"), _cond("crash", "treatment", mode="crash"),
                                   _cond("slow", "treatment", mode="sleep")], seeds=[0], timeout=2)
    exp = setup_toy(study, d)
    rep = execute_experiment(study, exp)
    by = {r["run_key"]: r for r in rep}
    assert by["base-s0"]["status"] == "succeeded"
    assert by["crash-s0"]["status"] == "failed" and by["crash-s0"]["failure"]["kind"] == "nonzero_exit"
    assert by["slow-s0"]["status"] == "timed_out" and by["slow-s0"]["failure"]["kind"] == "timeout"
    atts = {a.run_key: a for a in study.attempts(exp)}
    assert atts["base-s0"].exit_code == 0 and atts["base-s0"].included
    assert atts["crash-s0"].exit_code == 3 and not atts["crash-s0"].included
    assert "deliberate failure" in (study.abs(atts["crash-s0"].logs["stderr"].path)).read_text()
    assert atts["slow-s0"].status == "timed_out" and atts["slow-s0"].duration_seconds < 30
    # failed runs never produce metric records that could be summarized
    assert study.metric_records(atts["crash-s0"]) == []


def test_timeout_kills_the_whole_process_group(tmp_path):
    marker = tmp_path / "grandchild.pid"
    script = tmp_path / "spawn.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(marker)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(120)\n")
    res = run_bounded([sys.executable, str(script)], tmp_path, dict(os.environ), tmp_path / "o.log",
                      tmp_path / "e.log", timeout_seconds=1.5, kill_grace_seconds=1)
    assert res.status == "timed_out"
    gpid = int(marker.read_text())
    time.sleep(0.3)
    alive = Path(f"/proc/{gpid}").exists() and "Z" not in Path(f"/proc/{gpid}/stat").read_text().split()[2]
    assert not alive, "grandchild survived the timeout"


def test_cancellation_is_recorded_and_children_cleaned(tmp_path):
    def cancel(_pid):
        raise KeyboardInterrupt

    res = run_bounded([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, dict(os.environ),
                      tmp_path / "o.log", tmp_path / "e.log", timeout_seconds=30, on_start=cancel, kill_grace_seconds=1)
    assert res.status == "cancelled" and "KeyboardInterrupt" in res.message


def test_metrics_file_alone_is_not_success(study):
    d = toy_definition(conditions=[_cond("base", "baseline", mode="missing_metric"), _cond("var", "treatment")],
                       seeds=[0])
    exp = setup_toy(study, d)
    rep = {r["run_key"]: r for r in execute_experiment(study, exp)}
    assert rep["base-s0"]["status"] == "failed"
    assert rep["base-s0"]["failure"]["kind"] == "output_contract"
    att = next(a for a in study.attempts(exp) if a.run_key == "base-s0")
    assert att.exit_code == 0  # the process "succeeded" but the output contract did not
    recs = study.metric_records(att)
    aux = next(r for r in recs if r.metric == "aux")
    assert aux.value is None and aux.missing_reason  # missing stays missing, never zero


def test_split_mismatch_fails_output_validation(study):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    defn = study.definition(exp)
    # Declare the primary metric on a different split than the program reports.
    p = study.definition_path(exp)
    p.write_text(p.read_text().replace("split: test", "split: heldout"))
    rep = execute_experiment(study, exp)
    assert all(r["status"] == "failed" for r in rep)
    att = study.attempts(exp)[0]
    assert any(i["code"] == "split_mismatch" for i in att.output_validation["issues"])
    del defn


def test_retry_relationship_and_attempt_limit(study):
    d = toy_definition(conditions=[_cond("base", "baseline", mode="crash"), _cond("var", "treatment")], seeds=[0])
    exp = setup_toy(study, d)
    execute_experiment(study, exp)
    rep2 = {r["run_key"]: r for r in execute_experiment(study, exp)}
    assert rep2["base-s0"]["action"] == "executed"
    a1, a2 = [a for a in study.attempts(exp) if a.run_key == "base-s0"]
    assert a2.retry_of == a1.id and a2.attempt_number == 2
    assert rep2["var-s0"]["action"] == "skipped_completed"
    rep3 = {r["run_key"]: r for r in execute_experiment(study, exp)}
    assert rep3["base-s0"]["action"] == "skipped_max_attempts"


def test_secrets_in_argv_are_refused(study):
    d = toy_definition(seeds=[0])
    d["command"]["argv"] = d["command"]["argv"] + ["--api-key=abc123"]
    exp = setup_toy(study, d)
    with pytest.raises(PolicyViolation, match="credential"):
        execute_experiment(study, exp)
    assert study.attempts(exp) == []


def test_budget_violation_and_unrecorded_budget_change(study):
    exp = setup_toy(study, toy_definition(seeds=[0, 1, 2, 3]))
    with pytest.raises(PolicyViolation, match="max_seeds"):
        execute_experiment(study, exp)
    cfg = study.root / "researchorchestra.yaml"
    cfg.write_text(cfg.read_text().replace("max_seeds_per_condition: 3", "max_seeds_per_condition: 4"))
    from researchorchestra.project import Study

    s2 = Study(study.root)
    with pytest.raises(PolicyViolation, match="differs from the last accepted budget"):
        execute_experiment(s2, exp)
    from researchorchestra.governance import accept_budget

    with s2.state.transaction("test", "accept") as st:
        accept_budget(s2, st, "Researcher", "more seeds agreed")
    assert all(r["status"] == "succeeded" for r in execute_experiment(s2, exp))


def test_protected_protocol_change_requires_decision(study):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, exp)
    atomic_write_text(study.root / "research/protocols/toy-v1.md", "# Toy protocol v1\nNow val is protected too.\n")
    with pytest.raises(PolicyViolation, match="protected evaluation protocol"):
        execute_experiment(study, exp)
    from researchorchestra.governance import accept_protocol

    with study.state.transaction("test", "accept") as st:
        dec = accept_protocol(study, st, study.definition(exp), "Researcher", "clarified protocol text")
    assert dec.changes_protected_protocol
    rep = execute_experiment(study, exp)
    assert all(r["action"] == "executed" for r in rep)  # previously completed runs were stale


def test_stale_pid_alone_is_not_trusted(study):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, exp, conditions=["base"])
    att = study.attempts(exp)[0]
    # Fabricate an interrupted attempt for var-s0 that points at a *live* PID (this test process) but with the
    # wrong process start time, i.e. a reused PID.
    fake = att.model_copy(deep=True)
    fake.id = f"{exp}.var.s0.a1"
    fake.run_key, fake.condition_id = "var-s0", "var"
    fake.status = AttemptStatus.running
    fake.exit_code = None
    ident = process_identity(os.getpid())
    ident["start_ticks"] = (ident["start_ticks"] or 0) + 12345
    fake.process = ident
    study.save_json(study.attempt_path(exp, fake.id), fake)
    changes = reconcile(study)
    assert {"attempt": fake.id, "action": "marked_interrupted", "outputs_found": 0} in changes
    assert study.attempt(exp, fake.id).status == "interrupted"
    # The interrupted run is retried as a new attempt linked to the interrupted one; base is not re-run.
    rep = {r["run_key"]: r for r in execute_experiment(study, exp)}
    assert rep["base-s0"]["action"] == "skipped_completed"
    assert rep["var-s0"]["action"] == "executed"
    assert study.attempt(exp, f"{exp}.var.s0.a2").retry_of == fake.id


def test_live_process_identity_is_respected(study):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        time.sleep(0.2)
        from researchorchestra.schemas.records import AttemptProvenance, RunAttempt

        att = RunAttempt(id=f"{exp}.base.s0.a1", experiment_id=exp, condition_id="base", seed=0, run_key="base-s0",
                         attempt_number=1, argv=["x"], cwd=".", started_at="2026-01-01T00:00:00Z",
                         status="running", process=process_identity(proc.pid),
                         provenance=AttemptProvenance(category="fresh_execution", data_nature="synthetic"))
        study.save_json(study.attempt_path(exp, att.id), att)
        changes = reconcile(study)
        assert changes[0]["action"] == "still_running"
        rep = {r["run_key"]: r for r in execute_experiment(study, exp)}
        assert rep["base-s0"]["action"] == "skipped_running"  # no duplicate execution
    finally:
        proc.kill()
        proc.wait()


def test_resume_does_not_rerun_completed_work(study):
    from researchorchestra.status import resume

    exp = setup_toy(study)
    execute_experiment(study, exp)
    n = len(study.attempts(exp))
    out = resume(study)
    assert out["reconciled_attempts"] == []
    assert len(study.attempts(exp)) == n
    assert all(p.status == "done" for p in plan_runs(study, study.definition(exp)))


def test_concurrent_transactions_serialize(study):
    code = (
        "import sys\nfrom pathlib import Path\nfrom researchorchestra.project import Study\n"
        "s = Study(Path(sys.argv[1]))\n"
        "for _ in range(15):\n"
        "    with s.state.transaction('t', 'inc') as st:\n"
        "        st.next_id('ctr')\n")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(study.root)]) for _ in range(4)]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    assert study.state.read().counters["ctr"] == 60  # no lost updates
    hist = (study.ro_dir / "history.jsonl").read_text().strip().splitlines()
    assert len(hist) >= 60


def test_grouping_constraint_violation_blocks_execution(study):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    p = study.definition_path(exp)
    p.write_text(p.read_text().replace("grouping_keys: []", "grouping_keys:\n    - subject_id"))
    atomic_write_text(study.root / "data" / "toy_splits.json",
                      '{"groups": {"train": {"subject_id": ["s1", "s2"]}, "test": {"subject_id": ["s2"]}}}')
    from researchorchestra.runs import register_dataset

    register_dataset(study, "toy-data", ["data/toy.csv"], "synthetic", "toy", split_manifest="data/toy_splits.json")
    with pytest.raises(PolicyViolation, match="subject_id=s2"):
        execute_experiment(study, exp)


def test_preflight_and_status_require_the_experiment_code(study):
    from researchorchestra.runs import preflight
    from researchorchestra.status import project_status

    exp = setup_toy(study)
    (study.root / "src" / "toy.py").unlink()
    probs = " ".join(preflight(study, study.definition(exp)))
    assert "src/toy.py does not exist" in probs and f"/research-implement {exp}" in probs
    acts = " ".join(project_status(study)["next_actions"])
    assert f"{exp} has no code yet" in acts and f"`ro run {exp}`" not in acts


def test_implement_packet_names_entry_point_and_keeps_code_in_the_study(study):
    from researchorchestra.research_tasks import prepare

    exp = setup_toy(study)
    t = prepare(study, "implement", exp)
    outs = {o.path for o in t.expected_outputs}
    assert {"src", "src/toy.py", "configs/toy.yaml"} <= outs
    text = " ".join(t.constraints)
    assert "src/toy.py" in text and "NanoResearch workspace" in text and "SLURM" in text
    assert any(i.path.endswith("data-contracts.md") for i in t.instructions)


def test_attempt_ids_keep_condition_ids_intact(study):
    cond = [{"id": "base", "label": "Baseline", "role": "baseline", "description": "b", "config_overrides": {"base": 1.0}},
            {"id": "temp-scaling-val", "label": "Variant", "role": "treatment", "description": "v",
             "config_overrides": {"base": 0.5}}]
    exp = setup_toy(study, toy_definition(conditions=cond, seeds=(0,)))
    execute_experiment(study, exp)
    ids = sorted(a.id for a in study.attempts(exp))
    assert ids == [f"{exp}.base.s0.a1", f"{exp}.temp-scaling-val.s0.a1"]


def test_run_on_another_host_is_not_marked_interrupted_within_its_time_limit(study):
    """Cluster use: a run started on a GPU node and checked from the login node (shared filesystem)."""
    from datetime import datetime, timedelta

    from researchorchestra.schemas.records import AttemptProvenance, RunAttempt

    exp = setup_toy(study, toy_definition(seeds=[0], timeout=60))

    def remote_attempt(started: datetime) -> RunAttempt:
        return RunAttempt(id=f"{exp}.base.s0.a1", experiment_id=exp, condition_id="base", seed=0, run_key="base-s0",
                          attempt_number=1, argv=["x"], cwd=".", status="running",
                          started_at=started.isoformat().replace("+00:00", "Z"),
                          process={"pid": 4242, "start_ticks": 1, "boot_id": "other-boot", "host": "GPU-NODE-X"},
                          provenance=AttemptProvenance(category="fresh_execution", data_nature="synthetic"))

    now = datetime.now(UTC)
    att = remote_attempt(now)
    study.save_json(study.attempt_path(exp, att.id), att)
    changes = reconcile(study)
    assert changes[0]["action"] == "running_on_other_host" and changes[0]["host"] == "GPU-NODE-X"
    assert study.attempt(exp, att.id).status == "running"
    rep = {r["run_key"]: r for r in execute_experiment(study, exp)}
    assert rep["base-s0"]["action"] == "skipped_running"  # no duplicate launch from the login node
    # past timeout + kill grace + margin the executor would have killed it: safe to mark interrupted
    att = remote_attempt(now - timedelta(hours=2))
    study.save_json(study.attempt_path(exp, att.id), att)
    assert reconcile(study)[0]["action"] == "marked_interrupted"


def test_missing_interpreter_warns_in_doctor_and_blocks_runs(tmp_path):
    """A study may be created before its experiment environment exists (found while setting up a GPU study)."""
    from researchorchestra.project import Study
    from researchorchestra.runs import preflight
    from researchorchestra.scaffold import init_study
    from researchorchestra.status import doctor

    missing = str(tmp_path / "envs" / "not-yet" / "bin" / "python")
    init_study(tmp_path / "s", name="s", python=missing, install_integrations=False)
    st = Study(tmp_path / "s")
    chk = next(c for c in doctor(st)["checks"] if c["check"].startswith("execution.python exists"))
    assert chk["warning"] and "not found yet" in chk["detail"]
    exp = setup_toy(st)
    assert any("execution.python" in p and "not found" in p for p in preflight(st, st.definition(exp)))
