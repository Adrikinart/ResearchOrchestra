<a id="top"></a>

# Tutorial — from an idea to a paper, step by step

This tutorial walks through one complete iteration of the research loop: question, ideation,
plan, code, runs, evidence, analysis, manuscript, audit, review and the next experiment. Every step
says **where** it happens and **which command** to type.

<p align="center"><img src="assets/research-loop.svg" alt="The iterative research loop" width="100%"></p>

| Badge | Where | Meaning |
| --- | --- | --- |
| 🖥️ **Terminal** | any shell; `ro -C <study>` or `cd <study>` first | deterministic commands; they record, validate and never "think" |
| 🤖 **Claude Code** | a `claude` session **started in the study folder** | reasoning work; it follows a task packet and ends with `ro task complete` |
| 👤 **You decide** | terminal | a recorded judgment (reviewer + rationale); never automated |

> IDs such as `T-0003`, `exp-002` or `ev-0001` below are what a fresh study following this tutorial
> produces. Yours may differ: `ro status` always shows the current ones and the next valid actions.

**Contents**
[0. One-time setup](#0-one-time-setup-per-machine) ·
[1. Create the study](#1-create-the-study) ·
[2. Research question](#2-research-question) ·
[3. Ideation & literature](#3-ideation--literature-nanoresearch) ·
[4. Plan & protocol](#4-plan--protocol) ·
[5. Implementation](#5-implementation) ·
[6. Execution](#6-execution) ·
[7. Evidence & analysis](#7-evidence-snapshot--analysis) ·
[8. Manuscript](#8-manuscript-paperorchestra) ·
[9. Audit & sign-off](#9-claim-audit--sign-off) ·
[10. Review & next iteration](#10-review--next-iteration) ·
[Session map](#session-map) · [Cheat sheet](#cheat-sheet)

---

## 0. One-time setup (per machine)

### 0.1 Prerequisites — 🖥️ Terminal
| Tool | Install | Check |
| --- | --- | --- |
| git, Linux or WSL2 | your package manager | `git --version` |
| [uv](https://docs.astral.sh/uv/) | `curl -LsSf https://astral.sh/uv/install.sh \| sh` (or `pip install --user uv`) | `uv --version` |
| [Claude Code](https://code.claude.com/docs/en/quickstart) | `curl -fsSL https://claude.ai/install.sh \| bash` (other methods: see the quickstart) | `claude --version` |
| LaTeX (for PDFs) | e.g. `sudo apt install texlive-latex-extra texlive-bibtex-extra latexmk` | `latexmk -v` |

### 0.2 Install ResearchOrchestra — 🖥️ Terminal
```bash
git clone https://github.com/Adrikinart/ResearchOrchestra.git ~/ResearchOrchestra
cd ~/ResearchOrchestra
uv sync --extra demo --extra paperorchestra   # locked env: numpy/matplotlib + PaperOrchestra helper deps
uv run ro upstream sync                       # clones NanoResearch + PaperOrchestra at the pinned commits
uv run ro doctor                              # pins, tools, LaTeX, service variables
```
Make `ro` available everywhere (pick one):
```bash
uv tool install -e '.[demo,paperorchestra]'                 # installs `ro` into ~/.local/bin (editable)
# or, without installing anything:
alias ro='uv run --project ~/ResearchOrchestra ro'          # add to ~/.bashrc
```
Try the 10-second demo once to see a complete loop: `ro demo run /tmp/ro-demo`.

<a id="keys"></a>

### 0.3 API keys and external services — 🖥️ Terminal
Keys live **outside** any study, in a private file that you load before starting Claude Code. Claude
Code passes its environment to the PaperOrchestra scripts it runs. ResearchOrchestra never records
the values: only allow-listed variable *names* appear in `ro doctor`, and secrets in experiment
argv are refused.

```bash
mkdir -p ~/.config/researchorchestra
install -m 600 /dev/null ~/.config/researchorchestra/secrets.env
$EDITOR ~/.config/researchorchestra/secrets.env
```
```bash
# ~/.config/researchorchestra/secrets.env   (KEY=value lines; never commit this file)
SEMANTIC_SCHOLAR_API_KEY=...          # recommended: higher rate limit for citation verification
PAPER_ORCHESTRA_MAILTO=you@your-lab.org   # polite-pool contact for Crossref/OpenAlex (or CROSSREF_MAILTO / OPENALEX_MAILTO)
PAPERBANANA_PATH=$HOME/tools/PaperBanana   # optional, see below
GOOGLE_API_KEY=...                    # only with PaperBanana: its default models are Gemini (or OPENROUTER_API_KEY)
# PAPERBANANA_MAIN_MODEL=...          # overrides of PaperBanana's default models; needed when your key
# PAPERBANANA_IMAGE_MODEL=...         # answers 404 for them (see troubleshooting.md)
# EXA_API_KEY=... / TAVILY_API_KEY=... / SERPLY_API_KEY=... / KEENABLE_API_KEY=...   # optional paid search backends
```
Load it in the shell that will start Claude Code:
```bash
set -a; source ~/.config/researchorchestra/secrets.env; set +a
ro doctor     # "external-service environment variables" lists which names are set (never values)
```
Write `KEY=value` with **no space after `=`**. With `KEY= value`, bash runs the value as a command
and prints it in a "command not found" error. That leaves the key unset and shows it in your terminal,
and in any agent transcript that ran the command. If you ever see that error, fix the line and
rotate the key. Editors may also reset the file mode; check it with `stat -c %a` (should be `600`).

| Service | Why | Variable(s) | Get it |
| --- | --- | --- | --- |
| **Semantic Scholar** | PaperOrchestra verifies every citation through it; without a key you share a public pool and hit HTTP 429 more often | `SEMANTIC_SCHOLAR_API_KEY` (sent as `x-api-key` by `s2_search.py`) | request form on the [Semantic Scholar API page](https://semanticscholar.org/product/api) |
| Crossref / OpenAlex | cross-checks against hallucinated citations (no key) | `PAPER_ORCHESTRA_MAILTO` | your e-mail |
| **PaperBanana** | optional conceptual diagrams (method overview) in the plotting step | `PAPERBANANA_PATH`, plus `GOOGLE_API_KEY` for its default Gemini models (or `OPENROUTER_API_KEY`); optional model overrides | [github.com/dwzhu-pku/PaperBanana](https://github.com/dwzhu-pku/PaperBanana) (Apache-2.0); key from [Google AI Studio](https://aistudio.google.com/apikey) or OpenRouter |
| Exa / Tavily / Serply / Keenable | optional literature search backends (paid, except keyless Keenable) | `EXA_API_KEY`, `TAVILY_API_KEY`, `SERPLY_API_KEY`, `KEENABLE_API_KEY` | providers' dashboards |

**PaperBanana setup (optional).** The wrapper in PaperOrchestra imports PaperBanana from
`PAPERBANANA_PATH`, so it must run with a Python 3.12 environment where PaperBanana's requirements
are installed (any user-writable directory works; `/opt` usually needs root):
```bash
git clone https://github.com/dwzhu-pku/PaperBanana ~/tools/PaperBanana && cd ~/tools/PaperBanana
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
cp configs/model_config.template.yaml configs/model_config.yaml   # gitignored; keys may stay empty here
.venv/bin/python scripts/prepare_bench.py --tasks diagram         # reference diagrams, about 240 MB
```
PaperBanana reads `GOOGLE_API_KEY` / `OPENROUTER_API_KEY` from the environment before its config
file, so the key can stay in `secrets.env` with the others.

Know the cost before you approve it. With the reference set installed, PaperOrchestra's wrapper
runs PaperBanana's "auto" retrieval: for **each diagram** it sends the caption and method text of
200 reference diagrams (about 3 M characters, roughly 0.7 M tokens) to the main model, then the
planner, stylist, image model and up to `--max-critic-rounds` critic passes (default 3). Without
the reference set, retrieval silently falls back to none: cheaper, but PaperBanana's authors advise
against it.

PaperBanana needs a **paid-tier** key. In our test on 2026-12-02, a free-tier Google AI Studio
key had a quota of 0 for every Gemini image model. Its main-model limit of 250 k input tokens per
minute was also below the size of the retrieval request. Enable billing on the key's Google Cloud
project, or use an OpenRouter key with credit. Model names also differ per key: if the log shows
`404 NOT_FOUND`, set `PAPERBANANA_MAIN_MODEL` / `PAPERBANANA_IMAGE_MODEL` (see
[troubleshooting](troubleshooting.md)).

PaperBanana sends idea and log text to the model provider you configured, so a study must opt in
explicitly (step 1.2). ResearchOrchestra only lets it draw **conceptual diagrams**. Figures that
show measured values always come from the evidence snapshot's recorded data and scripts.

---

## 1. Create the study

### 1.1 Initialize — 🖥️ Terminal
```bash
ro init ~/studies/gaze-jepa --profile vision-attention \
   --python ~/miniconda3/envs/gaze/bin/python --researcher "Your Name"
cd ~/studies/gaze-jepa && git init && git add -A && git commit -m "Initialize study"   # recommended
```
`--python` is the interpreter that runs **your** experiment code. The study now contains:
- `CLAUDE.md`, 10 `/research-*` skills and 4 roles;
- the pinned PaperOrchestra skills in `.claude/skills/`;
- NanoResearch reference files;
- `researchorchestra.yaml`;
- the empty layout: `research/ src/ configs/ data/ experiments/ results/ evidence/ manuscript/ reviews/`.

Committing the study in git lets every run record its exact commit, or the patch of uncommitted
changes.

### 1.2 Configure budget and services — 🖥️ Terminal + 👤 You decide
Edit `researchorchestra.yaml`:
```yaml
budget:
  device: cpu                      # gpu requires allow_gpu: true
  allow_gpu: false
  max_seeds_per_condition: 3
  max_run_timeout_seconds: 300
  paid_services: [paperbanana]     # every paid/LLM-backed service an agent may call; [] = none
manuscript:
  figure_backend: paperbanana      # default matplotlib; paperbanana needs it listed in paid_services
  paperbanana_python: ~/tools/PaperBanana/.venv/bin/python
  venue: null                      # or {name, template, guidelines, anonymize, files} for a real venue
profile_settings: { ... }          # vision-attention: identities, coordinate system, fixation units
```
Record the budget as your decision. `ro run` refuses to execute while the file differs from the
last accepted budget:
```bash
ro decide budget --by "Your Name" --rationale "CPU pilot; PaperBanana approved for diagrams"
ro doctor     # with figure_backend: paperbanana it checks the approval, PaperBanana's own
              # --check-backend, that its modules import, that each model has a provider key
              # (names only) and that the reference diagrams are present
```

---

## 2. Research question
👤 **You decide** · 🖥️ Terminal
```bash
ro question add --text "Do JEPA visual features improve scanpath prediction over pixel features?" \
  --motivation "..." --scope "free-viewing, static images" --contribution "..."
```
→ `research/questions/q-001.yaml`

---

> **Keep token use low (lessons from the live run).** Use one Claude Code session per step, or run
> `/clear` between steps: every step reads its own packet, so earlier context is not needed. Add a
> sentence after the command that limits the scope. NanoResearch's defaults are large: ideation asks
> for 15–30 papers and full reads of 10–15; planning asks for 2–4 baselines and at least 3 ablations.
> Prompts used in the live run (temperature scaling on scikit-learn digits):
> - `/research-task T-0001 Keep this lean: 5 search queries, about 15 papers, WebFetch at most 5,
>   3 hypotheses; select the hypothesis that directly tests the study question.`
> - `/research-task T-0002 Keep this lean and within the study scope: <dataset>, <baseline>,
>   <method>, <metrics>, <seeds>; at most 1 ablation; no extra SOTA baselines. Avoid web searches.`
> - `/research-write ms-0001 Follow packet T-0008 (short-report, about 4 pages): at most 8 references,
>   each verified via Semantic Scholar; reuse the snapshot figure; 1 refinement iteration.`

## 3. Ideation & literature (NanoResearch)

### 3.1 Prepare the ideation packet — 🖥️ Terminal
```bash
ro nanoresearch prepare ideation --workspace ~/nanoresearch/gaze-jepa
```
This creates the workspace folder and `T-0001`. The topic defaults to `q-001` (override with
`--topic`). The packet points Claude at the **pinned** NanoResearch `ideation.md` with three
adaptations: this workspace, no SLURM, and no `~/.nanoresearch` discovery.

### 3.2 Run it — 🤖 Claude Code (new session)
```bash
set -a; source ~/.config/researchorchestra/secrets.env; set +a
cd ~/studies/gaze-jepa && claude
```
In Claude Code:
```text
/research-status
/research-task T-0001
```
Claude searches the literature, writes `papers/ideation_output.json` (papers, gaps, hypotheses) in
the NanoResearch workspace and finishes with `ro task complete T-0001`.

### 3.3 Planning blueprint (optional but recommended)
🖥️ `ro nanoresearch prepare planning --workspace ~/nanoresearch/gaze-jepa` → `T-0002`
🤖 same session: `/research-task T-0002` → `plans/experiment_blueprint.json`

### 3.4 Import into the study — 🖥️ Terminal
```bash
ro nanoresearch inspect ~/nanoresearch/gaze-jepa      # read-only compatibility report
ro nanoresearch import  ~/nanoresearch/gaze-jepa      # byte-identical copies + normalized records
```
You get hypotheses `h-…` and the blueprint as `exp-001` with status `needs_definition`: a plan
with no runnable command yet. ResearchOrchestra never executes imported definitions.

> **Without NanoResearch:** skip step 3. `/research-plan q-001` (step 4) does the literature-backed
> planning directly.

---

## 4. Plan & protocol
🖥️ `ro task prepare plan q-001` → `T-0003`
🤖 same session:
```text
/research-plan q-001
```
If a NanoResearch plan was imported for this question (step 3.4), the packet builds on it. Claude
translates `exp-001` into a runnable definition and keeps its hypothesis, with no new hypotheses and no
second planning pass. The definition records `origin.derived_from: exp-001`, after which `ro status`
stops asking about the imported plan. Without an imported plan, Claude:
1. reuses or adds hypotheses (`ro hypothesis add --question q-001 --statement ... --prediction ...`);
2. writes `research/protocols/<id>-v1.md`: protected test split, model-selection split, grouping
   keys such as `subject_id`, metrics with units and unit of analysis, seeds;
3. drafts `experiments/_drafts/q-001-definition.yaml`;
4. runs `ro experiment add …` → **`exp-002`**, then `ro task complete T-0003`.

Register the data, by path and hash, without copying it — 🖥️ Terminal:
```bash
ro data register gaze-v1 --file /data/gaze/fixations.parquet --split-manifest data/splits_v1.json \
   --nature real_world --description "Free-viewing fixations ..." --split-size train=40 --split-size test=10
```
If the split manifest lists group ids per split (`{"groups": {"train": {"subject_id": [...]}, ...}}`),
any subject leaking across splits blocks execution.

👤 **Read the protocol now.** Once the first run starts it is frozen. Later changes need
`ro decide protocol exp-002 --by ... --rationale ...`.

---

## 5. Implementation
🖥️ `ro task prepare implement exp-002` → `T-0004`
🤖 same session:
```text
/research-implement exp-002
```
Claude writes `src/` and `configs/`. The entry point reads `--config` (the resolved config:
base + condition overrides + seed) and writes `$RO_OUTPUT_DIR/metrics.json`; see
[pytorch-integration.md](pytorch-integration.md). Check — 🖥️ Terminal:
```bash
ro experiment validate exp-002     # code present, protocol, dataset hashes, budget, secrets, splits
```
The packet requires the entry point named in the definition's command (e.g. `src/run.py`) and its
config, both written in the study. NanoResearch's coding phase is only layout guidance: no files go into
the NanoResearch workspace and no `run_all.sh` or SLURM scripts are written. Until the code exists,
`ro run` is refused and `ro status` points to `/research-implement`.

---

## 6. Execution
🖥️ **Terminal** (use `tmux`/`screen` for long runs):
```bash
ro run exp-002                    # sequential, bounded, recorded; completed runs are skipped
ro status                         # done / stale / failed / pending per experiment
ro attempt list exp-002           # failures keep their logs: results/exp-002/<run>/<attempt>/stderr.log
```
- **Failed run:** fix the code (Claude: `/research-experiment exp-002`) and run `ro run exp-002`
  again. Only missing, failed or stale runs execute, and retries are linked by `retry_of`.
- **Interrupted session or machine:** `ro resume`. The recorded PID, start time and boot id decide
  whether a run is still alive; nothing completed is re-run.
- **Bad run you must drop:** `ro attempt exclude exp-002 <attempt-id> --reason "..." --by "Your Name"`.
  It stays in history and leaves the summaries.

---

## 7. Evidence snapshot & analysis
🖥️ Terminal
```bash
ro validate exp-002                                       # artifact validation only
ro evidence freeze exp-002 --limitation "One lab, 50 participants."   # → ev-0001 (read-only, hashed)
ro task prepare analyze ev-0001                           # → T-0005
```
🤖 same session: `/research-analyze ev-0001` → `research/analysis/ev-0001/analysis.md`. Measurements
and interpretations are kept separate. `ro task complete` rejects any number that is not a
recorded snapshot value.

The snapshot describes the SD across seeds according to the split design. A split manifest with one
split per seed (top-level `seeds: {"0": {"train": [...], ...}, ...}`) is described as split-to-split
variability; a definition with a single `split_policy.seed` is described as optimization variability
on one fixed split. Snapshots are read-only: to correct a limitation, freeze again. The new snapshot
supersedes the old one, and `ro status` shows which is current.

👤 **You decide** the scientific review. It is a judgment, kept separate from artifact validation:
```bash
ro evidence review ev-0001 --verdict accepted --reviewer "Your Name" --kind human \
   --rationale "Protocol followed; subject-level unit of analysis appropriate."
```

---

## 8. Manuscript (PaperOrchestra)

### 8.1 Export — 🖥️ Terminal
```bash
ro manuscript export --snapshot ev-0001      # → ms-0001 + writing packet T-0006
```
The export runs PaperOrchestra's own `init_workspace.py` and validators, builds `idea.md`,
`experimental_log.md`, `template.tex`, `conference_guidelines.md` and `figures/` from the snapshot,
and writes a sidecar (`manuscript/ms-0001/ro/`) that maps every number back to its raw file. With
no venue configured, you get a clearly labeled internal draft. Nothing is invented: no venue, no
deadline, no authors.

The writing packet states which external services the budget allows. If you change the budget or
`figure_backend` after exporting (and record it with `ro decide budget`), prepare the packet again:
```bash
ro manuscript handoff ms-0001    # new packet T-0007; T-0006 is marked superseded and must not be executed
```
An unchanged packet is reused as is.

### 8.2 Write — 🤖 Claude Code (**new session** recommended)
The writing pipeline is long and context-heavy, so start a fresh session with your keys loaded:
```bash
set -a; source ~/.config/researchorchestra/secrets.env; set +a
cd ~/studies/gaze-jepa && claude
```
```text
/research-write ms-0001
```
Claude follows the **pinned** `.claude/skills/paper-orchestra/SKILL.md`:

| Step | What happens | Service used |
| --- | --- | --- |
| outline | `outline.json` from the four inputs | — |
| plotting ∥ literature | data figures reuse snapshot figures; diagrams via PaperBanana **if approved** (`paperbanana_render.py --task diagram`), else matplotlib; candidates found by web search, each citation verified | Semantic Scholar (+ Crossref/OpenAlex), optional search backends **if approved** |
| section writing | `drafts/paper.tex`; claims annotated `% ro-claim: C001` and registered in `ro/claims.yaml` | — |
| refinement | simulated review, accept/revert halt rules | — |
| compile | `latexmk -pdf` → `final/paper.pdf` | — |

It ends with `ro task complete T-0006`, which fails if anything under `inputs/`, `evidence/` or
`results/` changed.

---

## 9. Claim audit & sign-off
🖥️ Terminal
```bash
ro audit claims ms-0001        # per claim: consistent / unsupported / needs_review / cannot_verify
```
👤 **You decide**, for each headline claim. Only claims marked `headline: true` in
`manuscript/ms-0001/ro/claims.yaml` are required for release (R8). Reviewing the others is good practice:
```bash
ro claims review ms-0001 C001 --verdict supported --reviewer "Your Name" --kind human \
   --rationale "Direction and magnitude match exp-002; synthetic caveat not applicable."
ro audit release ms-0001       # R1–R13, each reported separately
```
**Paper ready** means `ro audit release` reports `release_ready`, plus your own reading of
`manuscript/ms-0001/workspace/final/paper.pdf`. For a venue, configure `manuscript.venue` (template
and guidelines are copied verbatim; the style files listed under `files` are copied into
`inputs/venue/`), then export again: this creates a new `ms-0002` and keeps `ms-0001`.

---

## 10. Review & next iteration
🖥️ `ro task prepare review-manuscript ms-0001` → `T-0007`
🤖 **new session**, for a separate review pass (same model family, so it is a separate pass, not a
guaranteed independent opinion):
```text
/research-review ms-0001
```
🖥️ Import the findings and turn one into a typed proposal. Claude can draft the YAML from a
finding, using the fields in `docs/examples/experiment_proposal.yaml`:
```bash
ro review import reviews/incoming/review-manuscript-ms-0001.yaml \
   --pass "manuscript review pass 1" --reviewer "manuscript-reviewer role" --kind agent --manuscript ms-0001
ro proposal create reviews/incoming/P-new.yaml      # proposed; nothing runs
```
👤 **You decide:**
```bash
ro proposal decide P-001 --accept --by "Your Name" --role researcher --rationale "..."   # → exp-003 (defined, not run)
```
Then **loop**: step 5 (implement, if needed) → step 6 `ro run exp-003` → step 7
`ro evidence freeze exp-002 exp-003` creates `ev-0002`, which supersedes `ev-0001` → step 8 export
creates `ms-0002`, which supersedes `ms-0001`. Old versions stay on disk and inspectable; `ro status`
shows which manuscript uses which snapshot and whether it is current.

---

## Session map
| Phase | Where | Why |
| --- | --- | --- |
| setup, init, budget, data registration, runs, freezing, export, audits | 🖥️ Terminal | deterministic; long runs belong in `tmux`, not in a chat |
| ideation → plan → implement → analyze | 🤖 Claude session A (research) | continuity of reasoning across planning steps |
| writing | 🤖 Claude session B (new, keys loaded) | the PaperOrchestra pipeline needs a large fresh context |
| review pass | 🤖 Claude session C (new) | separates reviewer reasoning from the author's context |
| reviews, decisions, release | 👤 You | recorded judgments with reviewer and rationale |

Start every Claude session **inside the study folder**, so its `CLAUDE.md` and skills load. Begin
with `/research-status`. Personal skills in `~/.claude/skills` with PaperOrchestra names can shadow
project skills; packets therefore name the pinned files by explicit path, and `ro doctor` warns
about the conflict.

## Cheat sheet
| Goal | Command |
| --- | --- |
| what next? | `ro status` · `ro resume` · `/research-status` |
| run any packet | `/research-task T-…` then `ro task complete T-…` |
| show / cancel a packet | `ro task show T-…` · `ro task cancel T-… --reason "..."` |
| integrations | `ro doctor` · `ro upstream status` · `ro integrations install --upgrade` |
| change budget or protocol | edit, then `ro decide budget …` / `ro decide protocol exp-… …` |
| export schemas | `ro schemas export docs/schemas` |

See also: [troubleshooting](troubleshooting.md) · [evidence → manuscript](evidence-to-manuscript.md) ·
[resume & corrections](resume-and-corrections.md) · [import NanoResearch](import-nanoresearch.md).

<p align="right"><a href="#top">🔝 Back to top</a></p>
