"""Train and evaluate a linear regression model with minibatch SGD (SYNTHETIC demo).

Reads a resolved ResearchOrchestra config (--config), trains on the train split, reports MSE on
val and test plus MAE on test, with a percentile-bootstrap 95% interval over test examples for test
MSE. No model selection uses the test split. Writes metrics.json (run-metrics contract) and
predictions.csv to --output-dir.
"""
import argparse
import json
import os

import numpy as np

p = argparse.ArgumentParser()
p.add_argument("--config", required=True)
p.add_argument("--output-dir", required=True)
a = p.parse_args()
cfg = json.load(open(a.config))

data = np.loadtxt(cfg["data_csv"], delimiter=",", skiprows=1)
X, y = data[:, :-1], data[:, -1]
splits = json.load(open(cfg["splits_json"]))["splits"]
tr, va, te = (np.array(splits[k]) for k in ("train", "val", "test"))
mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-12                    # standardize with train statistics only
Xs = (X - mu) / sd

rng = np.random.default_rng(cfg["seed"])
w = rng.normal(scale=0.1, size=X.shape[1])
b = 0.0
lr, wd, bs = cfg["lr"], cfg["weight_decay"], cfg["batch_size"]
for _epoch in range(cfg["epochs"]):
    order = rng.permutation(tr)
    for i in range(0, len(order), bs):
        bi = order[i: i + bs]
        err = Xs[bi] @ w + b - y[bi]
        w -= lr * (2 * Xs[bi].T @ err / len(bi) + 2 * wd * w)
        b -= lr * 2 * err.mean()

def predict(ix):
    return Xs[ix] @ w + b

def mse(ix):
    return float(np.mean((predict(ix) - y[ix]) ** 2))

sq = (predict(te) - y[te]) ** 2
boot_rng = np.random.default_rng(10_000 + cfg["seed"])
boots = [float(np.mean(sq[boot_rng.integers(0, len(sq), len(sq))])) for _ in range(cfg["bootstrap_resamples"])]
lo, hi = np.percentile(boots, [2.5, 97.5])
metrics = [
    {"name": "test_mse", "value": mse(te), "split": "test", "n_units": int(len(te)),
     "units": "squared target units",
     "uncertainty": {"kind": "ci", "level": 0.95, "low": float(lo), "high": float(hi),
                     "method": "percentile bootstrap over test examples (resampling examples with replacement)",
                     "n_resamples": cfg["bootstrap_resamples"]}},
    {"name": "test_mae", "value": float(np.mean(np.abs(predict(te) - y[te]))), "split": "test",
     "n_units": int(len(te)), "units": "target units"},
    {"name": "val_mse", "value": mse(va), "split": "val", "n_units": int(len(va)), "units": "squared target units"},
]
os.makedirs(a.output_dir, exist_ok=True)
json.dump({"schema": "researchorchestra.run_metrics/1", "metrics": metrics},
          open(os.path.join(a.output_dir, "metrics.json"), "w"), indent=1)
with open(os.path.join(a.output_dir, "predictions.csv"), "w") as f:
    f.write("row,split,y_true,y_pred\n")
    for i, yp in zip(te, predict(te), strict=True):
        f.write(f"{int(i)},test,{y[i]:.10f},{yp:.10f}\n")
print(json.dumps({m["name"]: m["value"] for m in metrics}))
