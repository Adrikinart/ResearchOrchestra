# Resume, invalidation and corrections

## Resume (`ro resume`)
`ro resume` never re-executes completed runs. It performs five steps:

1. **Reconciles attempts left `running`.** The recorded process must match PID, start time (from
   `/proc/<pid>/stat`), boot id and host; a bare PID is never trusted.
   - Live → the run is reported as still running, and `ro run` will skip it (no duplicate).
   - Dead or reused PID → the attempt becomes `interrupted`, exit status unknown. Output files found
     at that point are hashed and preserved but not trusted.
2. **Adopts published-but-unrecorded artifacts.** A crash after the atomic rename of a snapshot or
   manuscript, but before the state update, is detected. The snapshot is re-verified against its
   `MANIFEST.json` before adoption. Unpublished `.staging-*` directories are removed.
3. **Raises lagging id counters** (experiments, questions, hypotheses, findings, proposals, decisions,
   tasks) to the highest record on disk, so that no new id can collide with an existing record. It
   never lowers a counter.
4. **Refreshes staleness** of snapshots and exports.
5. **Lists the next valid actions.**

`ro run <exp>` after an interruption executes only runs without a current valid attempt. A new
attempt after a failure or interruption carries `retry_of`. `max_attempts_per_run` limits retries
while the inputs are unchanged.

## What invalidates what
A run's fingerprint is the digest of:
- the execution-relevant definition fields (protocol ref, dataset spec, command, config path,
  metric specs, source paths, that condition);
- the protocol document hash;
- the base config hash;
- the dataset manifest hash (which embeds file and split-manifest hashes);
- the source digest of `source_paths`;
- the seed.

| Change | Effect |
| --- | --- |
| a condition's overrides, the base config, the command, metric specs | that experiment's affected runs → `stale` |
| `src/` (or the definition's `source_paths`) | runs of experiments using those paths → `stale` |
| split manifest or dataset files (re-registered) | runs of every experiment using that dataset → `stale` |
| protocol document / split policy / metric definitions / dataset id | `stale` **and** `ro run` refuses until `ro decide protocol <exp>` |
| budget in `researchorchestra.yaml` | `ro run` refuses until `ro decide budget` |
| PaperOrchestra revision installed in the study | manuscripts exported at the old revision fail release condition R12 |
| adding seeds or conditions | only the new runs are pending; existing runs stay valid |

Stale reasons name the changed inputs (`ro status`). A snapshot whose run fingerprints no longer
match is "not current" and becomes `stale` in state on `ro resume`; manuscripts that use it are
marked stale too. Unrelated experiments, snapshots and manuscripts are untouched (tested in
`tests/test_evidence_invalidation.py`).

## Corrections create versions
- Results are never edited. Fix code, config or data, then `ro run` (the old attempts stay), then
  `ro evidence freeze` → a **new** snapshot with `supersedes: <old>`.
- Old snapshots stay on disk, read-only and verifiable; `ro status` shows `superseded_by`.
- A new snapshot never alters historical manuscripts. `ro manuscript export --snapshot <new>` creates
  a new `ms-NNNN`. `ro status` shows which manuscript uses which snapshot and whether it is current
  for the active study.
- Excluding a bad run: `ro attempt exclude <exp> <attempt> --reason ... --by ...`. It disappears from
  summaries, stays in the run-accounting table and records, and a re-freeze produces a new snapshot.
- Repeating an import, freeze or export with unchanged content is idempotent (same id, nothing written).

## The active snapshot
Release condition R3 requires a manuscript's snapshot to be current **and** the active one.
- `ro evidence freeze` makes a new snapshot active. To freeze other experiments without moving it, use
  `ro evidence freeze <exp> --keep-active`. The output names any manuscript whose snapshot is no
  longer active, and `ro status` suggests `--keep-active` when a manuscript uses the active snapshot.
- `ro evidence activate <ev-id> --by ... --rationale ...` makes a verified, current snapshot active.
  Each change is recorded (state item `evidence:active_snapshot`, `history.jsonl`).

## Status of questions, hypotheses and findings
Statuses change only through `ro`, and every change is a labeled judgment with who, kind (human or
agent) and rationale. It is appended to the record's `status_history` and recorded in state, so the
earlier status stays visible.
- `ro review resolve F-001 ... --status addressed|declined|open` (or `--from-file` with a list of
  `{id, status, rationale}`). A batch is checked in full before anything is written.
- `ro question set-status q-001 --status answered|retired|open`
- `ro hypothesis set-status h-001 --status draft|active|retired`. A status never says that a
  hypothesis is supported; that is argued in the analysis.
- `ro status` counts each record type by status.
- `ro experiment set-status exp-001 --status retired|defined --by ... --kind ... --rationale ...`
  retires an experiment that no longer feeds any evidence: its runs and records stay, it cannot run, and it
  drops out of the next actions. An experiment in a current snapshot cannot be retired. Status is not part
  of any run fingerprint, so retiring never makes a snapshot stale.

## Proposals, stubs, links and decisions
- `ro proposal amend P-011 changes.yaml --by ... --kind human|agent --reason "..."` changes fields of an
  undecided proposal. Every amendment keeps the earlier values of the fields it changes (`amendments`). A
  decided proposal cannot be amended; write a new proposal.
- An accepted proposal without a `draft_definition` leaves a stub, `experiments/exp-NNN/PROPOSAL_ACCEPTED.yaml`.
  `ro status` lists every stub without a definition under "Next actions". `ro experiment add <file>` with
  `id: exp-NNN` fills it, and the definition's `origin` is set to that proposal and decision. A definition
  whose origin names another proposal is refused.
- `ro review link F-063 ... --manuscript ms-0002 [--snapshot ev-0009] --by ... --kind ... --rationale ...`
  sets what findings are about, when they were imported without `--manuscript`. Each change is kept in the
  finding's `link_history`. A batch is all or nothing.
- Re-entering a decision identical to the latest on the same subject (same outcome, decider, role,
  rationale, flags and accepted fingerprint) records nothing and names the existing record.
- `--recorded-by NAME [--recorded-by-kind agent|human]` on `ro proposal decide`, `ro decide budget` and
  `ro decide protocol` records who entered a decision when that is not the decider, for example an agent
  acting on the researcher's explicit instruction. `decided_by` stays the decider.

## Concurrency
All state and evidence mutations are serialized by the project lock. Parallel agent tasks write to
separate task output paths and return to the orchestrator; `ro task complete` validates each one.
