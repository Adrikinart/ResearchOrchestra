# BUILD_STATUS

Last updated: 2026-12-07 (study-feedback round from the Attention3DGS study; V1 completed 2026-12-02). Kept accurate enough to resume after context loss.

## Pinned upstream revisions
| Upstream | Commit | Checkout (gitignored) | Verified |
| --- | --- | --- | --- |
| NanoResearch (OpenRaiser), MIT | `584fd06f295bda51712311794e63ee7b7a68f930` | `upstream/NanoResearch` | 21/21 compatibility checks |
| PaperOrchestra (Ar9av), MIT | `bd37acd31b96be75df0ac93f97070aa80c354c2c` | `upstream/PaperOrchestra` | 24/24 compatibility checks; `ro upstream update` dry run against the pin: 24/24, lock and checkout unchanged |

- Lock: `src/researchorchestra/resources/upstream.lock.json`. Report: `docs/upstream-compatibility.md`.
- The personal `~/paper-orchestra` checkout, which the `~/.claude/skills` symlinks point to, was fast-forwarded
  to the pinned `bd37acd` on 2026-12-07. `ro doctor` still warns about any personal skill with a PaperOrchestra
  name, by design.

## Environment
- uv 0.13.12 was installed to `~/.local/bin` for this build. Python 3.12.16 is uv-managed. `uv.lock`
  is committed to the working tree (no git commit has been made yet).
- Runtime dependencies: typer, pydantic 2, PyYAML, Jinja2.
- Extras: `demo` (numpy, matplotlib) and `paperorchestra` (jsonschema, python-Levenshtein).
  The dev group adds pytest and ruff.
- LaTeX: `latexmk`/`pdflatex` in `~/.local/bin`.

## Completed (implemented and tested)
- **CLI** `ro` / `researchorchestra`:
  - `init`, `doctor`, `status`, `resume`, `run`, `validate`;
  - `upstream {status,sync,update}`, `integrations install`;
  - `question|hypothesis add`, `experiment {add,validate,list}`, `data register`,
    `attempt {exclude,list}`;
  - `evidence {freeze,verify,list,review}`, `manuscript {export,handoff,list,status}`;
  - `task {prepare,list,show,complete,cancel}`, `nanoresearch {inspect,import,prepare}`;
  - `audit {claims,release}`, `claims review`, `review {import,list}`,
    `proposal {create,list,decide}`, `decide {budget,protocol}`;
  - `schemas export`, `demo {run,check}`.
- **Contracts.** Versioned records (`schemas/records.py`), JSON Schemas (`docs/schemas/`),
  sanitized examples (`docs/examples/`).
- **State and execution.**
  - State store: atomic JSON, flock lock, diff journal, detection of uncommitted transactions.
  - Bounded executor: argv only, explicit cwd, process group, timeout TERM→KILL, cancellation,
    descendant cleanup, env allow-list, refusal of argv that looks like a secret.
  - Run records: code revision (git commit and patch, or deterministic source tar), resolved config,
    dataset identity, outputs, provenance, retry links.
  - Metric normalization takes the definition as authority. Missing values stay explicit and
    "metrics.json exists" is never treated as success.
- **Staleness and governance.**
  - Fingerprints cover definition, protocol, config, dataset/split, source and seed. Staleness has
    reasons and is scoped to dependent work only. Reconciliation uses PID + start ticks + boot id.
  - Budget and protected-protocol changes require recorded decisions. Grouping-constraint violations
    are detected when the split manifest lists group ids.
- **Evidence.** Snapshots with tables (raw CSV, MD/TeX display, per-cell provenance), figure data +
  script + PNG, base config copy, limitations, manifest. Atomic publish, read-only, idempotent,
  supersession links, verify/freshness, and scientific review kept separate.
- **PaperOrchestra export.**
  - Workspace created by the real `init_workspace.py`. Gates: upstream `validate_inputs`,
    `check_idea_density`, `log_provenance --strict`; `validate_consistency` and `metric_sanity`
    recorded as warnings; plus strict local log checks.
  - Sidecar: cell map down to the original raw artifacts, observation map, macros, validation report.
  - Atomic publish, idempotent, manuscript supersession, writing task packet with a completion
    validator.
