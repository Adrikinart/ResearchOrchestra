---
name: research-analyze
description: Interpret a frozen ResearchOrchestra evidence snapshot — compare conditions, discuss uncertainty, units of analysis and limitations — writing a labeled interpretation whose numbers are all recorded snapshot values. Use after `ro evidence freeze`.
argument-hint: "<snapshot-id>"
---

# research-analyze

## Purpose
Scientific analysis of recorded results without creating new numbers.

## Required inputs
`evidence/<snapshot-id>/` (tables with `.cells.json` maps, `LIMITATIONS.md`, records).

## CLI operations
```bash
ro evidence verify <snapshot-id>
ro task prepare analyze <snapshot-id>
# write research/analysis/<snapshot-id>/analysis.md
ro task complete <T-id>       # rejects any non-trivial number that is not a recorded cell value
ro evidence review <snapshot-id> --verdict accepted|accepted_with_caveats|rejected \
   --reviewer "<researcher>" --kind human --rationale "..."   # the researcher's judgment
ro question set-status q-001 --status answered|retired|open --by "<researcher>" --kind human --rationale "..."
ro hypothesis set-status h-001 --status retired|active|draft --by "<researcher>" --kind human --rationale "..."
```

## Upstream workflow reference
NanoResearch analysis (`.researchorchestra/vendor/nanoresearch/reference/.claude/commands/analysis.md`):
comparison matrix, ablation deltas, key findings, limitations. Adapted: results come only from the
snapshot; derived quantities (deltas, ratios) are described qualitatively unless added as recorded
metrics in a new experiment version.

## Expected artifacts
`research/analysis/<snapshot-id>/analysis.md` with sections Measurements (pointers to cells),
Interpretation (labeled), Exploratory observations (labeled), Limitations, Proposed next experiments.

## Completion checks
`ro task complete` passes (numeric traceability). Scientific review is a separate recorded judgment.

## Recovery
An analysis edited after its task completed is listed by `ro status`. Run `ro task complete <T-id>` again
to re-check its numbers; earlier checks stay in the task record.
If the analysis needs a number the snapshot lacks, write a proposal (`/research-review`), not the number.
Answering a question or retiring a hypothesis is the researcher's judgment: prepare the `set-status` command
with its rationale; a hypothesis status never says "supported" (support is argued in the analysis).
