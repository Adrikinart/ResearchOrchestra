---
name: research-review
description: Run a methodology or manuscript review pass for a ResearchOrchestra study, import findings as labeled judgments, record claim-level semantic reviews, and convert findings into typed experiment proposals that never launch training until accepted. Use after analysis or writing.
argument-hint: "<ev-id|ms-id>"
---

# research-review

## Purpose
Criticism → typed findings → proposals → recorded decisions.

## Required inputs
A snapshot (`ev-NNNN`) or manuscript (`ms-NNNN`) id; the reviewer role file
(`.claude/agents/methodology-reviewer.md` or `manuscript-reviewer.md`).

## CLI operations
```bash
ro task prepare review-methodology <ev-id>     # or review-manuscript <ms-id>
# write reviews/incoming/<kind>-<id>.yaml: findings: [{severity, category, text, rationale, affected_claims}]
ro task complete <T-id>
ro review import reviews/incoming/<file>.yaml --pass "methodology review pass 1" --reviewer "<name>" --kind agent
ro claims review <ms-id> C001 --verdict supported --reviewer "<name>" --kind human --rationale "..."
ro proposal create <proposal.yaml>    # motivating_findings, hypothesis, comparison, datasets_splits,
                                      # metrics, estimated_resources {low/estimate/high}, expected_artifacts
ro proposal decide P-001 --accept --by "<researcher>" --role researcher --rationale "..."
ro proposal amend P-001 changes.yaml --by "<name>" --kind agent --reason "..."   # undecided only; history kept
ro review link F-001 F-002 --manuscript ms-0001 --by "<name>" --kind agent --rationale "..."
# an agent entering a researcher's explicit decision adds: --recorded-by "<agent>" --recorded-by-kind agent
ro review resolve F-001 F-002 --status addressed|declined|open --by "<name>" --kind agent|human --rationale "..."
ro review resolve --from-file reviews/incoming/resolutions.yaml --by "<name>" --kind agent   # [{id, status, rationale}]
```

## Upstream workflow reference
PaperOrchestra content-refinement reviewer rubric (`.claude/skills/content-refinement-agent/references/`)
for manuscript critique; NanoResearch review command (reference-only) for multi-perspective review.

## Expected artifacts
`reviews/findings/F-*.yaml`, `reviews/proposals/P-*.yaml`, `reviews/decisions/D-*.yaml`.

## Completion checks
Findings validate; each proposal cites findings; acceptance creates `experiments/exp-NNN/definition.yaml`
(not executed). A proposal changing protected protocol, scope or budget needs `--role researcher`.

## Recovery
Record disagreements between passes with `disagrees_with` instead of overwriting earlier findings.
A resolution is a labeled judgment, appended to the finding's `status_history`: an agent may mark a finding
addressed only with a rationale that points to the change (file, commit or record); the researcher can
reopen it (`--status open`).
A separate review pass is not guaranteed independent reasoning; say so in the pass name or rationale.