- **Claims and release.**
  - Registry with `% ro-claim:` annotations and per-claim outcomes. Source existence, numeric
    agreement (union across claims on a line, recorded parameters recognized), bibliographic
    identity (`verified_via` in the configured sources) and semantic review are separate checks.
  - Manuscript-level checks. Upstream raw reports, including `metric_sanity`, are retained.
    Release conditions R1–R13 are evaluated independently.
- **NanoResearch adapter.** Two manifest dialects and two blueprint shapes. Byte-identical
  preservation; idempotent import; actionable `IncompatibleUpstreamError`; imported runs carry
  explicit gaps, never re-execute, and failed runs block freezing until a researcher excludes them;
  packets for ideation/planning/coding/analysis; execution refused.
- **Reviews.** Idempotent findings import, typed proposals, decisions. Acceptance creates a
  definition only, and protected changes need `--role researcher`.
- **Study scaffold.** Concise CLAUDE.md (an existing one is preserved via a marked @import plus a
  backup), 10 `research-*` skills (incl. generic `/research-task`), 4 roles, reference docs, pinned PaperOrchestra skill trees with
  LICENSE/VENDOR.json, and NanoResearch reference files (not invocable).
- **Demo, docs, CI.**
  - CPU demo (`ro demo run`: 9 steps + 14 artifact checks = 23/23). Durable demo study in
    `demo-study/` (gitignored).
  - Docs: README, architecture, walkthrough (every command executed in a scratch study), import,
    compatibility, data contracts, evidence→manuscript, resume/corrections, PyTorch integration,
    limitations, troubleshooting, vision profile example.
  - CI: `scripts/ci.sh` and `.github/workflows/ci.yml` (the GitHub workflow has not been run on
    GitHub).

## Presentation & tutorial round (2026-12-02)
- README redesigned after the NanoResearch README style: logo, badges, table of contents, research-loop
  diagram, CLI screenshots, paper preview, traceability diagram, feature tables, architecture diagram,
  quick start, tutorial overview, command map, explicit anchors and back-to-top links.
- Illustrations in `docs/assets/`:
  - `logo.svg`, `research-loop.svg`, `architecture.svg`, `evidence-trace.svg`: generated by
    `scripts/make_diagrams.py`;
  - `term-demo.svg`, `term-status.svg`: rendered from real captured CLI output by
    `scripts/make_terminal_shots.py`;
  - `paper-preview.png`: pages 1–4 of the live-written draft.

  Every image was rendered to PNG and inspected (cairosvg in a scratch venv).
- `docs/tutorial.md`: an idea → paper walkthrough. Each step is labelled Terminal / Claude Code
  session (new vs same) / your decision. It covers setting up the Semantic Scholar key, the
  Crossref/OpenAlex mailto, PaperBanana and the paid search backends (variable names verified in
  the pinned PaperOrchestra source). Its non-Claude steps were replayed in a scratch study; the
  Claude outputs were simulated with constructed fixtures.
- Code changes made for the tutorial:
  - `manuscript.figure_backend` / `paperbanana_python`;
  - the writing packet states the allowed external services (paid ones only if in
    `budget.paid_services`; PaperBanana for diagrams only);
  - `ro doctor` reports service variable names (never values) and runs PaperBanana's
    `--check-backend`;
  - `ro nanoresearch prepare ideation` carries the topic (default: the latest question) and creates
    the workspace;
  - a new `/research-task <id>` skill;
  - fixed `ro --version`;
  - `ro status` no longer suggests `ro run` for imported NanoResearch plans.

## PaperBanana test round (2026-12-02) — NO diagram generated (free-tier key has no image quota)
- Installed PaperBanana `9ceea039be86dd40294361856a4b7bf097d9e2b7` (Apache-2.0) at `~/tools/PaperBanana`
  (`/opt` is not writable here) with a Python 3.12 venv and `requirements.txt`. PaperBananaBench diagram
  set downloaded (298 references, 237 MB). Its `configs/model_config.yaml` is the template, with keys empty and gitignored.
