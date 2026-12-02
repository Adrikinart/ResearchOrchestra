# From evidence to manuscript

```
runs (attempts + MetricRecords)
  └─ ro validate / ro evidence freeze <exp...>      artifact validation, then an immutable snapshot ev-NNNN
       └─ ro evidence review ev-NNNN ...            researcher's scientific judgment (separate label)
       └─ ro manuscript export --snapshot ev-NNNN   new PaperOrchestra workspace ms-NNNN + sidecar + writing task
            └─ Claude: pinned paper-orchestra skill  drafts, figures, refs, refinement, final/paper.tex
            └─ ro task complete T-NNNN              outputs present, inputs/snapshot unchanged, claims registry valid
            └─ ro audit claims ms-NNNN              per-claim outcomes + manuscript checks + upstream raw reports
            └─ ro claims review ms-NNNN C001 ...    semantic judgment (reviewer + rationale)
            └─ ro audit release ms-NNNN             independent release conditions
```

## The export
1. Verify the snapshot hashes. Record whether it is current (it may be stale or superseded; a
   historical export is allowed, and the status shows it).
2. Create an empty staging directory and run the pinned `init_workspace.py --out <staging>/workspace`.
3. Write `idea.md`, `experimental_log.md`, `template.tex`, `conference_guidelines.md`, and
   `inputs/figures/*.png` from the snapshot.
4. Run the gates: `validate_inputs.py` (exit 0 required), `check_idea_density.py` (exit 0 required),
   `validate_consistency.py` (warn), `log_provenance.py --root <snapshot> --strict` (exit 0 required)
   and `metric_sanity.py` (warn). Then run ResearchOrchestra's strict checks:
   - exact numbered headings, in order;
   - no URLs, citation commands, "et al." or e-mails;
   - no numbered "Table N" / "Figure N" references;
   - every numeric table row in section 2 is covered by the cell map;
   - all idea headings present.
5. Write the sidecar `ro/` and publish `manuscript/.staging-ms-NNNN` → `manuscript/ms-NNNN` by atomic
   rename. Any failure publishes nothing. An identical export returns the existing id and overwrites
   nothing; existing manuscripts are never force-overlaid.
6. Prepare the writing task packet (`awaiting_agent`).

## Sidecar (`manuscript/<ms>/ro/`)
| File | Content |
| --- | --- |
| `export_manifest.json` | snapshot id and digest, PaperOrchestra commit, input file hashes, export digest, sources of each input, profile |
| `cell_map.json` | one entry per exported numeric table cell: log line, column header, display string, raw value, units, split, aggregation, n, record id + JSON pointer, snapshot CSV hash, original raw artifacts (results path, sha256, JSON pointer) |
| `observation_map.json` | each section-3 statement → cells/records it was generated from |
| `result_macros.tex` | `\newcommand` per cell (display value), optional for writers |
| `validation_report.json` | raw stdout/stderr/exit codes of every upstream validator, plus strict-check results |
| `claims.yaml` | claim registry written during writing |
| `audits/<time>/` | `audit.json` and raw outputs of upstream heuristic checks |

## Claim checks (`ro audit claims`)
Per claim:
- **source existence**: evidence cells/records resolve in the manuscript's snapshot; references to
  another snapshot are reported as a mismatch;
- **numeric agreement**: numbers on the `% ro-claim:` source line(s) match a value referenced by one
  of the claims annotated on that line, at the display precision (`\ro...` macros expand first; small
  integers ≤ 10 are ignored as counts). Recorded descriptive parameters (numbers in condition labels,
  config values/overrides, seeds, split sizes, n, interval level, resample counts) are classified as
  parameters, not results. A result number that coincides exactly with a parameter would therefore not
  be flagged; this is a documented limitation;
- **bibliographic identity**: the key is in `refs.bib` *and* its `citation_pool.json` entry has
  `verified_via` in `release.verified_citation_sources` (default `semantic_scholar`, the value in the
  upstream io-contract); present but unverified → `cannot_verify`; absent → `unsupported`;
- **semantic support**: only a recorded judgment.

Outcomes: `consistent`, `unsupported`, `needs_review`, `cannot_verify`, with reasons.

Manuscript-level checks:
- exported inputs unchanged;
- snapshot hashes;
- snapshot current and active;
- PaperOrchestra revision unchanged since export;
- required experiments present;
- abstract numbers all registered as claims;
- every number in a `tabular` matches a recorded cell.

Upstream checks are run and their raw output kept: `claim_evidence_gate.py`,
`numeric_consistency.py`, `anti_leakage_check.py`, `redaction_scan.py`, `extract_claims.py`,
`log_provenance.py --strict`, `metric_sanity.py`. They are labeled heuristics, not proof.

## Release conditions (`ro audit release`)
Each is reported separately; `release_ready` requires every enforced condition. The configuration
lives under `release:` in `researchorchestra.yaml`.

| Id | Condition |
| --- | --- |
| R1 | snapshot artifacts verify |
| R2 | snapshot has an accepted scientific review (`require_snapshot_scientific_review`) |
| R3 | manuscript uses the current, active snapshot (`allow_noncurrent_snapshot`) |
| R4 | exported inputs unchanged |
| R5 | writing task completed and machine-validated |
| R6 | ≥ 1 headline claim registered |
| R7 | **every** headline claim deterministically consistent — no averaging across claims |
| R8 | every headline claim has a `supported` semantic review with reviewer and rationale (by a human if `require_human_semantic_review`) |
| R9 | no claim unsupported (`block_on_any_unsupported_claim`) |
| R10 | required experiments present (`required_experiments`) |
| R11 | abstract numbers registered, table values match evidence |
| R12 | PaperOrchestra revision unchanged since export |
| R13 | claim registry present and valid |

`release_ready` means these configured conditions hold. It is not a statement about scientific
validity or publication readiness.
