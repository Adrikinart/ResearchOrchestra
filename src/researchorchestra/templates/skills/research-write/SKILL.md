---
name: research-write
description: Execute the prepared PaperOrchestra writing handoff for an exported ResearchOrchestra manuscript — load the pinned paper-orchestra skill, draft in the manuscript workspace, register claims with evidence cells, compile, and validate completion. Use when a paperorchestra.write task is awaiting_agent.
argument-hint: "<ms-id>"
---

# research-write

## Purpose
Run the pinned PaperOrchestra pipeline inside the exported workspace without touching evidence.

## Required inputs
The task packet `.researchorchestra/tasks/<T-id>/TASK.md` for `manuscript:<ms-id>:write`
(`ro task list --status awaiting_agent`), the workspace `manuscript/<ms-id>/workspace/`, and
`manuscript/<ms-id>/ro/{cell_map.json,result_macros.tex}`.

## CLI operations
```bash
ro task show <T-id>
# follow .claude/skills/paper-orchestra/SKILL.md (pinned) with workspace/ = manuscript/<ms-id>/workspace
# write manuscript/<ms-id>/ro/claims.yaml and annotate claim lines with `% ro-claim: C###`
ro task complete <T-id>
ro audit claims <ms-id>
ro audit release <ms-id>     # lists failing release conditions; never forced
```

## Upstream workflow reference
`.claude/skills/paper-orchestra/SKILL.md` and its sub-skills (pinned project-local copies; resolve
`skills/...` against `.claude/`). Skip its scaffold step (inputs exist and passed validation) and never
run `agent-research-aggregator`. Use the PaperOrchestra writing roles (outline, plotting, literature
review, section writing, content refinement); do not create a second writing pipeline.

## Expected artifacts
`outline.json`, `figures/`, `refs.bib`, `citation_pool.json`, `drafts/paper.tex`, `refinement/`,
`final/paper.tex`, `final/paper.pdf` (if LaTeX is available), `ro/claims.yaml`.

## Completion checks
`ro task complete` passes (inputs unchanged, outputs present, claims registered, headline claim
flagged). `ro audit claims` shows no `unsupported` headline claim.

## Recovery
If a number is needed that the log lacks, stop and record it in the claims file as needing evidence
— never write it. If LaTeX is unavailable, deliver `final/paper.tex` and state the exact blocker.