- Test study: `ro demo run <scratchpad>/pbtest`, then `figure_backend: paperbanana`,
  `paid_services: [paperbanana]`, `paperbanana_python`, `ro decide budget` (D-002) and `ro manuscript handoff`.
- Verified without a key: wrapper → PaperBanana import → retriever loads the references → first model
  call fails cleanly (`No API client available`, exit 1, no image written).
- Findings and fixes:
  - `ro doctor` passed PaperBanana with no key (`--check-backend` only checks the path). It now also
    checks module import, a provider key per model (names only) and the presence of the references
    (`adapters/paperorchestra.py: paperbanana_checks`).
  - `ro manuscript handoff` reused an open packet even after the budget changed, so the packet still
    said PaperBanana was not approved. Packets are now reused only when their content digest matches.
    Otherwise the old one is marked `superseded` (with a banner in TASK.md) and a new one is created.
  - `~` in `execution.python` / `manuscript.paperbanana_python` is now expanded.
  - Cost: the wrapper hardcodes "auto" retrieval, which sends caption + method text of 200 references
    (≈3 M characters, roughly 0.7 M tokens) to the main model per diagram. Documented in the tutorial.
- Live attempts with the user's Google AI Studio key (loaded from `secrets.env`; logs checked for the key):
  1. PaperBanana defaults → `404 NOT_FOUND` (`gemini-3.1-pro-preview` is not offered to this key).
     The key's model list (names only) was read. Stopped.
  2. `PAPERBANANA_MAIN_MODEL=gemini-3.8-flash`, `PAPERBANANA_IMAGE_MODEL=gemini-3.1-flash-image` →
     retrieval `429` (free-tier limit 250 000 input tokens/min/model, request ≈0.7 M), planner `503` (high
     demand), image model `429` (free-tier quota 0). Stopped; no image was written.
  3. One-request probe of all 5 image models on the key: every one has a free-tier quota of 0.
  - Upstream behaviour observed: PaperBanana continues after a failed stage (retrieval → 0 refs, planner
    output = error placeholder) and still calls the image model, so a paid key could return exit 0 with a
    meaningless figure. The writing packet now tells the agent to discard the image if the log contains
    `All 5 attempts failed`.
  - Documented in the tutorial (paid tier needed, model overrides) and troubleshooting (404, 429 free tier,
    `KEY= value` leak).
  - Secrets-file pitfall found and documented: with `KEY= value`, `source` runs the value as a command and
    prints it. Editors may also reset the file mode from 600.
- Pending: a paid-tier key (billing enabled on the Google Cloud project, or OpenRouter), then rerun the
  diagram test (command in the 2026-12-02 transcript; output → `manuscript/ms-0001/workspace/figures/`).

## Simple live pipeline study (2026-12-02) — COMPLETED: ms-0001 release_ready
- Study `~/studies/tempscale-digits` (outside this repo; local git). Question q-001: does temperature
  scaling reduce the ECE of multinomial logistic regression on scikit-learn digits without changing
  accuracy? Environment `~/studies/.envs/tempscale` (Python 3.12, numpy, scikit-learn 1.9.1, jsonschema,
  python-Levenshtein). Budget D-002: CPU, ≤5 seeds, ≤120 s/run, no paid services; 4-page internal draft.
- `ro` installed as an editable uv tool (`uv tool install -e '.[demo,paperorchestra]'`).
- **Verified:** a fresh headless Claude Code session started in the study (`claude -p`, no tools)
  lists all 10 `research-*` skills and `paper-orchestra`.
- **T-0001 NanoResearch ideation — EXECUTED LIVE** by the researcher's Claude Code session
  (`/research-task T-0001`, lean prompt). `ro task complete` passed (shape `ideation:claude_command`).
  Output: 5 queries, 16 papers, 3 hypotheses; H1, which tests q-001 directly, was selected. All 16 arXiv ids were checked
  against the arXiv API: titles match exactly (one recorded year is the journal year).
- Fixed from this step: `ro status` printed a placeholder `'none'` experiment; it now suggests the next
  NanoResearch step per workspace (ideation → prepare planning → import).
