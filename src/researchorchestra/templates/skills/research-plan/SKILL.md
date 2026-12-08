---
name: research-plan
description: Turn a recorded research question into hypotheses, a versioned protocol document and an executable ExperimentDefinition (baseline vs variant or ablation, split policy, metrics, seeds, resource limits) for a ResearchOrchestra study. Use for planning or re-planning experiments.
argument-hint: "<question-id>"
---

# research-plan

## Purpose
Produce an explicit, budget-compliant experiment plan before any code runs.

## Required inputs
- A question id (`$ARGUMENTS`, e.g. `q-001`) from `research/questions/`.
- `.researchorchestra/reference/scientific-policy.md` and `data-contracts.md`.
- Literature notes in `research/literature/` (literature claims stay labeled as literature).

## CLI operations
```bash
ro task prepare plan q-001                       # packet: .researchorchestra/tasks/T-*/TASK.md
ro task prepare plan q-002 --experiment exp-009 # one packet per accepted stub when a question has several
ro hypothesis add --question q-001 --statement "..." --rationale "..." --prediction "..." [--exploratory]
# write research/protocols/<protocol-id>-v1.md and experiments/_drafts/q-001-definition.yaml
ro experiment add experiments/_drafts/q-001-definition.yaml   # validates, assigns exp id
# an accepted proposal's stub (experiments/exp-NNN/PROPOSAL_ACCEPTED.yaml): set `id: exp-NNN` in the draft;
# ro links the definition to that proposal and decision (origin), and `ro status` lists stubs still to fill
ro data register <dataset-id> --file ... --split-manifest ... --nature synthetic|real_world --description "..."
ro task complete <T-id>
```

## Upstream workflow reference
NanoResearch planning (`.researchorchestra/vendor/nanoresearch/reference/.claude/commands/planning.md`)
for how to choose datasets, baselines, metrics and ablations. Adapted: its JSON blueprint is replaced
by the ExperimentDefinition; dataset downloads and GPU estimates need explicit budget approval.

## Expected artifacts
Hypothesis records, a protocol document, a validated definition (`experiments/exp-NNN/definition.yaml`),
a registered dataset manifest with split manifest.

## Completion checks
`ro experiment validate <exp>` passes; `ro task complete` passes; budget problems listed by the CLI
are resolved or escalated as a researcher decision.

## Recovery
Validation errors name the field; fix the draft, re-add. Never weaken a protected split or metric
definition to make results look better; that requires `ro decide protocol` with a rationale.
