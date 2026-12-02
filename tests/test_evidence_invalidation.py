"""Offline core tests: normalization fidelity, evidence validation, snapshots, invalidation scope,
crash recovery of publication."""

from __future__ import annotations

import csv
import shutil

import pytest

from conftest import setup_toy, toy_definition
from researchorchestra.errors import ValidationFailed
from researchorchestra.evidence import freeze, snapshot_freshness, verify_snapshot
from researchorchestra.runs import exclude_attempt, execute_experiment, plan_runs, register_dataset
from researchorchestra.status import adopt_orphans, project_status, refresh_staleness
from researchorchestra.util import atomic_write_text, make_writable, read_json, round_display


def test_metric_fields_survive_normalization_and_rendering(study):
    exp = setup_toy(study)
    execute_experiment(study, exp)
    att = next(a for a in study.attempts(exp) if a.run_key == "var-s1")
    rec = next(r for r in study.metric_records(att) if r.metric == "score")
    assert rec.value == pytest.approx(0.51) and rec.units == "points" and rec.split == "test"
    assert rec.aggregation == "mean over test examples" and rec.n_units == 10 and rec.direction == "minimize"
    assert rec.source.pointer == "/metrics/0/value" and rec.source.sha256
    snap, _ = freeze(study, [exp])
    d = study.snapshot_dir(snap.id)
    rows = {r["condition"]: r for r in csv.DictReader(open(d / "tables" / f"{exp}_main.csv"))}
    raw = float(rows["Variant"]["score_mean"])
    assert raw == pytest.approx((0.5 + 0.51) / 2)  # raw, unrounded mean in CSV
    cells = {c["cell"]: c for c in read_json(d / "tables" / f"{exp}_main.cells.json")}
    c = cells[f"{exp}_main/var/score_mean"]
    assert c["display"] == round_display(raw, 3) == "0.505" and c["units"] == "points" and c["split"] == "test"
    assert c["n_units"] == 2 and c["derived_from"] == [f"m:{exp}.var.s0.a1:score", f"m:{exp}.var.s1.a1:score"]
    assert "0.505" in (d / "tables" / f"{exp}_main.md").read_text()
    assert "0.505" in (d / "tables" / f"{exp}_main.tex").read_text()


def test_missing_metric_or_altered_artifact_blocks_snapshot(study):
    exp = setup_toy(study)
    execute_experiment(study, exp)
    att = study.attempts(exp)[0]
    out = next(o for o in att.outputs if o.path.endswith("predictions.csv"))
    p = study.abs(out.path)
    p.write_text(p.read_text() + "tampered\n")
    with pytest.raises(ValidationFailed, match="modified after the run"):
        freeze(study, [exp])
    assert study.snapshots() == []


def test_unvalidated_runs_block_snapshot(study):
    exp = setup_toy(study)
    execute_experiment(study, exp, conditions=["base"])
    with pytest.raises(ValidationFailed, match="no valid result"):
        freeze(study, [exp])


def test_snapshot_idempotent_immutable_and_superseded(study):
    exp = setup_toy(study)
    execute_experiment(study, exp)
    s1, c1 = freeze(study, [exp])
    s1b, c1b = freeze(study, [exp])
    assert c1 and not c1b and s1b.id == s1.id
    assert verify_snapshot(study, s1.id)["ok"]
    f = study.snapshot_dir(s1.id) / "tables" / f"{exp}_main.csv"
    assert not f.stat().st_mode & 0o222  # read-only
    make_writable(study.snapshot_dir(s1.id))
    f.write_text(f.read_text().replace("1.005", "0.900"))
    assert not verify_snapshot(study, s1.id)["ok"]


def test_exclusion_keeps_history_but_removes_from_summary(study):
    exp = setup_toy(study, toy_definition(seeds=[0, 1, 2]))
    execute_experiment(study, exp)
    exclude_attempt(study, exp, f"{exp}.var.s2.a1", "instrumentation bug found in log", "Researcher")
    snap, _ = freeze(study, [exp])
    assert {"attempt": f"{exp}.var.s2.a1", "reason": "instrumentation bug found in log", "by": "Researcher"} \
        in snap.excluded_attempts
    d = study.snapshot_dir(snap.id)
    rows = {r["condition"]: r for r in csv.DictReader(open(d / "tables" / f"{exp}_main.csv"))}
    assert rows["Variant"]["n_seeds"] == "2"
    acc = {(r["condition"], r["seed"]): r for r in csv.DictReader(open(d / "tables" / f"{exp}_runs.csv"))}
    assert acc[("Variant", "2")]["included"] == "no" and "instrumentation" in acc[("Variant", "2")]["reason"]
    assert any(a["id"] == f"{exp}.var.s2.a1" for a in read_json(d / "records" / "attempts.json"))


def _two_experiments(study):
    a = setup_toy(study, toy_definition(seeds=[0]))
    # experiment B: own source dir and config, same data
    (study.root / "src_b").mkdir()
    shutil.copy2(study.root / "src" / "toy.py", study.root / "src_b" / "toy.py")
    atomic_write_text(study.root / "configs" / "toy_b.yaml", "base: 2.0\nmode: ok\n")
    db = toy_definition(seeds=[0])
    db["config"] = "configs/toy_b.yaml"
    db["command"]["argv"][1] = "src_b/toy.py"
    db["source_paths"] = ["src_b"]
    b = setup_toy(study, db)
    # A uses only src/
    pa = study.definition_path(a)
    execute_experiment(study, a)
    execute_experiment(study, b)
    del pa
    return a, b


