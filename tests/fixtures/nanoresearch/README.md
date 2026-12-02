# NanoResearch fixture workspaces (CONSTRUCTED)

**These are constructed test fixtures. They are NOT outputs of a real NanoResearch run.** No
literature was searched, no code was generated and no experiment was executed. All topics, paper
titles, dataset names and numbers are placeholders chosen to exercise the adapter
(`src/researchorchestra/adapters/nanoresearch.py`); they carry no scientific meaning.

The shapes were derived by reading the pinned NanoResearch checkout at commit
`584fd06f295bda51712311794e63ee7b7a68f930` (`upstream/NanoResearch`):

| Fixture file(s) | Derived from (upstream) |
|---|---|
| `python_v11/manifest.json` | `nanoresearch/schemas/manifest.py` (`WorkspaceManifest`, `StageRecord`, `ArtifactRecord`, schema `1.1`); `nanoresearch/pipeline/workspace.py` (`register_artifact`: relative path + md5 checksum); `.claude/commands/status.md` (UPPERCASE keys, extra `INIT`/`FORMAT_FIX` stages) |
| `python_v11/papers/ideation_output.json` | `nanoresearch/schemas/ideation.py` (`IdeationOutput`, `Hypothesis`, `GapAnalysis`), `nanoresearch/schemas/evidence.py` |
| `python_v11/plans/experiment_blueprint.json` | `nanoresearch/schemas/experiment.py` (`ExperimentBlueprint`, `ExperimentRunSpec`, `MinimumSuccessCriteria`) |
| `python_v11/plans/coding_output.json` | `nanoresearch/agents/coding.py` (result dict with absolute `code_dir`) |
| `python_v11/plans/execution_output.json` | `nanoresearch/agents/execution/__init__.py` (`final_result` keys) and `_result_collector_helpers.py` (collected `metrics`, `run_manifest`) |
| `python_v11/plans/analysis_output.json` | `nanoresearch/agents/analysis/__init__.py` (`analysis`, `computational_analysis`, `figures`, `execution_output`, `experiment_summary`, `experiment_summary_path`) |
| `python_v11/code/results/metrics.json` | `nanoresearch/schemas/experiment.py` (`ExperimentResults`, `MethodResult`, `MetricResult`, `AblationResult`, `TrainingLogEntry`) |
| `python_v11/code/results/run_manifest.json` | `_result_collector_helpers.py` (`{"runs": [...]}`, success statuses `success/completed/ok/partial`, `failure_reason`) |
| `claude_cmd/manifest.json` | `.claude/commands/research.md` (lowercase stage keys, artifact path strings, no `schema_version`) |
| `claude_cmd/papers/ideation_output.json` | `.claude/commands/ideation.md` (output JSON block) |
| `claude_cmd/plans/experiment_blueprint.json` | `.claude/commands/planning.md` (output JSON block) |
| `claude_cmd/plans/execution_output.json`, `coding_output.json` | `.claude/commands/experiment.md` (free-form "results summary" / generated file list) |
| `claude_cmd/plans/analysis_output.json` | `.claude/commands/analysis.md` (output JSON block) |
| `claude_cmd/experiment/results/metrics.json` | `ExperimentResults` shape placed where the command dialect keeps results (`experiment/results/`) |
| `unsupported/` | a valid v1.1 manifest plus a blueprint that matches neither blueprint shape (must be rejected) |

Deliberate fixture properties (asserted by `tests/test_nanoresearch_adapter.py`):

* `python_v11` records `code_dir` as an absolute path on the original machine, outside the
  fixture workspace, so the adapter must fall back to `code/results/` (the deep pipeline's
  `CodingAgent` uses `<workspace>/experiment`; `WORKSPACE_DIRS` and the standard pipeline's
  `ExperimentAgent` use `<workspace>/code`).
* `python_v11` run `ablation_no_gating` failed upstream; `No Dropout` reports no `nll`; the blueprint
  metric `ece` is never reported; `Standard Dropout`'s `nll` has `std: null`.
* `python_v11/plans/analysis_output.json` contains a narrative number (0.99) that does not appear
  in any measurement; it must never become a metric record.

The fixtures were generated once by a small script so that the md5 checksums in
`python_v11/manifest.json` match the files; edit them by hand only if you also update those checksums.
