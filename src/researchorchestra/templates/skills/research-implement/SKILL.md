---
name: research-implement
description: Implement or adapt study code (src/, configs/) for a ResearchOrchestra experiment definition so that runs write the run-metrics contract to $RO_OUTPUT_DIR. Use when an experiment is defined but its code does not exist or must change.
argument-hint: "<exp-id>"
---

# research-implement

## Purpose
Write the model/training/evaluation code that `ro run` will execute, honoring the definition's
conditions, seeds, split policy and output contract. Connecting existing PyTorch code is usually a thin
entry point that reads `--config` and writes `metrics.json`.

## Required inputs
- `experiments/<exp-id>/definition.yaml` and its protocol document.
- `.researchorchestra/reference/data-contracts.md` (run metrics file format).

## CLI operations
```bash
ro task prepare implement <exp-id>
ro experiment validate <exp-id>     # includes preflight: protocol, dataset hashes, budget, secrets
# optional smoke test without recording results: run your entry point on a tiny config manually,
# in the form `ro run` passes it: JSON (resolved_config.json), where YAML integer keys are strings
ro task complete <T-id>
```

## Upstream workflow reference
NanoResearch experiment command, coding phase only
(`.researchorchestra/vendor/nanoresearch/reference/.claude/commands/experiment.md`, Phase 2).
Phase 1 (venv + unbounded installs + dataset downloads) and Phase 3 (SLURM/`run_all.sh`) are replaced
by the study environment and `ro run` with the configured limits.

## Expected artifacts
Source files under the definition's `source_paths` (default `src/`) and configs under `configs/`.

## Completion checks
Preflight passes; code reads the seed and condition from the resolved config; it selects models only
on the selection split; it reports missing values as `null` with `missing_reason`.

## Recovery
Changing code after runs makes them stale (source digest). That is expected: re-run with `ro run`.
Never copy numbers from an earlier run into code or configs.