- **T-0002 NanoResearch planning — EXECUTED LIVE** (lean prompt). Validation passed (shape
  `blueprint:claude_command`): digits only, uncalibrated LR vs validation-fitted temperature scaling,
  ECE-15/accuracy/NLL, 5 seeds, 1 exploratory ablation; scope decisions recorded in the blueprint.
- **`ro nanoresearch import` on the live workspace:** 3 source files preserved byte-identically; h-001..h-003;
  exp-001 `needs_definition` (never executed).
- Fixed from this step:
  - Unselected candidate hypotheses were imported as confirmatory/active. Now only the selected or
    planned one is confirmatory; the others become exploratory/draft. Re-import relabels older
    imports and records the correction in the import manifest (applied to h-002/h-003 here).
  - The plan packet ignored an imported NanoResearch plan (it said to add hypotheses and to redo
    NanoResearch planning). It now takes the imported definition, protocol and blueprint as inputs,
    requires the same hypothesis and `origin.derived_from`, and `ro status` stops asking about the
    imported plan once a derived definition exists. T-0003 superseded by T-0004.
- **T-0004 plan — EXECUTED LIVE.** exp-002 (derived_from exp-001, hypothesis h-001): 2 conditions × 3 seeds
  (the researcher's own choice), frozen per-seed split manifest (1077/360/360), test protected, val for
  fitting the temperature only. The bundled scikit-learn digits file is registered by hash (external).
- Fixed from this step:
  - Preflight passed although the entry point `src/run_tempscale.py` did not exist, so `ro run` would
    have recorded failed attempts, and the implement task would have passed with only `make_splits.py`.
    Preflight and `ro status` now check source paths, the config and the argv scripts, and point to
    `/research-implement`.
  - The implement packet loaded NanoResearch's coding phase, which writes a multi-file project,
    `run_all.sh` and a SLURM script into the NanoResearch workspace. The packet now requires the entry
    point and config in the study, treats NanoResearch Phase 2 as layout guidance only, and adds
    data-contracts.md. T-0005 superseded by T-0006.
- **T-0006 implement — EXECUTED LIVE.** A single script `src/run_tempscale.py` (data hash and split checks,
  test never used for fitting). Preflight ok. **`ro run exp-002`: 6/6 runs succeeded** (about 28 s), artifact
  validation passed. **ev-0001 frozen** and verified. T-0007 (analyze) prepared.
- Fixed from this step: attempt ids replaced every `-s` in the run key (`temperature-scaling…` became
  `temperature.scaling…`). Now only the seed separator is replaced. Existing attempt ids are kept
  (opaque, unique).
- **T-0007 analyze — EXECUTED LIVE.** The validator accepted it; only snapshot numbers were quoted. h-001 is supported
  descriptively (ECE lower on 3/3 seeds, accuracy unchanged by construction). The analysis found two gaps:
  - **Fixed:** the SD/limitation text assumed "one fixed data split". Freeze now detects the split design
    (`per_seed` from a split manifest keyed by seed, `fixed` from `split_policy.seed`, otherwise `unknown`)
    and words the SD and limitations to match. Re-frozen as **ev-0002** (supersedes ev-0001; all 38 numeric cells
    identical).
  - **Open (first post-V1 improvement):** no paired-difference table (per-seed treatment − baseline, mean/SD
    of the differences). The export already provides the paired k/n counts as observations.
- **`ro manuscript export --snapshot ev-0002` → ms-0001, T-0008 (write) prepared.** The first attempt was refused by
  strict local checks; both causes were fixed:
  - an author citation from the metric definition reached the log. Study-authored prose in the log now has
    citations and URLs replaced, and the count is recorded in the validation report;
  - table header rows were checked as data rows, so the "15" in `ECE-15` failed. Header rows are now
    skipped.
- **Researcher's scientific review of ev-0002: accepted** (recorded with `ro evidence review`).
- **T-0008 write (PaperOrchestra, short-report) — EXECUTED LIVE.** `ro task complete` passed. `final/paper.pdf`
  has 5 pages. 23 claims are registered (2 headline). `ro audit claims`: 23/23 consistent. The upstream audit scripts
  all exit 0, except `metric_sanity` (advisory: no trivial-baseline line). All 7 references are real: 6 were
  resolved through doi.org with exact title and year; the scikit-learn paper was confirmed on Semantic Scholar
  (its ACM `10.5555` DOI does not resolve on doi.org).
- `ro audit release ms-0001`: 12/13 pass. Only R8 (human 'supported' review of headline claims C001 and C002) remains,
  and it needs the researcher.
- **Researcher signed off headline claims C001 and C002 (`supported`, human). `ro audit release ms-0001`:
  `release_ready`, 13/13 conditions pass.** The writing step and both audits needed no code fix.
- Post-V1 improvements noted: a paired-difference table in snapshots; a claim review sheet with batch
  `ro claims review --from-file`.

## Study-feedback round (2026-12-07): fixes from a real GPU study (Attention3DGS)
The study ran 6 experiments on SLURM, froze 9 snapshots and released 2 manuscripts with `ro` 0.1.0.
These gaps came out of that work, and each now has a test in `tests/test_study_feedback.py`.
- **Runs on another host** (commit `b550a90`): an attempt started on a GPU node is not marked
  interrupted when checked from the login node within its time limit, and preflight checks that
  `execution.python` exists.
- **Experiment-id collision** (the study's finding F-026):
  - Accepting a proposal picked the first id without a `definition.yaml` and never advanced the
    counter, so two accepted proposals without draft definitions got the same id.
  - Now one allocator (`research.allocate_experiment_id`) takes the maximum of the counter, the
    definitions and the `experiments/exp-NNN` folders.
  - `ro resume` raises any lagging id counter to the highest record on disk.
- **Statuses could not change**: findings stayed `open`, questions `open` and hypotheses `active`
  forever.
  - New commands `ro review resolve` (with `--from-file`), `ro question set-status` and
    `ro hypothesis set-status`.
  - Each change is a labeled judgment appended to the record's `status_history` (new optional field)
    and recorded in state.
  - `ro status` counts records by status.
- **The freeze trap**:
  - `ro evidence freeze` always made the new snapshot active, so freezing an unrelated experiment
    blocked the release of a manuscript (R3).
  - New: `--keep-active`, `ro evidence activate`, a note in the freeze output, and a status hint.
- **Venue style files**:
  - `manuscript.venue.files` lists the kit's style files; export copies them into `inputs/venue/`
    and hashes them.
  - Export stops with a clear error when a venue file is missing, and `ro doctor` warns.
  - The write packet now names the venue profile and the double-blind rule, instead of always saying
    `short-report`.
- **Verification**: 97/97 tests pass, and ruff is clean. The JSON schemas of Hypothesis,
  ResearchQuestion and ReviewFinding were regenerated.

## Study-feedback round 2 (2026-12-07, evening): the remaining record gaps
Found while turning the Attention3DGS study's findings into ICCV 2027 proposals. Each now has a test in
`tests/test_study_feedback.py`.
- **No command amended an undecided proposal.** The study edited P-011's file in place twice.
  - New: `ro proposal amend <P-id> <file> --by --kind --reason`.
  - The file holds only the fields to change. Each amendment keeps the earlier values of what it changed
    (`ExperimentProposal.amendments`, new optional field).
  - Locked fields, unknown fields, unknown findings and decided proposals are refused.
- **Accepted stubs were invisible.**
  - An accepted proposal without a draft definition leaves `PROPOSAL_ACCEPTED.yaml`, which `ro status`
    did not list.
  - Now each stub without a definition is a next action (`definition_stubs` in the JSON status).
  - `ro experiment add` with `id: exp-NNN` fills the stub and sets `origin` to the proposal and decision.
    A definition whose origin names another proposal is refused.
- **Findings imported without `--manuscript`** (the study's F-063 to F-073) could not be linked
  afterwards.
  - New: `ro review link <F-ids> --manuscript/--snapshot --by --kind --rationale`.
  - All or nothing; changes are kept in `ReviewFinding.link_history` (new optional field).
- **Duplicate decisions** (the study's D-014 repeats D-013).
  - Re-entering a decision identical to the latest on the same subject is a no-op. Identical means the same
    outcome, decider, role, rationale, flags and accepted fingerprint.
  - Budget and protocol decisions now record the accepted digest (`Decision.fingerprint`).
- **Decisions entered by an agent on the researcher's instruction** were marked only in the rationale.
  - New: `--recorded-by` / `--recorded-by-kind` on `ro proposal decide`, `ro decide budget` and
    `ro decide protocol` (`Decision.recorded_by`, `recorded_by_kind`). `decided_by` stays the decider.
- **Superseded experiments stayed in the next actions.**
  - The study's exp-001, exp-004 and exp-005 were asked to be frozen forever.
  - New: `ro experiment set-status <exp> --status retired|defined` (`ExperimentDefinition.status_history`).
    A retired experiment keeps its runs and records, cannot run, and leaves the next actions.
  - An experiment in a current snapshot cannot be retired.
- **Verification:** 103/103 tests pass, and ruff is clean. The Decision, ExperimentProposal, ReviewFinding and
  ExperimentDefinition schemas were regenerated. Docs: `docs/resume-and-corrections.md` and the research-plan and research-review
  skill templates.

## Study-feedback round 3 (2026-12-08): the number check of analyses and manuscripts
Found while analysing the study's interim snapshot ev-0010. Tested in `tests/test_study_feedback.py`.
- **Record ids, references and years were read as quantities.** The check rejected `exp-012` (as 12),
  `T-0034`, `§4.1`, `Fig. 15` and `Lavoué 2018`. Earlier analyses avoided them by rewording (ids up to 010
  passed only because 10 counts as trivial).
  - `extract_numbers` now marks each number with a `kind`. `identifier` covers an integer after letters and a
    hyphen. `reference` covers a number after §, `\S`, Fig., Figure, Table, Sec., Section, Eq., Appendix or
    Algorithm. `year` covers a four-digit integer from 1900 to 2100 after a word of three or more characters
    that starts with a capital, or after "et al.". `ordinal` covers an integer followed by st, nd, rd or th
    ("the 95th percentile"). All four are trivial.
  - Quantities stay checked. That includes decimals, negatives, percents, and four-digit values with no name
    before them ("over 2018 Gaussians", "N 2018").
- **A percent sign hid the rest of a Markdown line.** The analysis check used the LaTeX reading, where `%`
  starts a comment, so every number after "95%" on a line of `analysis.md` went unchecked.
  - `extract_numbers(..., latex=False)` reads Markdown, and the `research.analyze` validator uses it.
  - Manuscripts keep the LaTeX reading.
- **An analysis edited after its task completed was never checked again.** `ro task complete` answered
  "already finalized", and `ro status` did not show the edit. The study's ev-0007 analysis had been edited
  that way.
  - The recorded output digest is now compared for `research.analyze` tasks (`tasks.RECHECK_ON_EDIT`).
    `ro status` lists an edited analysis as a next action (`outputs_changed_since_validation` in the JSON),
    and `ro task complete` validates it again.
  - Every earlier check is kept in `completion["previous"]`. A failed re-check sets `failed_validation`.
  - Other task kinds are re-checked elsewhere: implement by run fingerprints, plan by `ro experiment add`,
    write by `ro audit` and the release hashes.
- **A run reads its config as JSON, but smoke tests read the YAML.** The study's exp-011 s0 failed on
  `cfg[...][seed]` after a passing smoke test. YAML integer keys arrive as strings in
  `resolved_config.json`.
  - `ro experiment add` and the `research.implement` check now warn about every mapping with non-string keys,
    in the base config and in the condition overrides (`runs.config_key_warnings`). `ro task complete` prints
    validator warnings.
  - The implement packet says to smoke-test with the JSON form.
- **LIMITATIONS.md said the SD across seeds reflects "optimization variability only".** In the study's
  exp-010 and exp-012, the seed also selects recorded upstream runs: other reconstructions, stored channels and
  training targets (finding F-085). The fixed-split sentence now says the SD reflects what the run seed changes,
  including any per-seed inputs. Snapshots that are already frozen keep their text.
- **One plan task per question.** The study's q-002 led to two accepted stubs, exp-009 and exp-010. The
  plan task had one draft path and one stage item for both.
  - New: `ro task prepare plan <q> --experiment exp-NNN`. It writes the draft to
    `_drafts/<q>-<exp>-definition.yaml` with stage item `plan:<q>:<exp>`, and tells the agent to set
    `id: exp-NNN`.
  - On completion, a draft with another id is refused. An id that no accepted stub reserved is refused.
  - The stub next action names the option.
- **Verification:** 107/107 tests pass, and ruff is clean.

- `ro task complete` on a finalized task whose outputs were edited no longer says "unchanged": it lists the edited
  outputs and where they are checked (plan drafts by `ro experiment add`, code by run fingerprints, manuscripts by
  `ro audit`). Found when a Sal3DGS protocol was revised after its plan task (study T-0041).
- The number check reads the typographic minus sign (U+2212) as a minus: "−0.1457" in Markdown is the recorded
  -0.1457, not 0.1457. An en dash between numbers stays a range (ev-0012 analysis).
- The number check skips ISO dates, also inside file names (`decisions-2026-12-08.md`): a date is a label, not a
  quantity, and its month and day were flagged as unrecorded numbers (ev-0012 analysis).
- `ro status` lists the review steps of every current snapshot, not only the active one: a missing analysis task, a
  missing methodology review pass, and the researcher's `ro evidence review`. With `--keep-active` the new snapshots
  are current but not active, so their reviews were never listed (study ev-0010 to ev-0012).
- `ro status` names experiments whose protocol was frozen on the first run with no researcher decision, and the `ro run`
  action says when no decision is recorded yet. `ro decide protocol` now says what the decision does to the runs. Run
  fingerprints hold the protocol file, not the decision, so a retrospective decision makes no run stale. The old
  message said "affected runs are stale" in every case.
- `ro evidence freeze` keeps each attempt's output tree under `raw/<attempt>/`. It used to copy every output to
  `raw/<attempt>/<file name>`, so same-named files in different folders overwrote each other: in study ev-0011,
  `bimba.npz` was arm (iii)'s file and 21 of 32 arm (ii) channel files were missing. They were still pinned by hash in
  the attempt records (finding F-101). Snapshots frozen before this fix keep their layout.
- The analysis number check also accepts the unit counts recorded on the cells (`n_units`). An analysis must state n,
  and "over 26 object units" was rejected, although the snapshot records it (ev-0011, F-103).
- The snapshot's SD description no longer says that each seed is "one independent training run" that "reflects
  optimization variability". It says that the SD reflects what the run seed changes, and that a part the seed does not
  change has an SD of 0, which is not uncertainty (study findings F-085 and F-103: exp-007 trains nothing).
- Attempt records name the GPUs the run could see (nvidia-smi: name, driver, memory; filtered by
  `CUDA_VISIBLE_DEVICES`), and `kind` is `gpu` when there are any. `logical_cpus` counts the CPUs the process may use (a
  SLURM allocation), not the node's. Before this fix every attempt said `cpu` with no GPU, including the GPU runs
  (study finding F-013).

## Validation commands and outcomes (final run, 2026-12-02)
| Command | Outcome |
| --- | --- |
| `./scripts/ci.sh` | passed (all steps below) |
| `uv run ruff check src tests scripts` | All checks passed |
| `uv run ro upstream sync && uv run ro upstream status` | both upstreams ok at the locked commits |
| `uv run pytest -q -m "not upstream and not adapter and not acceptance"` | 41 passed |
| `uv run pytest -q -m "upstream or adapter"` | 43 passed |
| `uv run pytest -q -m acceptance` | 1 passed |
| `uv run pytest -q` (all) | 85 passed |
| `uv run ro demo run <new dir>` | 9/9 steps ok, 23/23 checks, ~10 s CPU |
| CLI path from a NanoResearch fixture to PaperOrchestra (inspect → import ×2 → exclude → freeze → export) | passed; re-import `changed: false`; fixture source byte-identical; log states runs were executed outside ResearchOrchestra |

## Verification levels (reported separately)
1. **Offline core/demo checks — PASSED.** 41 core tests plus the CPU acceptance demo. No network,
   model API, GPU or private data.
2. **Adapter checks against pinned upstream scripts and constructed schema fixtures — PASSED.**
   43 tests: the real PaperOrchestra scripts from the pinned copy, and NanoResearch import/prepare
   against **constructed** fixtures derived from the pinned schemas.
3. **Actual Claude-driven NanoResearch → PaperOrchestra run — PASSED (2026-12-02).** Study
   `~/studies/tempscale-digits` (scikit-learn digits, CPU). Every agent stage was executed live by the
   researcher's Claude Code sessions from prepared packets:
   - NanoResearch ideation (T-0001) and planning (T-0002); `ro nanoresearch import`;
   - plan (T-0004), implement (T-0006), analyze (T-0007), PaperOrchestra write (T-0008).

   ResearchOrchestra executed the runs (6/6) and froze ev-0002. The researcher recorded the scientific
   review and the headline-claim sign-offs. `ro audit release ms-0001`: `release_ready`. The 10
   integration issues found along the way are fixed with tests (see the study section above). An earlier
   live PaperOrchestra handoff on the synthetic `demo-study` also remains valid; its release gate needs
   the researcher's R2/R8 judgments.
   - Still verified only against constructed fixtures: a workspace produced by NanoResearch's
     **Python CLI** dialect. The live run used the Claude-command dialect.

## Current blockers and unverified items
- No hard blockers.
- Unverified:
  - import of a NanoResearch workspace written by its Python CLI (the Claude-command dialect was imported live);
  - the `ro upstream update --accept` write path (dry run only);
  - GPU execution; native Windows (unsupported by design; WSL expected to work but not tested);
  - the GitHub Actions workflow (only the local `scripts/ci.sh` was run).
- Upstream friction observed in the live run: Semantic Scholar rate limits, classic papers lacking
  abstracts, and a refinement-guidance vs Limitations tension. These are documented in
  `docs/upstream-compatibility.md`.

## Next executable step
V1 is complete. Optional, in `~/studies/tempscale-digits`:
1. Close the loop: `ro task prepare review-manuscript ms-0001` → `/research-review ms-0001` → `ro proposal
   create` (e.g. the deferred training-split ablation) → `ro proposal decide` (researcher).
2. Post-V1 to-do (tracked in the README Roadmap): the iterative researcher-in-the-loop ideation `ro idea`
   (rounds with papers + datasets, verified references, questions for the researcher, versioned idea, accept
   → q-001 + `research/literature/`); a paired-difference table in snapshots; a claim review sheet with batch
   review; PaperBanana diagrams with a paid-tier key.

- **Log scrubbing, table labels and cited figure numbers (2026-12-08).** A live export failed the strict log checks on
  a condition label "Wang et al. 2018 (16 objects)" in table rows (rows were never scrubbed) and on "the Fig. 15 CNN"
  of a cited work in a metric definition. `scrub_log_text` now drops "et al." inside table rows ("Wang 2018"; same
  line and columns, so the cell map holds) and, on a prose line where a citation was replaced, replaces numbered
  figure or table references with a neutral note. A numbered reference on a line without a citation is the log's own
  and still fails. Test: `test_log_scrubbing_table_labels_and_figure_references`.
- **Upstream check time limit in `ro audit claims` (2026-12-08).** In a live study (a 520 KB experimental log, a
  46 KB paper), the pinned `numeric_consistency.py` ran past the fixed 300 s limit of `run_script`. The
  `TimeoutExpired` was not caught, so the whole audit aborted and nothing was recorded. Changes:
  - `run_script` now kills a script that overruns and returns `exit_code: None, timed_out: True`;
  - `ro audit claims` records `timed_out` and `timeout_seconds` per upstream check, and its interpretation says
    "timed out: no result";
  - the limit is the new study setting `manuscript.upstream_check_timeout_seconds` (default 1800).

  The release gate does not read upstream exit codes, so its behaviour is unchanged. Tests: `tests/test_upstream_timeout.py`
  (3).
