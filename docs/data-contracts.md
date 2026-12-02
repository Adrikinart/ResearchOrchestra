# Data contracts (schema version 1.0)

All records are Pydantic models in `src/researchorchestra/schemas/records.py` and carry a
`schema_version`. ResearchOrchestra-owned records reject unknown fields. Upstream metadata that
ResearchOrchestra does not understand is preserved verbatim in `upstream_metadata`, with no meaning
assigned to it. JSON Schemas: `docs/schemas/*.schema.json` (regenerate with
`ro schemas export docs/schemas`). Human-readable examples from the CPU demo are in `docs/examples/`,
with machine paths replaced by placeholders.

| Record | Location in a study | Example |
| --- | --- | --- |
| Project | `.researchorchestra/project.json` | — |
| ResearchQuestion | `research/questions/q-NNN.yaml` | `examples/research_question.yaml` |
| Hypothesis (always labeled `hypothesis`) | `research/hypotheses/h-NNN.yaml` | `examples/hypothesis.yaml` |
| ExperimentDefinition | `experiments/exp-NNN/definition.yaml` | `examples/experiment_definition.yaml` |
| DatasetManifest | `data/manifests/<id>.json` | `examples/dataset_manifest.json` |
| RunAttempt | `experiments/exp-NNN/attempts/<attempt-id>.json` | `examples/run_attempt.json` |
| MetricRecord (per run / aggregate) | `results/<exp>/<run-key>/<attempt>/metric_records.json`; `evidence/<ev>/records/aggregates.json` | `examples/metric_record*.json` |
| ArtifactReference | embedded (`path`, `sha256`, `bytes`, `role`, `storage`, `hash_scope`) | — |
| EvidenceSnapshot | `evidence/<ev>/snapshot.json` | `examples/evidence_snapshot.json` |
| ManuscriptClaim / ClaimRegistry | `manuscript/<ms>/ro/claims.yaml` | `.researchorchestra/reference/handoff-protocol.md` |
| ReviewFinding (labeled `judgment`) | `reviews/findings/F-NNN.yaml` | `examples/review_finding.yaml` |
| ExperimentProposal | `reviews/proposals/P-NNN.yaml` | `examples/experiment_proposal.yaml` |
| Decision | `reviews/decisions/D-NNN.yaml` | — |
| AgentTask | `.researchorchestra/tasks/T-NNNN/task.json` (+ `TASK.md`) | `examples/agent_task.json` |

## Key semantics

**ExperimentDefinition** names:
- its hypothesis and protocol (id, version, document);
- the comparison: kind, baseline, treatments;
- conditions with `config_overrides`;
- the dataset with its split policy: method, seed, protected splits, a selection split that must
  not be protected, grouping keys, frozen flag;
- the command argv with placeholders, plus an output contract;
- a base config, metrics, seeds and resource limits;
- `analysis_kind`: confirmatory or exploratory;
- `source_paths`.

`seeds: [null]` is allowed only for imported historical runs whose seed was not recorded.

**MetricSpec / MetricRecord** keep the metric name and version, definition, units, direction
(`minimize | maximize | none | unknown`), evaluation split, per-run aggregation, number and kind of
independent units, raw value, and exact source (path, sha256, JSON pointer). Uncertainty is
recorded only when actually computed, with its method (e.g. a percentile bootstrap over test
examples). Missing values are `null` with a `missing_reason`; the model rejects a null value
without a reason, so missing never becomes zero. Display rounding is never stored in records: each
metric declares `display_decimals`, and rendered views use round-half-up on the shortest decimal
representation (`ROUNDING_POLICY`).

**RunAttempt** has a stable experiment id plus a distinct attempt id
(`exp-001.ridge.s0.a2`), `attempt_number`, and `retry_of` for retries after failure/interruption.

Status values:
- `succeeded` (exit 0 and output contract met);
- `failed` (with a `failure.kind`: nonzero_exit, output_contract or launch_error);
- `timed_out`, `cancelled`, `interrupted` (reconciled);
- `running`;
- `unknown` (imported, not established).

`provenance.category` is `fresh_execution`, `imported_historical` or `test_fixture`.
`provenance.data_nature` is `synthetic`, `real_world` or `unknown`. `provenance.gaps` lists what
could not be established. Exclusions keep the attempt, adding `exclusion {reason, by, at}`.
Excluded and failed attempts are never summarized and never erased.

**Dataset identity** is the SHA-256 over the full bytes of every listed file and of the split
manifest (`hashing_scope`). A filename is never a fingerprint. Large or external files are
referenced by path plus hash (`storage: external`).

**EvidenceSnapshot** lists:
- the experiments, with definition digests and per-run fingerprints;
- included, excluded (with reasons) and unsuccessful attempts;
- records, tables (CSV raw / MD / TeX display / `.cells.json` provenance) and figures (data CSV,
  script, PNG);
- limitations and external artifacts;
- the policy (imported-run handling, rounding, aggregation);
- `content_digest`, used for idempotency, and `supersedes`.

The snapshot directory is published by atomic rename and made read-only. `MANIFEST.json` hashes
every file. Two labels stay separate: artifact validation is machine-checked; scientific review is
recorded in `evidence/reviews/<ev>-R<n>.yaml` as a judgment with reviewer and rationale.

**Run metrics file** (what study code writes): see `.researchorchestra/reference/data-contracts.md`
in any study. A metrics file existing is never taken as success.
