# Connecting existing PyTorch training code

ResearchOrchestra does not provide a training framework. It runs your entry point as an argument
vector and needs two things from it:

1. Read the resolved config passed via `{config}` (JSON; base config + condition overrides + `seed`
   + `condition`). The same path is in `RO_CONFIG`; `RO_SEED`, `RO_CONDITION` and `RO_OUTPUT_DIR`
   are also set.
2. Write `$RO_OUTPUT_DIR/metrics.json` in the run-metrics format, plus any `required_files`
   (e.g. predictions). Exit non-zero on failure.

Minimal adapter around an existing `train.py`:

```python
# src/ro_entry.py
import json, os, sys, torch
from mypkg.train import train_and_evaluate       # your existing code

cfg = json.load(open(sys.argv[sys.argv.index("--config") + 1]))
torch.manual_seed(cfg["seed"])
torch.use_deterministic_algorithms(cfg.get("deterministic", False))
res = train_and_evaluate(cfg)                     # must not select on the protected test split
out = os.environ["RO_OUTPUT_DIR"]
json.dump({"schema": "researchorchestra.run_metrics/1", "metrics": [
    {"name": "test_nss", "value": res.get("test_nss"), "split": "test", "n_units": res["n_test_subjects"],
     "missing_reason": None if res.get("test_nss") is not None else "evaluation skipped"}]},
    open(os.path.join(out, "metrics.json"), "w"))
```

```yaml
# excerpt of experiments/exp-00N/definition.yaml
command:
  argv: ["{python}", "src/ro_entry.py", "--config", "{config}"]
  cwd: "."
  output_contract: {metrics_file: metrics.json, required_files: []}
resources: {device: gpu, timeout_seconds: 7200, max_attempts_per_run: 1}
```

GPU use requires `budget.allow_gpu: true`, `budget.device: gpu` and a larger
`max_run_timeout_seconds` in `researchorchestra.yaml`, followed by a recorded decision
(`ro decide budget --by <you> --rationale ...`). Set `execution.python` to the environment that has
your dependencies (e.g. a conda env's python). Large checkpoints and datasets stay outside Git:
register datasets by path and hash (`ro data register ... --file /data/...`); external files are
recorded with `storage: external`. Checkpoints written to `$RO_OUTPUT_DIR` are hashed; above
`evidence.materialize_max_bytes` a snapshot references them by hash instead of copying them.

## Optional integrations (not part of V1)
| Tool | Status | How to use today |
| --- | --- | --- |
| Lightning / Hydra | future | call them inside your entry point; pass the resolved config to Hydra via `--config-path`/overrides |
| MLflow / W&B | future | log from your code if you want dashboards; ResearchOrchestra's evidence comes only from `metrics.json` and recorded artifacts |
| DVC | future | version large data with DVC and register the materialized files (hashes) with `ro data register` |
| Optuna | future | hyperparameter search must use the selection split; record the final configuration as a definition and run it with `ro run` |
| SLURM | future (`execution.cluster` reserved) | not implemented; V1 executes locally and sequentially |

These are listed so nobody mistakes them for implemented adapters. No empty adapters exist in the code.
