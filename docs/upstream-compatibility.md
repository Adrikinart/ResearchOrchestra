# Upstream compatibility report

Pins live in `src/researchorchestra/resources/upstream.lock.json` (URL, full commit SHA, commit date,
license hash, and SHA-256 of every upstream file whose interface ResearchOrchestra depends on).
`ro upstream status` re-verifies them; `ro upstream update <name> --ref <ref> [--accept]` re-runs the
behavioural compatibility checks in `researchorchestra.upstream.compatibility_checks` before the lock
can change. Checkouts are never edited.

| Upstream | URL | Pinned commit | Commit date | License |
| --- | --- | --- | --- | --- |
| NanoResearch | https://github.com/OpenRaiser/NanoResearch | `584fd06f295bda51712311794e63ee7b7a68f930` | 2026-10-09 | MIT (© 2026 NanoResearch Contributors) |
| PaperOrchestra (Claude-compatible) | https://github.com/Ar9av/PaperOrchestra | `bd37acd31b96be75df0ac93f97070aa80c354c2c` | 2026-12-02 | MIT (© 2026 ar9av) |

The Google Research PaperOrchestra implementation was **not** used; the skill-based Ar9av port is the
integration target. A pre-existing `~/paper-orchestra` checkout on this machine (commit `fcf8a38…`,
symlinked into `~/.claude/skills`) is older than the pin and is left untouched; see "Skill
precedence" below.

Both pins passed all checks when recorded (21/21 NanoResearch, 24/24 PaperOrchestra; see
`tests/test_upstream_and_acceptance.py`).

## PaperOrchestra

### Verified entry points (at the pin)
| Interface | Verified behaviour | Used by |
| --- | --- | --- |
| `skills/paper-orchestra/scripts/init_workspace.py --out DIR [--force]` | Creates `inputs/ inputs/figures/ figures/ drafts/ refinement/ final/ cache/`, `inputs/README.md` and a fallback `inputs/template.tex`. **Does not** create idea/log/guidelines. Exits 1 on a non-empty directory without `--force`. | `ro manuscript export` (always into an empty staging dir; never `--force`) |
| `skills/paper-orchestra/scripts/validate_inputs.py --workspace DIR` | Exit 1 only for `ERROR`/`MISSING`/`EMPTY`. Missing `## 1. Experimental Setup` / `## 2. Raw Numeric Data` headings are `WARN` (exit 0); `## 3.` is not checked; each check stops at its first problem; guideline check is a keyword heuristic (`page`, `deadline`/`cutoff`/`submission`). | export gate (exit 0 required) |
| `skills/paper-orchestra/scripts/check_idea_density.py --idea --log` | Exit 0 pass / 1 fail / 2 missing file. Checks idea ≥ 50 words, a hypothesis keyword, ≥ 5 numbers in the log, idea/log Jaccard < 0.5; table count is a warning. | export gate |
| `skills/paper-orchestra/scripts/validate_consistency.py --idea --log` | Warning-only (exit 1 = WARN). | recorded, non-blocking |
| `skills/claim-evidence-audit/scripts/log_provenance.py --log --root [--strict]` | Understands `<!-- src: PATH sha256:HEX -->` tags per `##` section; `--strict` fails on untagged numbers or unpinned tags. | export gate with `--root <snapshot>`; re-run in audits |
| `skills/claim-evidence-audit/scripts/metric_sanity.py --log [--paper]` | Warnings only (e.g. missing `trivial baseline:` line). | recorded, non-blocking |
| `skills/paper-orchestra/scripts/claim_evidence_gate.py --paper --log --out` | WARN gate (exit 1 = warnings). | audit (raw report retained) |
| `skills/claim-evidence-audit/scripts/numeric_consistency.py --paper --log [--out]` | Exit 1 when paper numbers are not found in the log (rounding-aware). | audit (raw report retained) |
| `skills/claim-evidence-audit/scripts/extract_claims.py --paper --out` | Heuristic claim extraction. | audit (raw report retained) |
| `skills/paper-orchestra/scripts/anti_leakage_check.py PAPER`, `claim-evidence-audit/scripts/redaction_scan.py PAPER` | Heuristic scans. | audit (raw report retained) |

