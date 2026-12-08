"""Shared fixtures. All tests run in isolated temporary directories, with no network, model API,
paid service, GPU or private data. Tests marked ``upstream`` execute scripts from the pinned local
upstream checkouts (they never fetch)."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from researchorchestra.project import Study
from researchorchestra.research import add_experiment, add_hypothesis, add_question
from researchorchestra.runs import register_dataset
from researchorchestra.scaffold import init_study
from researchorchestra.upstream import status as upstream_status
from researchorchestra.util import atomic_write_text, dump_yaml


def upstream_available() -> bool:
    try:
        return bool(upstream_status("paperorchestra")["ok"] and upstream_status("nanoresearch")["ok"])
    except Exception:
        return False


requires_upstream = pytest.mark.skipif(not upstream_available(),
                                       reason="pinned upstream checkouts missing; run `ro upstream sync`")


# A tiny, deterministic study program used by execution tests. It honours the run-metrics contract and
# a few behaviours selected through the condition's config ("mode").
TOY_PROGRAM = textwrap.dedent('''
    import json, os, sys, time
    cfg = json.load(open(sys.argv[sys.argv.index("--config") + 1]))
    out = sys.argv[sys.argv.index("--out") + 1]
    mode = cfg.get("mode", "ok")
    if mode == "sleep":
        time.sleep(60)
    if mode == "crash":
        print("deliberate failure", file=sys.stderr)
        sys.exit(3)
    value = cfg.get("base", 1.0) + 0.01 * cfg["seed"]
    metrics = [{"name": "score", "value": value, "split": "test", "n_units": 10}]
    if mode != "missing_metric":
        metrics.append({"name": "aux", "value": value * 2, "split": "val", "n_units": 5})
    json.dump({"schema": "researchorchestra.run_metrics/1", "metrics": metrics}, open(os.path.join(out, "metrics.json"), "w"))
    open(os.path.join(out, "predictions.csv"), "w").write("i,y\\n0,1\\n")
    if mode == "nested":
        for sub in ("a", "b"):
            os.makedirs(os.path.join(out, sub), exist_ok=True)
            open(os.path.join(out, sub, "x.txt"), "w").write(sub)
''')


def toy_definition(conditions=None, seeds=(0, 1), timeout=30, exp_id=None) -> dict:
    conditions = conditions or [
        {"id": "base", "label": "Baseline", "role": "baseline", "description": "base", "config_overrides": {"base": 1.0}},
        {"id": "var", "label": "Variant", "role": "treatment", "description": "variant",
         "config_overrides": {"base": 0.5}},
    ]
    d = {
        "title": "toy experiment", "hypothesis_id": "h-001",
        "protocol": {"id": "toy-protocol", "version": "1", "path": "research/protocols/toy-v1.md"},
        "comparison": {"kind": "baseline_vs_variant", "description": "variant vs base",
                       "baseline": conditions[0]["id"], "treatments": [c["id"] for c in conditions[1:]]},
        "conditions": conditions,
        "dataset": {"id": "toy-data", "manifest": "data/manifests/toy-data.json",
                    "split_policy": {"method": "fixed index split", "seed": 0, "protected_splits": ["test"],
                                     "selection_split": "val", "frozen": True}},
        "command": {"argv": ["{python}", "src/toy.py", "--config", "{config}", "--out", "{output_dir}"],
                    "cwd": ".", "output_contract": {"metrics_file": "metrics.json", "required_files": ["predictions.csv"]}},
        "config": "configs/toy.yaml",
        "metrics": [
            {"name": "score", "definition": "toy score", "units": "points", "direction": "minimize", "split": "test",
             "aggregation": "mean over test examples", "unit_of_analysis": "test example", "primary": True,
             "display_decimals": 3},
            {"name": "aux", "definition": "aux score", "units": "points", "direction": "minimize", "split": "val",
             "aggregation": "mean over val examples", "unit_of_analysis": "val example", "required": True},
        ],
        "seeds": list(seeds),
        "resources": {"device": "cpu", "timeout_seconds": timeout, "max_attempts_per_run": 2},
    }
    if exp_id:
        d["id"] = exp_id
    return d


def setup_toy(study: Study, definition: dict | None = None) -> str:
    root = study.root
    atomic_write_text(root / "src" / "toy.py", TOY_PROGRAM)
    atomic_write_text(root / "configs" / "toy.yaml", "base: 1.0\nmode: ok\n")
    atomic_write_text(root / "research" / "protocols" / "toy-v1.md", "# Toy protocol v1\nTest split is protected.\n")
    atomic_write_text(root / "data" / "toy.csv", "x,y\n1,2\n")
    atomic_write_text(root / "data" / "toy_splits.json", '{"train":[0],"val":[0],"test":[0]}')
    register_dataset(study, "toy-data", ["data/toy.csv"], "synthetic", "toy data",
                     split_manifest="data/toy_splits.json", split_sizes={"train": 1, "val": 1, "test": 1})
    if not study.questions():
        add_question(study, "Does the variant lower the toy score?", motivation="testing", expected_contribution="tests")
        add_hypothesis(study, "The variant lowers the toy score.", question_id="q-001", predictions=["lower score"])
    d = definition or toy_definition()
    p = root / "experiments" / "_drafts" / "toy.yaml"
    atomic_write_text(p, dump_yaml(d))
    defn, _ = add_experiment(study, p)
    return defn.id


@pytest.fixture
def study(tmp_path: Path) -> Study:
    init_study(tmp_path / "study", name="test-study", python=sys.executable, install_integrations=False)
    return Study(tmp_path / "study")


@pytest.fixture
def po_study(tmp_path: Path) -> Study:
    if not upstream_available():
        pytest.skip("pinned upstream checkouts missing; run `ro upstream sync`")
    init_study(tmp_path / "study", name="po-study", python=sys.executable, install_integrations=True)
    return Study(tmp_path / "study")