def test_config_change_invalidates_only_dependent_work(study):
    a, b = _two_experiments(study)
    sa, _ = freeze(study, [a])
    sb, _ = freeze(study, [b])
    atomic_write_text(study.root / "configs" / "toy_b.yaml", "base: 3.0\nmode: ok\n")
    pa = {p.run_key: p.status for p in plan_runs(study, study.definition(a))}
    pb = {p.run_key: p.status for p in plan_runs(study, study.definition(b))}
    assert set(pa.values()) == {"done"} and set(pb.values()) == {"stale"}
    assert snapshot_freshness(study, sa)["current"]
    fb = snapshot_freshness(study, sb)
    assert not fb["current"] and any("inputs changed" in r for r in fb["stale_reasons"])
    changes = refresh_staleness(study)
    assert [c["item"] for c in changes] == [f"snapshot:{sb.id}"]
    st = project_status(study)
    stale_runs = [e for e in st["experiments"] if e["id"] == b][0]["stale_runs"]
    assert stale_runs and "config_file" in (stale_runs[0]["reason"] or "")


def test_source_and_split_changes_invalidate_dependents(study):
    a, b = _two_experiments(study)
    atomic_write_text(study.root / "src" / "toy.py", (study.root / "src" / "toy.py").read_text() + "\n# edit\n")
    assert {p.status for p in plan_runs(study, study.definition(a))} == {"stale"}
    assert {p.status for p in plan_runs(study, study.definition(b))} == {"done"}
    # changing the split manifest and re-registering the dataset invalidates both (shared dataset)
    atomic_write_text(study.root / "data" / "toy_splits.json", '{"train":[0],"val":[],"test":[0]}')
    register_dataset(study, "toy-data", ["data/toy.csv"], "synthetic", "toy data",
                     split_manifest="data/toy_splits.json")
    assert {p.status for p in plan_runs(study, study.definition(b))} == {"stale"}


def test_published_but_unrecorded_snapshot_is_adopted(study):
    exp = setup_toy(study)
    execute_experiment(study, exp)
    snap, _ = freeze(study, [exp])
    # simulate a crash after the atomic rename but before the state update
    with study.state.transaction("test", "drop item") as st:
        del st.items[f"snapshot:{snap.id}"]
    (study.p("evidence") / ".staging-ev-0009").mkdir()
    acts = adopt_orphans(study)
    assert {"snapshot": snap.id, "adopted": True} in acts
    assert any("removed_unpublished_staging" in a for a in acts)
    assert study.state.read().items[f"snapshot:{snap.id}"].status == "completed"


def test_interrupted_journal_entry_is_detected(study):
    with open(study.ro_dir / "history.jsonl", "a") as fh:
        fh.write('{"revision": 999, "action": "interrupted"}\n')
    assert len(study.state.uncommitted_journal_entries()) == 1
    assert project_status(study)["uncommitted_journal_entries"] == 1


def test_sd_wording_follows_the_split_design(study):
    """Per-seed splits must not be described as 'one fixed data split' (found in a live study)."""
    import json

    from researchorchestra.evidence import split_mode
    from researchorchestra.research import add_experiment
    from researchorchestra.schemas.records import ExperimentDefinition
    from researchorchestra.util import dump_yaml

    fixed_exp = setup_toy(study)  # toy split policy declares seed 0 -> one fixed split
    assert split_mode(study, study.definition(fixed_exp)) == "fixed"
    atomic_write_text(study.root / "data" / "per_seed.json", json.dumps(
        {"seeds": {str(s): {"train": [0], "val": [0], "test": [0]} for s in (0, 1)}}))
    register_dataset(study, "toy-per-seed", ["data/toy.csv"], "synthetic", "toy data, one split per seed",
                     split_manifest="data/per_seed.json", split_sizes={"train": 1, "val": 1, "test": 1})
    d = toy_definition()
    d["dataset"].update(id="toy-per-seed", manifest="data/manifests/toy-per-seed.json")
    d["dataset"]["split_policy"]["seed"] = None
    draft = study.root / "experiments" / "_drafts" / "per_seed.yaml"
    atomic_write_text(draft, dump_yaml(d))
    defn, _ = add_experiment(study, draft)
    assert split_mode(study, defn) == "per_seed"
    d2 = ExperimentDefinition.model_validate({**d, "id": "exp-999", "dataset": {**d["dataset"], "id": "toy-data",
                                              "manifest": "data/manifests/toy-data.json"}})
    assert split_mode(study, d2) == "unknown"  # no global split seed and no per-seed manifest
    execute_experiment(study, defn.id)
    snap, _ = freeze(study, [defn.id])
    lim = (study.snapshot_dir(snap.id) / "LIMITATIONS.md").read_text()
    assert "each with its own data split" in lim and "one fixed data split" not in lim
    assert "split-to-split" in snap.policy["aggregation"]
