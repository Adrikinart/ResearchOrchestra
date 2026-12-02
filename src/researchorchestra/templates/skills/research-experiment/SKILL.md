---
name: research-experiment
description: Execute a defined ResearchOrchestra experiment with the bounded local executor (timeouts, logs, provenance, hashes), inspect failures, retry within limits and exclude runs with reasons. Use whenever experiment runs must be launched or resumed.
argument-hint: "<exp-id>"
---

# research-experiment

## Purpose
Produce execution records that can later become evidence. Only `ro run` creates them.

## Required inputs
A defined experiment (`ro experiment validate <exp-id>` passes) within the recorded budget.

## CLI operations
```bash
ro run <exp-id>                         # skips completed runs, re-runs stale ones, retries failures
ro run <exp-id> --condition baseline --seed 0
ro status                               # run counts: done / stale / failed / pending / running
ro attempt exclude <exp-id> <attempt-id> --reason "..." --by "<name>"   # keeps history
ro resume                               # reconcile interrupted runs (PID + start time), no re-execution
```
Inspect `results/<exp>/<run-key>/<attempt-id>/{stdout,stderr}.log` for failures.

## Upstream workflow reference
NanoResearch execution is **not** used to launch runs in V1 (its default is SLURM with 30-day
limits). If a linked NanoResearch workspace already executed an experiment, import it instead
(`ro nanoresearch import`); the CLI refuses to execute a definition whose upstream execution is
recorded as completed or running.

## Expected artifacts
`experiments/<exp>/attempts/*.json`, `results/<exp>/<run-key>/<attempt>/` (logs, outputs,
resolved config, source manifest/snapshot, metric_records.json).

## Completion checks
`ro status` shows every run `done`; failed/timed-out attempts remain recorded with their reason.

## Recovery
Fix code or config and re-run (`max_attempts_per_run` applies per unchanged inputs). Never edit
outputs or attempt records. A protocol change after execution started requires `ro decide protocol`.
