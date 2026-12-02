---
name: research-task
description: Execute one prepared ResearchOrchestra task packet by id (e.g. a NanoResearch ideation/planning/coding/analysis stage, a plan/implement/analyze task, or a review pass) exactly as its TASK.md specifies, then validate it with `ro task complete`. Use when `ro status` lists a task as awaiting_agent.
argument-hint: "<task-id, e.g. T-0002>"
---

# research-task

## Purpose
Generic executor for any awaiting task packet. The packet is the contract: inputs, pinned
instructions, expected outputs, constraints, completion checks and recovery steps.

## Required inputs
- A task id in `$ARGUMENTS` (list them with `ro task list --status awaiting_agent`).
- The packet `.researchorchestra/tasks/<task-id>/TASK.md`.

## CLI operations
```bash
ro task show <task-id>          # read the whole packet first
# ... do the work the packet describes, writing only its expected outputs ...
ro task complete <task-id>      # validates outputs, read-only inputs, kind-specific checks
ro status                       # see what the completed task unlocked
```
For `paperorchestra.write` packets prefer `/research-write`; for review passes `/research-review`
(they add stage-specific guidance on top of the packet).

## Upstream workflow reference
Load the pinned instruction files the packet lists, by explicit path:
- NanoResearch stages: `.researchorchestra/vendor/nanoresearch/reference/.claude/commands/<stage>.md`
  with the packet's adaptations (explicit workspace, no SLURM, no `~/.nanoresearch` discovery, no
  execution, budget limits).
- PaperOrchestra: `.claude/skills/<skill>/SKILL.md` (paths `skills/...` resolve against `.claude/`).

## Expected artifacts
Exactly the `expected_outputs` of the packet, nothing else.

## Completion checks
`ro task complete <task-id>` prints `machine validation PASSED`. Scientific judgments (snapshot reviews,
claim semantic reviews, proposal decisions) are separate and are recorded by the researcher.

## Recovery
If validation fails, the task becomes `failed_validation`: read the listed problems, fix only your
outputs (never the read-only inputs), and run `ro task complete` again. If the packet itself is wrong
or obsolete, ask the researcher; they can `ro task cancel <task-id> --reason ...` and prepare a new one.
