# BUILD_STATUS

Last updated: 2026-12-02 (V1 build + README/tutorial presentation round). Kept accurate enough to resume after context loss.

## Pinned upstream revisions
| Upstream | Commit | Checkout (gitignored) | Verified |
| --- | --- | --- | --- |
| NanoResearch (OpenRaiser), MIT | `584fd06f295bda51712311794e63ee7b7a68f930` | `upstream/NanoResearch` | 21/21 compatibility checks |
| PaperOrchestra (Ar9av), MIT | `bd37acd31b96be75df0ac93f97070aa80c354c2c` | `upstream/PaperOrchestra` | 24/24 compatibility checks; `ro upstream update` dry run against the pin: 24/24, lock and checkout unchanged |

- Lock: `src/researchorchestra/resources/upstream.lock.json`. Report: `docs/upstream-compatibility.md`.
- The pre-existing `~/paper-orchestra` (`fcf8a38…`, older) and its `~/.claude/skills` symlinks were left
  untouched; `ro doctor` warns that they can shadow project skills.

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

## Validation commands and outcomes (final run, 2026-12-02)
| Command | Outcome |
| --- | --- |
| `./scripts/ci.sh` | passed (all steps below) |
| `uv run ruff check src tests scripts` | All checks passed |
| `uv run ro upstream sync && uv run ro upstream status` | both upstreams ok at the locked commits |
| `uv run pytest -q -m "not upstream and not adapter and not acceptance"` | 33 passed |
| `uv run pytest -q -m "upstream or adapter"` | 39 passed |
| `uv run pytest -q -m acceptance` | 1 passed |
| `uv run pytest -q` (all) | 73 passed |
| `uv run ro demo run <new dir>` | 9/9 steps ok, 23/23 checks, ~10 s CPU |
| CLI path from a NanoResearch fixture to PaperOrchestra (inspect → import ×2 → exclude → freeze → export) | passed; re-import `changed: false`; fixture source byte-identical; log states runs were executed outside ResearchOrchestra |

## Verification levels (reported separately)
1. **Offline core/demo checks — PASSED.** 33 core tests plus the CPU acceptance demo. No network,
   model API, GPU or private data.
2. **Adapter checks against pinned upstream scripts and constructed schema fixtures — PASSED.**
   39 tests: the real PaperOrchestra scripts from the pinned copy, and NanoResearch import/prepare
   against **constructed** fixtures derived from the pinned schemas.
3. **Actual Claude-driven NanoResearch → PaperOrchestra run — NOT RUN end to end.**
   - **PaperOrchestra half: EXECUTED LIVE.** A Claude Code delegate in this session executed the
     prepared handoff T-0001 in `demo-study/` with the pinned project-local skills (short-report
     profile).
     - Outline, literature review (5 references verified via Semantic Scholar plus Crossref/OpenAlex
       cross-checks), outline reconciliation, section writing, one refinement pass, and the
       claim-evidence audit.
     - `final/paper.pdf` compiled (7 pages).
     - `ro task complete T-0001`: PASSED. `ro audit claims ms-0001`: 12/12 claims consistent.
     - `ro audit release ms-0001`: `not_release_ready`, failing only R2 and R8 (no recorded human
       scientific or semantic review). This is expected and correct.
     - Skipped: plotting re-render and VLM critique (the input figure was reused), refinement
       iterations 2–3, and the optional pass checking that cited sources support each sentence.
   - **NanoResearch half: NOT RUN live.** The demo experiments were executed directly by
     ResearchOrchestra, not by NanoResearch. NanoResearch ideation/planning/coding/analysis packets
     and the importer were verified only with constructed fixtures. Reason: no real NanoResearch
     workspace exists, and a live run would need literature search and coding work beyond this build.
     The synthetic demo must not be described as run by NanoResearch.

## Current blockers and unverified items
- No hard blockers.
- Unverified:
  - import of a real (non-constructed) NanoResearch workspace;
  - auto-discovery of the project skills by a fresh Claude Code session started inside a study
    (`/skills`) — verified only structurally (paths and frontmatter per the docs);
  - the `ro upstream update --accept` write path (dry run only);
  - GPU execution; native Windows (unsupported by design; WSL expected to work but not tested);
  - the GitHub Actions workflow (only the local `scripts/ci.sh` was run).
- Upstream friction observed in the live run: Semantic Scholar rate limits, classic papers lacking
  abstracts, and a refinement-guidance vs Limitations tension. These are documented in
  `docs/upstream-compatibility.md`.

## Next executable step
1. `cd demo-study && claude`, then run `/skills` to confirm that the `research-*` and pinned
   PaperOrchestra skills are discovered.
2. Record the researcher judgments and check the release gate:
   - `ro evidence review ev-0001 --verdict ... --reviewer <you> --kind human --rationale ...`
   - `ro claims review ms-0001 C001 --verdict ... --reviewer <you> --kind human --rationale ...`
   - then `ro audit release ms-0001`.
3. For level 3: `ro init <study>`, then `ro nanoresearch prepare planning --workspace <a real
   NanoResearch workspace>` (or import one), and continue through `ro run` → `ro evidence freeze` →
   `ro manuscript export` → `/research-write`.
