# Architecture and ownership

## Two cooperating layers

| Layer | Owns | Never does |
| --- | --- | --- |
| **Deterministic Python (`ro`)** | study init and layout; schema validation; experiment execution records; state transitions; artifact hashes; evidence snapshots; numeric tables/figure data; PaperOrchestra input export; claim consistency checks; release conditions; audit reports | interpret literature, write code, analyse, write prose, judge semantic support; mark an agent stage complete without validating its outputs |
| **Host Claude Code session** | literature interpretation, hypotheses, code, scientific analysis, manuscript writing (via the pinned PaperOrchestra skills), review passes | edit state, edit evidence or exported inputs, launch experiments outside `ro run`, invent numbers |

A slash command or SKILL.md is an instruction for an agent, not an executable. No module passes a
`/project:*` command or skill name to a subprocess. Agent stages are **task packets**
(`.researchorchestra/tasks/<T-id>/{task.json,TASK.md}`). Each packet lists input artifacts with
hashes, the pinned upstream instructions to load (path, revision, hash), expected outputs,
constraints, completion checks and recovery steps. Preparing a packet sets the stage item to
`awaiting_agent`. `ro task complete` runs the generic checks and the kind-specific validator,
then records completion:

- required outputs exist;
- read-only inputs are unchanged;
- kind-specific checks pass, e.g. the claim registry validates, or every number in an analysis is
  a recorded snapshot value.

Scientific review stays a separate recorded judgment.

## Ownership of workspaces
- ResearchOrchestra owns `.researchorchestra/` (state, history, tasks, vendor copies, imports) and the
  canonical records in `research/`, `experiments/`, `results/`, `evidence/`, `reviews/`.
- PaperOrchestra owns each native workspace `manuscript/<ms-id>/workspace/` (its own layout from
  `io-contract.md`). ResearchOrchestra writes only `inputs/` (at export, before publication) and keeps
  its sidecar in `manuscript/<ms-id>/ro/`.
- NanoResearch owns its workspaces (passed by explicit path). Imports copy files byte-identically into
  `.researchorchestra/imports/nanoresearch/...`; the source workspace is never modified or relocated.
- Upstream checkouts live in `./upstream/` (or `RO_UPSTREAM_DIR`), pinned by
  `src/researchorchestra/resources/upstream.lock.json`, never edited. Studies get project-local copies.

## State store
One JSON document, `.researchorchestra/state.json`, holds stage items. Each item has:

- `status`: pending | awaiting_agent | running | completed | failed | blocked | stale;
- dependencies;
- input fingerprint parts and output hashes;
- the revisions used;
- separate `machine_validation` and `scientific_review` fields;
- the task id.

Updates are transactions under a POSIX `flock` project lock. The OS releases the lock if the
process dies, so there is no stale-lock cleanup. Each transaction appends its item-level diff to
`history.jsonl` (fsynced), then atomically replaces `state.json`. A journal entry newer than the
state marks an uncommitted transaction (`ro status` reports it). Long runs do not hold the project
lock: a per-run `flock` prevents duplicate execution of the same run, and the lock is only taken
to record start and finish.

Item ids: `run:<exp>/<cond>-s<seed>`, `snapshot:<ev>`, `manuscript:<ms>:{export,write,audit,release}`,
`gov:budget`, `gov:protocol:<exp>`, plus task stage items (`plan:<q>`, `implement:<exp>`,
`analyze:<ev>`, `review-...:<id>`, `nanoresearch:<stage>:...`).

## Execution
`ro run` executes argument vectors (never shell strings) with an explicit cwd, in a new process
group, with stdout/stderr captured to files and a configurable timeout. Escalation is SIGTERM, then
SIGKILL after a grace period; leftover descendants are cleaned up, and cancellations (Ctrl-C/SIGTERM)
are recorded. Before launch, a `running` attempt record is written, followed by the process
identity (PID, process start ticks, boot id, host). Reconciliation never trusts a bare PID.

Each attempt records:
- the exact argv;
- the resolved config;
- code revision: git commit and dirty flag, with a patch for a dirty tree, or a deterministic tar
  snapshot of `source_paths` when the study is not a git repo or is dirty;
- the source-manifest digest;
- allow-listed environment variables and package versions;
- device info;
- dataset identity (manifest digest and split-manifest hash, plus the declared hashing scope);
- output hashes;
- normalized metric records.

Success requires exit 0 **and** the output contract: every required metric present, finite and
on the declared split, plus every required file.

**Extension point:** `execution.cluster` in `researchorchestra.yaml` is reserved for a future SLURM
backend. Nothing is implemented, and V1 never inherits upstream SLURM defaults.

## Governance
The accepted budget and each experiment's protected protocol are stored as digests (`gov:*` items).
The protected protocol covers the protocol document, split policy, metric definitions and dataset
id; it is frozen on first execution. A change refuses execution until a researcher decision is
recorded (`ro decide budget|protocol`). A proposal never runs anything: acceptance only creates a
definition, and acceptances that change protocol, scope or budget require `--role researcher`.

## Extension points that exist because the design needs them
- `TaskValidator` registry (`researchorchestra.tasks.register_validator`) for new agent-stage kinds.
- Profiles (`resources/profiles/*.yaml`) copied into `profile_settings`.
- `execution.cluster` (reserved, not implemented).
- `manuscript.venue` (template + guidelines copied verbatim).

## Module map
`schemas/records.py` (contracts) · `config.py` · `state.py` · `project.py` · `envinfo.py` ·
`executor.py` · `runs.py` · `metrics.py` · `governance.py` · `evidence.py` · `adapters/paperorchestra.py`
· `adapters/nanoresearch.py` · `tasks.py` · `research_tasks.py` · `claims.py` · `review.py` ·
`status.py` · `scaffold.py` · `upstream.py` · `demo.py` · `cli.py`.