### Artifact mapping (evidence snapshot → PaperOrchestra inputs)
| PaperOrchestra input | Produced from | Notes |
| --- | --- | --- |
| `inputs/idea.md` | research question(s), hypothesis(es) (labeled as hypotheses), `research/method.md`, condition descriptions | Sparse variant headings: Problem Statement / Core Hypothesis / Proposed Methodology (High-Level Technical Approach) / Expected Contribution. Predictions are labeled "recorded before the first run" only when timestamps show it. |
| `inputs/experimental_log.md` | snapshot tables, definitions, dataset manifests, limitations | Exact `## 1. Experimental Setup`, `## 2. Raw Numeric Data`, `## 3. Qualitative Observations`; no citations, URLs, author names or numbered table/figure references (ResearchOrchestra strict check); every numeric table cell is mapped in `ro/cell_map.json`; sections carry snapshot-relative `src` tags. Section 3 contains only deterministic factual statements generated from records and the snapshot limitations. |
| `inputs/template.tex` | venue template copied verbatim, or the ResearchOrchestra internal-draft template | The internal template follows the upstream fallback's section structure, adds Limitations, an "Internal draft — not a submission" notice and `\author{Author information not configured}`. |
| `inputs/conference_guidelines.md` | venue guidelines copied verbatim, or internal-draft guidelines | Internal draft: `short-report` profile (upstream `references/profiles.md`), no deadline, literature cutoff "not configured" (see adaptation below). |
| `inputs/figures/*.png` | snapshot figures rendered by stored scripts from recorded values | |

### Adapted steps (documented, not silent)
- **Scaffold step.** The orchestrator SKILL.md starts with `init_workspace.py`; ResearchOrchestra
  runs it during export, so the writing packet tells Claude to skip it.
- **`agent-research-aggregator`.** The orchestrator suggests it when inputs are missing; it scans agent
  cache/history directories, which V1's evidence policy forbids. It is not installed into studies and
  the packet forbids it. Inputs are always present after export.
- **Literature cutoff.** `validate_inputs.py` only warns when the guidelines lack a deadline/cutoff.
  ResearchOrchestra never invents one: internal-draft guidelines state that no deadline exists and
  that, if a step requires a cutoff, the actual search date is used and recorded as such.
- **Claim checking.** Upstream percentage-based coverage (`coverage_gate.py`, default 80 %) and WARN
  gates are retained as raw reports only. Release readiness is decided by ResearchOrchestra's
  per-condition gate (`ro audit release`).

### External services read by the pinned scripts (verified in source)
| Variable | Read by | Purpose |
| --- | --- | --- |
| `SEMANTIC_SCHOLAR_API_KEY` | `literature-review-agent/scripts/s2_search.py` | sent as `x-api-key`; higher rate limit (keyless works at ≤ 1 QPS) |
| `PAPER_ORCHESTRA_MAILTO`, `CROSSREF_MAILTO`, `OPENALEX_MAILTO` | `crossref_client.py`, `openalex_client.py` | polite-pool contact e-mail |
| `EXA_API_KEY`, `TAVILY_API_KEY`, `SERPLY_API_KEY`, `KEENABLE_API_KEY` | `exa_search.py`, `tavily_search.py`, `serply_search.py`, `keenable_search.py` | optional Phase-1 search backends |
| `PAPERBANANA_PATH`, `PAPERBANANA_MAIN_MODEL`, `PAPERBANANA_IMAGE_MODEL` | `plotting-agent/scripts/paperbanana_render.py` | optional PaperBanana backbone; the wrapper inserts `PAPERBANANA_PATH` into `sys.path`, so it must run with PaperBanana's Python 3.12 requirements; `--check-backend` exits 0 when ready, 2 when not configured |

ResearchOrchestra policy on top of these: paid or LLM-backed services (PaperBanana, Exa, Tavily,
Serply, keyed Keenable) may be used only if listed in `budget.paid_services` (a recorded budget
decision); the writing packet states the allowed set; PaperBanana is limited to conceptual diagrams
(`--task diagram`) because data figures must be rendered from recorded values. `ro doctor` reports
which variable *names* are set and runs `--check-backend` when `manuscript.figure_backend: paperbanana`.

### Skill precedence and installation
Studies receive complete copies of `skills/{paper-orchestra, outline-agent, plotting-agent,
literature-review-agent, section-writing-agent, content-refinement-agent, claim-evidence-audit,
shared}` under `.claude/skills/`, so upstream `skills/...` references resolve against
`<study>/.claude/`. The upstream LICENSE and a `VENDOR.json` (commit + per-file SHA-256) are stored in
`.researchorchestra/vendor/paperorchestra/`. Personal skills in `~/.claude/skills` with the same
names may take precedence over project skills in Claude Code; `ro doctor` reports such conflicts and
every writing packet names the pinned SKILL.md by explicit path. No global symlinks are required.

## NanoResearch

### Verified conventions (at the pin)
- Workspace layout: `manifest.json`, `papers/`, `plans/`, `drafts/`, `figures/`, `logs/`, plus `code/`
  (Python pipeline, `WORKSPACE_DIRS` in `nanoresearch/pipeline/workspace.py`) or `experiment/`
  (Claude `/project:*` commands). Default root `~/.nanoresearch/workspace/research/` — ResearchOrchestra
  never searches it; workspaces are passed explicitly.
