# Experimental Log

## 1. Experimental Setup

* **Experiment exp-001 (confirmatory):** L2 weight decay vs no weight decay for SGD linear regression (synthetic demo).
* **Datasets:** synthetic-linear-v1 (synthetic data). Synthetic linear-regression data: 30 correlated features from 5 latent factors, sparse ground-truth weights, Gaussian noise. Split sizes (train: 40, val: 100, test: 500). Split method: random permutation by generator seed 1234; index lists in data/splits_v1.json; protected evaluation split(s): test; model-selection split: val; splits frozen: yes.
* **Evaluation Metrics:** Test MSE = mean squared error on the test split (units: squared target units; lower is better; split: test; per-run aggregation: mean over test examples; unit of analysis: test example); Test MAE = mean absolute error on the test split (units: target units; lower is better; split: test; per-run aggregation: mean over test examples; unit of analysis: test example); Validation MSE = mean squared error on the validation split (units: squared target units; lower is better; split: val; per-run aggregation: mean over validation examples; unit of analysis: validation example).
* **Baselines Compared:** No weight decay (minibatch SGD without weight decay) versus Weight decay 0.05 (minibatch SGD with L2 weight decay lambda = 0.05 fixed a priori).
* **Implementation Details:** We ran each condition with seeds 0, 1, 2 (3 independent training runs per condition) on CPU with a per-run timeout of 60 s. Seeds are the unit for the reported means and standard deviations; examples within a run are not treated as independent replicates of the comparison.
<!-- src: records/definitions/exp-001.yaml sha256:2082fcac24411dd5b14eedbe5fec10e7ae54dbee137f9f740ebb61b9f4cb5542 -->
<!-- src: records/datasets/synthetic-linear-v1.json sha256:4b62d573898eba0e3d453cdb236cbc20b51dfda22ef3272f09137937377f8e99 -->

## 2. Raw Numeric Data

<!-- src: tables/exp-001_main.csv sha256:4ceda12639a8ed5f9ff0fb98c482c468481bfb735e045863dea5829be88d5304 -->
**Main comparison for exp-001: mean and sample standard deviation across seeds**

| Condition | Role | Test MSE (mean) | Test MSE (SD) | Test MAE (mean) | Test MAE (SD) | Validation MSE (mean) | Validation MSE (SD) | Seeds |
|---|---|---|---|---|---|---|---|---|
| No weight decay | baseline | 1.777 | 0.051 | 1.044 | 0.016 | 1.215 | 0.013 | 3 |
| Weight decay 0.05 | treatment | 1.729 | 0.018 | 1.030 | 0.006 | 1.199 | 0.004 | 3 |

<!-- src: tables/exp-001_per_run.csv sha256:7411e00e5376f01c19e3d3f4bd5aa572d9716edd7c3808e5184dcf06548584f0 -->
**Per-run values for exp-001 (included runs only)**

| Condition | Seed | Test MSE | Test MSE CI low | Test MSE CI high | Test MAE | Validation MSE |
|---|---|---|---|---|---|---|
| No weight decay | 0 | 1.727 | 1.508 | 1.968 | 1.029 | 1.206 |
| No weight decay | 1 | 1.773 | 1.555 | 2.029 | 1.042 | 1.210 |
| No weight decay | 2 | 1.830 | 1.582 | 2.073 | 1.060 | 1.230 |
| Weight decay 0.05 | 0 | 1.711 | 1.491 | 1.938 | 1.024 | 1.197 |
| Weight decay 0.05 | 1 | 1.732 | 1.513 | 1.975 | 1.030 | 1.197 |
| Weight decay 0.05 | 2 | 1.746 | 1.511 | 1.980 | 1.036 | 1.204 |

<!-- src: tables/exp-001_runs.csv sha256:aa244933272a7d53fe5527dc9c0f5341172585727d3cf948d6476ad58b85e08f -->
**Run accounting for exp-001**

| Condition | Seed | Attempts | Final status | Included | Reason |
|---|---|---|---|---|---|
| No weight decay | 0 | 1 | succeeded | yes |  |
| No weight decay | 1 | 1 | succeeded | yes |  |
| No weight decay | 2 | 1 | succeeded | yes |  |
| Weight decay 0.05 | 0 | 1 | succeeded | yes |  |
| Weight decay 0.05 | 1 | 1 | succeeded | yes |  |
| Weight decay 0.05 | 2 | 1 | succeeded | yes |  |

## 3. Qualitative Observations

* The Weight decay 0.05 condition had a lower mean Test MSE than the No weight decay condition on the test split (1.729 versus 1.777); its per-seed value was lower than the No weight decay value for the same seed in 3 of 3 seeds.
* For exp-001, 6 runs were included; 0 unsuccessful attempts and 0 excluded attempts are preserved in the run accounting with their reasons.
* exp-001 uses the synthetic dataset 'synthetic-linear-v1'. These are demonstration/simulation results and are not evidence about real-world data or human behaviour.
* exp-001: 3 seed(s) per condition on one fixed data split; the reported SD across seeds reflects optimization variability only, not variability over datasets or splits.
* No statistical significance test was computed for any comparison in this snapshot.
<!-- src: records/aggregates.json sha256:35d046fb39c537045286f00190376d8629e9ae325514b2d4f7903494d6192c64 -->
<!-- src: LIMITATIONS.md sha256:f2f358c375f4a7857b1371d73bb08184b825e6b9ab7705c7f2f4000902963e3e -->
