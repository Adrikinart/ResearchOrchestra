"""Generate the SYNTHETIC demonstration dataset (deterministic, no downloads).

y = X w* + noise, with correlated features and few training examples relative to the feature
dimension, so an unregularized linear model overfits. Writes a CSV with fixed float formatting
and a split manifest listing row indices per split.
"""
import argparse
import json
import os

import numpy as np

p = argparse.ArgumentParser()
p.add_argument("--out", required=True)
p.add_argument("--seed", type=int, default=1234)
p.add_argument("--n-train", type=int, default=40)
p.add_argument("--n-val", type=int, default=100)
p.add_argument("--n-test", type=int, default=500)
p.add_argument("--dim", type=int, default=30)
a = p.parse_args()

rng = np.random.default_rng(a.seed)
n = a.n_train + a.n_val + a.n_test
latent = rng.normal(size=(n, 5))
mix = rng.normal(size=(5, a.dim))
X = latent @ mix + 0.5 * rng.normal(size=(n, a.dim))          # correlated features
w = np.zeros(a.dim)
w[:6] = rng.normal(scale=1.0, size=6)                           # sparse ground truth
y = X @ w + rng.normal(scale=1.0, size=n)
idx = rng.permutation(n)
splits = {"train": sorted(idx[: a.n_train].tolist()),
          "val": sorted(idx[a.n_train: a.n_train + a.n_val].tolist()),
          "test": sorted(idx[a.n_train + a.n_val:].tolist())}
os.makedirs(a.out, exist_ok=True)
with open(os.path.join(a.out, "synthetic_linear_v1.csv"), "w") as f:
    f.write(",".join([f"x{i}" for i in range(a.dim)] + ["y"]) + "\n")
    for row, target in zip(X, y, strict=True):
        f.write(",".join(f"{v:.10f}" for v in row) + f",{target:.10f}\n")
with open(os.path.join(a.out, "splits_v1.json"), "w") as f:
    json.dump({"generator_seed": a.seed, "splits": splits}, f, indent=1, sort_keys=True)
print(f"wrote {n} rows ({a.n_train}/{a.n_val}/{a.n_test}) to {a.out}")
