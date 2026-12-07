---
name: research-status
description: Show ResearchOrchestra study status and resume safely — awaiting agent tasks, run counts, stale work with reasons, snapshot/manuscript currency, release conditions, and the next valid actions — without re-running completed work. Use at the start of every session or after an interruption.
argument-hint: ""
---

# research-status

## Purpose
Know exactly where the study stands and what to do next.

## Required inputs
None.

## CLI operations
```bash
ro status            # human summary; add --json for automation
ro resume            # reconcile interrupted runs (recorded PID + start time + boot id), adopt
                     # published-but-unrecorded artifacts, raise lagging id counters, mark stale work,
                     # list next actions
ro task list --status awaiting_agent
ro doctor
```

## Upstream workflow reference
NanoResearch status/resume commands describe its own manifest; for linked NanoResearch workspaces use
`ro nanoresearch inspect <ws>` (read-only) rather than editing their manifests.

## Expected artifacts
None (read-only), except state reconciliation by `ro resume`.

## Completion checks
`next_actions` is empty (`nothing pending`) or each listed action has an owner.

## Recovery
`ro status` also counts questions, hypotheses and findings by status (`Records:`). Before following a
suggested `ro evidence freeze`, check the active snapshot: a plain freeze makes the new snapshot active, and
a manuscript on the old one then fails release condition R3; the suggestion says `--keep-active` when that
applies.
If `uncommitted_journal_entries` is non-zero, a transaction was interrupted before committing: the
committed state is intact; inspect `.researchorchestra/history.jsonl` and re-run the interrupted command.