- Two manifest dialects: Python `WorkspaceManifest` (`schema_version "1.1"`, UPPERCASE stages incl.
  `INIT`/`EXPERIMENT`/`FORMAT_FIX`, artifact objects with checksums) and the command dialect
  (lowercase stages, string artifacts) — both described in `.claude/commands/status.md`.
- Artifact paths verified in code: `papers/ideation_output.json`, `plans/experiment_blueprint.json`,
  `plans/setup_output.json`, `plans/coding_output.json`, `plans/execution_output.json`,
  `plans/analysis_output.json`, `drafts/figure_output.json`, `drafts/review_output.json`,
  `logs/experiment_output.json`, `plans/survey_blueprint.json`. Note: `skills/nanoresearch-experiment/SKILL.md`
  refers to `papers/experiment_blueprint.json`; the code and commands use `plans/`.
- Two blueprint shapes: the pydantic `ExperimentBlueprint` (`nanoresearch/schemas/experiment.py`:
  `title, hypothesis_ref, datasets, baselines, metrics[{name, higher_is_better, primary}],
  ablation_groups, experiment_matrix, ...`) and the `/project:planning` command shape (`hypothesis,
  metrics{primary, secondary}, ablations, resources`).
- Raw results: `results/metrics.json` (`ExperimentResults`: `main_results[{method_name, dataset,
  is_proposed, metrics[{metric_name, value, std, num_runs}]}]`, `ablation_results`, `training_log`),
  `results/run_manifest.json` (`runs[{run_id, role, status, runtime_seconds, config, artifact_paths,
  failure_reason}]`).
- `execution_output.json` (Python): `experiment_status`, `execution_backend`, `final_status`,
  `result_contract`, … ; `analysis_output.json` is narrative/interpretation in both dialects.
- CLI (`nanoresearch.cli:app`): `run --topic`, `resume --workspace`, `status --workspace`, `list --root`,
  `export --workspace --output`, `inspect --workspace --stage`, `deep`, `config`, `delete`, `init`,
  `profile ...`, `skills ...`, `select-env`, `ram-train`, `feishu`. There is **no** stop-after-stage
  option. The Python pipeline requires an OpenAI-compatible model API (`openai` dependency).

### Supported modes in V1
| Mode | Status | Reason |
| --- | --- | --- |
| Import an existing workspace (both dialects) | supported (`ro nanoresearch inspect/import`) | byte-identical copies, normalized records, explicit provenance gaps; see `docs/import-nanoresearch.md` |
| Claude-mediated ideation / planning / coding / analysis | supported as task packets (`ro nanoresearch prepare`) | Claude follows the vendored, pinned command file; ResearchOrchestra validates the output shape |
| Launch experiments through NanoResearch (`/project:experiment` Phase 3 or the Python CLI) | **unsupported** | defaults to SLURM `#SBATCH --time=30-00:00:00`, unbounded `pip install`/dataset downloads, and the Python CLI needs a separate model API; V1 runs experiments only through `ro run` with recorded limits |
| NanoResearch writing/review stages | not used | PaperOrchestra is the single writing pipeline |

NanoResearch command files are vendored read-only into `.researchorchestra/vendor/nanoresearch/reference/`
with their LICENSE and hashes; they are **not** installed as invocable `.claude/commands`.

## Observations from the live writing run (2026-12-02, PaperOrchestra `bd37acd`)
- The outline validator imports `jsonschema`, and citation matching uses `python-Levenshtein`; these come
  from the upstream `requirements.txt` and are available via `uv sync --extra paperorchestra`.
- Semantic Scholar's public search returned HTTP 429 for most of the run; the agent used the batch
  lookup by DOI/arXiv id and recorded the deviation in `citation_pool.json`. Several classic papers have
  no abstract in Semantic Scholar and therefore fail the skill's verification rule; the `short-report`
  floor of ≥ 4 verified references is consequently fragile for older literature.
- The content-refinement skill's guidance discourages stating limitations in places, while the
  internal-draft guidelines (and the `short-report` floor) require a Limitations section; the writer
  kept the Limitations section. This is an upstream instruction tension, not changed by ResearchOrchestra.

## Limitations
- Compatibility is verified for the pinned commits only. Shapes not listed above fail import with an
  actionable `IncompatibleUpstreamError`; unknown upstream fields are preserved verbatim without
  assigned meaning.
- The upstream validators are heuristics; passing them does not establish scientific validity.
- Native Windows is unsupported (POSIX `fcntl` locks, process groups, `/proc` identity); use WSL.
