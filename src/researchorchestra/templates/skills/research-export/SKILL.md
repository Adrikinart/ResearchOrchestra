---
name: research-export
description: Freeze validated ResearchOrchestra results into an immutable evidence snapshot and export it as a PaperOrchestra workspace (idea.md, experimental_log.md, template.tex, conference_guidelines.md, figures) validated by the pinned upstream scripts, with a provenance sidecar. Use before any manuscript writing.
argument-hint: "<exp-id ...> | --snapshot <ev-id>"
---

# research-export

## Purpose
Create the single authoritative evidence handoff for writing.

## Required inputs
Experiments whose runs are all `done` (or explicitly excluded with reasons); research question and
hypothesis records; optional `research/method.md`; optional venue in `researchorchestra.yaml`
(`manuscript.venue`: name, template, guidelines, `files:` for the kit's style files, which export copies
into `inputs/venue/`; `ro doctor` warns while any of them is missing, and export stops).

## CLI operations
```bash
ro validate <exp-id>                     # artifact validation (hashes, metrics, relationships)
ro evidence freeze <exp-id> [--limitation "..."]      # idempotent for identical content
ro evidence freeze <exp-id> --keep-active  # freeze without moving the active snapshot (R3: a manuscript is
                                           # released only from the active snapshot)
ro evidence activate <ev-id> --by "<researcher>" --rationale "..."   # choose the active snapshot (recorded)
ro evidence verify <ev-id>
ro manuscript export --snapshot <ev-id>  # runs upstream init_workspace/validate_inputs/density/
                                         # log_provenance + strict log checks; publishes atomically
ro manuscript status <ms-id>
```

## Upstream workflow reference
PaperOrchestra input contract: `.claude/skills/paper-orchestra/references/io-contract.md` (pinned).
The export runs `init_workspace.py` into an empty staging directory, writes the inputs, runs
`validate_inputs.py` (exit 0 required), `check_idea_density.py`, `validate_consistency.py` (warn),
claim-evidence-audit `log_provenance.py --strict` against the snapshot, and ResearchOrchestra's
exact-heading / no-URL / no-citation / no-"Table N" checks.

## Expected artifacts
`evidence/<ev-id>/` (read-only) and `manuscript/<ms-id>/{workspace,ro}/`, plus a prepared writing
task (`awaiting_agent`).

## Completion checks
Export exit code 0 and `ro manuscript status` shows `export: completed`. A repeated export of
identical content returns the existing manuscript id and overwrites nothing.

## Recovery
Validation failure publishes nothing: fix the source records (never the generated inputs), re-freeze
if results changed, re-export. Corrections create new snapshot/manuscript versions linked by
`supersedes`; old versions stay inspectable.
