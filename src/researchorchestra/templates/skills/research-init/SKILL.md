---
name: research-init
description: Configure a ResearchOrchestra study after `ro init` — record the research question, check the budget, profile and pinned integrations (NanoResearch, PaperOrchestra), or import an existing NanoResearch workspace. Use when starting a study or when `ro doctor` reports problems.
argument-hint: "[nanoresearch-workspace-path]"
---

# research-init

## Purpose
Bring a freshly initialized study to a usable state: research question recorded, budget/profile
reviewed, integrations verified. Optionally link an existing NanoResearch workspace by explicit path.

## Required inputs
- A study created by `ro init <path>` (this skill is installed by it).
- From the researcher: the research question (text, motivation, scope, expected contribution).
- Optional: an explicit NanoResearch workspace path in `$ARGUMENTS`. Never search home directories
  or agent histories for workspaces.

## CLI operations
```bash
ro doctor                       # upstream pins, installed skill trees, state, budget, LaTeX
ro question add --text "..." --motivation "..." --scope "..." --contribution "..."
ro nanoresearch inspect <ws>    # compatibility report only; nothing imported
ro nanoresearch import <ws>     # preserves source copies, normalizes supported records
ro status
```
Budget or profile changes in `researchorchestra.yaml` require `ro decide budget --by <researcher>
--rationale "..."` (a researcher decision), otherwise `ro run` refuses to execute.

## Upstream workflow reference
- NanoResearch workspace conventions: `.researchorchestra/vendor/nanoresearch/reference/CLAUDE.md`
  (reference-only; do not adopt its `~/.nanoresearch` discovery or SLURM defaults).

## Expected artifacts
`research/questions/q-NNN.yaml`; for imports `.researchorchestra/imports/nanoresearch/...` plus
normalized hypotheses/definitions/attempts.

## Completion checks
`ro doctor` reports `ok: true` (warnings allowed); `ro status` shows the question.

## Recovery
If `ro doctor` reports a missing or drifted upstream install, run `ro upstream sync` in the
ResearchOrchestra installation and `ro integrations install --upgrade` here; an import that reports
an incompatible shape must be resolved by the researcher, never by guessing fields.
