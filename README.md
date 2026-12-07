<a id="top"></a>

<div align="center">

<img src="docs/assets/logo.svg" alt="ResearchOrchestra" width="760">

<p>
  <img src="https://img.shields.io/badge/Python-3.11%2B-4ecdc4?style=for-the-badge&logo=python&logoColor=white&labelColor=1a1a2e" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/License-MIT-16A34A?style=for-the-badge&labelColor=1a1a2e" alt="MIT">
  <img src="https://img.shields.io/badge/Runtime-Claude_Code-7C3AED?style=for-the-badge&labelColor=1a1a2e" alt="Claude Code">
  <img src="https://img.shields.io/badge/Execution-Local_·_bounded-0EA5E9?style=for-the-badge&labelColor=1a1a2e" alt="Local bounded execution">
</p>
<p>
  <img src="https://img.shields.io/badge/NanoResearch-pinned_584fd06-22c55e?style=for-the-badge&labelColor=1a1a2e" alt="NanoResearch pinned">
  <img src="https://img.shields.io/badge/PaperOrchestra-pinned_bd37acd-ec4899?style=for-the-badge&labelColor=1a1a2e" alt="PaperOrchestra pinned">
  <img src="https://img.shields.io/badge/Tests-offline_·_no_API_keys-f59e0b?style=for-the-badge&labelColor=1a1a2e" alt="Offline tests">
</p>

**Iterative, provenance-tracked research with Claude Code.**<br>
[NanoResearch](https://github.com/OpenRaiser/NanoResearch) plans, implements and analyses ·
[PaperOrchestra](https://github.com/Ar9av/PaperOrchestra) writes ·
ResearchOrchestra keeps every number traceable in between.

[🎓 Tutorial](docs/tutorial.md) · [📦 Quick start](#quick-start) · [🔁 Research loop](#loop) ·
[🏗️ Architecture](#architecture) · [📚 Docs](#documentation)

</div>

---

## 📖 Table of Contents
- [🔁 The research loop](#loop)
- [⚡ CLI demo](#cli-demo)
- [📊 Real output showcase](#showcase)
- [✨ Key features](#features)
- [🆚 What ResearchOrchestra adds](#adds)
- [🏗️ Architecture](#architecture)
- [📦 Quick start](#quick-start)
- [🎓 Tutorial: idea → paper](#tutorial)
- [🧭 Command map](#commands)
- [🧪 Verification](#verification)
- [📚 Documentation](#documentation)
- [🗺️ Roadmap](#roadmap)
- [⚖️ Limitations](#limitations)
- [🙏 Acknowledgements & licenses](#acknowledgements)

---

<a id="loop"></a>

## 🔁 The research loop

<div align="center">
  <img src="docs/assets/research-loop.svg" alt="The iterative research loop" width="100%">
</div>

Three actors share the loop, and each step is labeled with who acts:

| Actor | Role | How it works |
| --- | --- | --- |
| 🤖 **Claude Code** | the reasoning runtime: literature, hypotheses, code, analysis, writing, review | follows a **task packet** and loads the pinned NanoResearch or PaperOrchestra instructions by path |
| 🖥️ **`ro`** | deterministic CLI | executes experiments under a budget, records provenance, freezes **immutable evidence snapshots**, exports validated PaperOrchestra inputs, audits claims |
| 👤 **You** | protected decisions | scientific reviews, protocol and budget changes, which proposal becomes the next experiment |

Each turn of the loop produces new versions, such as `ev-0002` superseding `ev-0001` and `ms-0002`
superseding `ms-0001`. Nothing is overwritten.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="cli-demo"></a>

## ⚡ CLI demo

<table>
<tr>
<th><p align="center">🖥️ One command: the full CPU vertical slice</p></th>
<th><p align="center">🧭 Study status after the live PaperOrchestra handoff</p></th>
</tr>
<tr>
<td><img src="docs/assets/term-demo.svg" alt="ro demo run" width="100%"></td>
<td><img src="docs/assets/term-status.svg" alt="ro status" width="100%"></td>
</tr>
</table>
<sub><i>Real outputs. <code>ro demo run</code> initializes a study, runs a NumPy baseline and a weight-decay variant (3 seeds each, protected test split), freezes evidence, exports a PaperOrchestra workspace that passes its pinned validators, and shows that resume and repeated export redo nothing. The data are synthetic: the demo validates the workflow, not any claim about real data.</i></sub>

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="showcase"></a>

## 📊 Real output showcase

<div align="center">
  <img src="docs/assets/paper-preview.png" alt="Internal draft written by the live PaperOrchestra handoff" width="100%">
  <p><sub><i>The first pages of the internal draft that a Claude Code session wrote by executing the prepared
  PaperOrchestra handoff for the demo study. Every number comes from the frozen snapshot. Five references
  were verified through Semantic Scholar. Classic papers that could not be verified are left as explicit
  TODO markers, never cited. 12 of 12 registered claims audit as consistent, and the release gate still
  waits for your recorded reviews.</i></sub></p>
</div>

<div align="center">
  <img src="docs/assets/evidence-trace.svg" alt="Every number is traceable" width="100%">
</div>

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="features"></a>

## ✨ Key features

<table>
<tr>
<td width="50%" valign="top">

**🧾 Provenance by construction**
- Every run records: exact argv and cwd, code commit or dirty patch, resolved config, seed,
  data and split hashes, allow-listed environment, device, logs and output hashes.
- Success means exit 0 **and** an output contract (metrics present, finite, right split).

**🧊 Immutable evidence snapshots**
- Tables (raw CSV plus rounded MD/TeX), figures with their scripts, limitations, a hash manifest.
- A per-cell map back to raw run outputs.
- Idempotent, read-only, versioned with `supersedes`.

**♻️ Staleness, not silent reuse**
- Changing code, config, protocol, data split or integration revision marks only the dependent
  runs, snapshots and manuscripts stale, with reasons.

</td>
<td width="50%" valign="top">

**🤝 Honest Claude handoffs**
- Task packets list inputs (hashed), pinned instructions, expected outputs, constraints and checks.
- A stage is `awaiting_agent` until `ro task complete` validates it. Nothing is marked done by
  assumption.

**📝 PaperOrchestra-ready exports**
- The real upstream `init_workspace.py`, plus `validate_inputs`, `log_provenance --strict` and
  strict log checks.
- Internal-draft defaults that never invent venues, deadlines or authors. A configured venue brings
  its template, guidelines and style files, and the double-blind rule.

**🔍 Claim audit & release gate**
- Per-claim checks: source existence, numeric agreement, citation identity, semantic review.
- 13 independent release conditions. An unsupported headline claim can never be averaged away.
- Findings, questions and hypotheses change status only through `ro`, with who, why and the full
  history.

</td>
</tr>
</table>

Also included:
- recorded decisions for budget and protected-protocol changes;
- grouping-constraint checks (no subject across splits);
- a NanoResearch importer for both workspace dialects, with explicit provenance gaps;
- a vision/attention profile;
- PID + start-time reconciliation on resume.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="adds"></a>

## 🆚 What ResearchOrchestra adds

| | Upstream alone | With ResearchOrchestra |
| --- | --- | --- |
| Experiment execution | NanoResearch's agent path defaults to SLURM jobs with 30-day limits and installs on demand | bounded local executor (timeouts, process-group cleanup, budget); every attempt recorded |
| Numbers in the paper | PaperOrchestra writes from whatever `experimental_log.md` contains | the log is generated from a frozen snapshot; each cell maps to a recorded value and raw artifact |
| Changed code or data | earlier results remain on disk without an obvious status | fingerprints flag exactly which runs, snapshots and manuscripts are stale |
| Agent stages | the agent updates the manifest itself | `awaiting_agent` until outputs and read-only inputs are validated |
| Claim checking | heuristic gates and a coverage percentage (retained) | per-claim deterministic outcomes plus recorded semantic judgments; release conditions R1–R13 |
| Human decisions | implicit | protocol, budget, scientific review and proposal acceptance are recorded with who and why |

ResearchOrchestra reuses both upstreams at pinned commits, without forking them: complete skill
trees are installed per study, with their licenses.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="architecture"></a>

## 🏗️ Architecture

<div align="center">
  <img src="docs/assets/architecture.svg" alt="Architecture and ownership" width="100%">
</div>

Details: [docs/architecture.md](docs/architecture.md) ·
[upstream compatibility matrix](docs/upstream-compatibility.md) ·
[data contracts](docs/data-contracts.md).

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="quick-start"></a>

## 📦 Quick start

### Step 1: Install (Linux / WSL)
```bash
git clone https://github.com/Adrikinart/ResearchOrchestra.git && cd ResearchOrchestra
uv sync --extra demo --extra paperorchestra   # locked environment (uv.lock)
uv run ro upstream sync                       # NanoResearch + PaperOrchestra at the pinned commits
uv run ro doctor
```

### Step 2: See a full loop in 10 seconds
```bash
uv run ro demo run ./demo-study     # 9 steps, 23 artifact checks, CPU only
uv run ro -C demo-study status
```

### Step 3: Start your own study
```bash
uv run ro init ~/studies/my-study --profile vision-attention --python /path/to/your/env/bin/python
cd ~/studies/my-study && claude     # then: /research-status
```
Optional services are configured in the [tutorial](docs/tutorial.md#keys):
Semantic Scholar API key, Crossref/OpenAlex contact e-mail, PaperBanana diagrams, and paid search
backends.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="tutorial"></a>

## 🎓 Tutorial: idea → paper

The **[step-by-step tutorial](docs/tutorial.md)** says, for every step, whether to use the
🖥️ terminal, a 🤖 Claude Code session (and when to start a new one), or a 👤 recorded decision.

| # | Step | Where | Command |
| --- | --- | --- | --- |
| 0 | install, keys (Semantic Scholar, PaperBanana…) | 🖥️ | `uv sync …` · `ro upstream sync` · `source secrets.env` |
| 1 | create the study, approve the budget | 🖥️ 👤 | `ro init …` · `ro decide budget …` |
| 2 | research question | 👤 🖥️ | `ro question add …` |
| 3 | ideation & literature (NanoResearch) | 🖥️ → 🤖 | `ro nanoresearch prepare ideation …` → `/research-task T-0001` |
| 4 | plan & protocol | 🤖 | `/research-plan q-001` · `ro data register …` |
| 5 | implementation | 🤖 | `/research-implement exp-002` |
| 6 | execution | 🖥️ | `ro run exp-002` · `ro resume` |
| 7 | evidence & analysis | 🖥️ 🤖 👤 | `ro evidence freeze …` · `/research-analyze ev-0001` · `ro evidence review …` |
| 8 | manuscript (PaperOrchestra) | 🖥️ → 🤖 new session | `ro manuscript export …` → `/research-write ms-0001` |
| 9 | claim audit & sign-off | 🖥️ 👤 | `ro audit claims …` · `ro claims review …` · `ro audit release …` |
| 10 | review → proposal → next loop | 🤖 new session · 👤 | `/research-review ms-0001` · `ro proposal decide …` |

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="commands"></a>

## 🧭 Command map

| Area | Commands |
| --- | --- |
| setup | `init` · `doctor` · `upstream {status,sync,update}` · `integrations install` · `decide {budget,protocol}` |
| research records | `question add` · `hypothesis add` · `experiment {add,validate,list}` · `data register` |
| execution | `run` · `attempt {list,exclude}` · `validate` · `status` · `resume` |
| evidence | `evidence {freeze,verify,list,review}` |
| manuscripts | `manuscript {export,handoff,list,status}` · `audit {claims,release}` · `claims review` |
| agent work | `task {prepare,list,show,complete,cancel}` · `nanoresearch {inspect,import,prepare}` |
| feedback | `review {import,list}` · `proposal {create,list,decide}` |
| misc | `schemas export` · `demo {run,check}` · `--json` on every command |

Claude Code skills in every study: `/research-init` `/research-plan` `/research-implement`
`/research-experiment` `/research-analyze` `/research-export` `/research-write` `/research-review`
`/research-status` `/research-task`. Roles: `orchestrator`, `experiment-engineer`,
`methodology-reviewer`, `manuscript-reviewer`.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="verification"></a>

## 🧪 Verification

```bash
./scripts/ci.sh                                                     # lint + all groups below
uv run pytest -m "not upstream and not adapter and not acceptance"  # level 1: offline core
uv run pytest -m "upstream or adapter"                              # level 2: pinned upstream scripts + constructed fixtures
uv run pytest -m acceptance                                         # CPU demonstration
```
No test needs a model API, paid service, GPU, private data or network access.

**Live end-to-end run (level 3).** A small real-data CPU study (temperature scaling on
scikit-learn digits) went from question to a `release_ready` internal draft with real Claude Code
sessions. The sequence:
1. NanoResearch ideation and planning, then the import;
2. a runnable definition, code, 6 runs, an evidence snapshot and its analysis;
3. a PaperOrchestra draft: 5 pages, 7 references (all verified), 23/23 claims consistent with the
   evidence;
4. the researcher's sign-offs, after which all 13 release conditions pass.

The run exposed 10 integration issues, all fixed with tests. Imports of workspaces produced by
NanoResearch's Python CLI are still verified against constructed fixtures only. See
[BUILD_STATUS.md](BUILD_STATUS.md).

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="documentation"></a>

## 📚 Documentation

| Topic | File |
| --- | --- |
| 🎓 Step-by-step tutorial (idea → paper) | [docs/tutorial.md](docs/tutorial.md) |
| 🏗️ Architecture and ownership | [docs/architecture.md](docs/architecture.md) |
| 🚶 Short new-study walkthrough | [docs/walkthrough-new-study.md](docs/walkthrough-new-study.md) |
| 📥 Importing a NanoResearch workspace | [docs/import-nanoresearch.md](docs/import-nanoresearch.md) |
| 📌 Upstream compatibility (pins, entry points, mappings) | [docs/upstream-compatibility.md](docs/upstream-compatibility.md) |
| 🧾 Data contracts (+ [schemas](docs/schemas/), [examples](docs/examples/)) | [docs/data-contracts.md](docs/data-contracts.md) |
| 📝 Evidence → manuscript, claims and release | [docs/evidence-to-manuscript.md](docs/evidence-to-manuscript.md) |
| ♻️ Resume, invalidation and corrections | [docs/resume-and-corrections.md](docs/resume-and-corrections.md) |
| 🔥 Connecting PyTorch code; optional integrations | [docs/pytorch-integration.md](docs/pytorch-integration.md) |
| 👁️ Vision/attention profile example | [examples/vision-attention/](examples/vision-attention/) |
| ⚖️ Scientific limitations | [docs/scientific-limitations.md](docs/scientific-limitations.md) |
| 🛠️ Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |
| 📋 Build status and blockers | [BUILD_STATUS.md](BUILD_STATUS.md) |

The diagrams are generated by `scripts/make_diagrams.py`; the terminal images are rendered from real
captured output by `scripts/make_terminal_shots.py`.

<p align="right"><a href="#top">🔝 Back to top</a></p>

<a id="roadmap"></a>

## 🗺️ Roadmap

None of these is implemented yet; they are listed so that nobody mistakes them for features.

**Next (to do)**
- [ ] **Iterative, researcher-in-the-loop ideation (`ro idea`).** NanoResearch iterates only on its
      own (search-coverage rounds; a one-time `evo` profile). It never asks the researcher anything.
      Planned loop:
      - `ro idea new` writes `research/ideas/idea-v1.md` and a `context.md` with the fields of
        NanoResearch's `evo` profile: direction, method and risk preferences, GPU/time budget, venue.
      - `ro idea review` prepares a round. Each round follows NanoResearch's pinned ideation search
        procedure, capped per round. It covers papers **and datasets** (licence, size, fit), and returns a
        sharpened idea, challenges, and **questions for the researcher**.
      - `ro idea check` verifies every paper and dataset link (Semantic Scholar, doi.org, arXiv) and
        flags anything unverifiable.
      - The researcher answers the questions. Claude drafts the next version from those answers, and
        the researcher approves it. Each round sees the full history and states which challenges are
        resolved.
      - `ro idea accept` records the final idea as `q-001`, linked to every version. It fills
        `research/literature/` with the verified references and passes them to NanoResearch ideation.
- [ ] A paired-difference table in snapshots: per-seed treatment − baseline, and the mean and SD of
      the differences.
- [ ] A claim review sheet with batch sign-off (`ro claims review --from-file`).

**Later**
- [ ] SLURM/cluster execution backend (`execution.cluster` is reserved). Today, run `ro run` inside
      an `srun` allocation.
- [ ] Optional MLflow/W&B, Hydra/Lightning, DVC and Optuna bridges.
- [ ] A validated import of workspaces written by NanoResearch's **Python CLI**. The Claude Code
      command format was imported live.
- [ ] Headless (non-interactive) agent execution of task packets.
- [ ] PaperBanana method diagrams, tested end to end (needs a paid-tier provider key).

<a id="limitations"></a>

## ⚖️ Limitations

- `release_ready` means that recorded files and configured conditions are consistent. It says
  nothing about scientific validity or publication readiness; those remain your recorded judgments.
- Claim checks cover annotated lines, abstract numbers and table values. They do not determine
  the truth of arbitrary prose.
- Native Windows is unsupported (POSIX locks, process groups, `/proc` identity); use WSL.

More in [docs/scientific-limitations.md](docs/scientific-limitations.md).

<a id="acknowledgements"></a>

## 🙏 Acknowledgements & licenses

- **[NanoResearch](https://github.com/OpenRaiser/NanoResearch)** (MIT, © 2026 NanoResearch
  Contributors): research pipeline conventions and command procedures.
- **[PaperOrchestra](https://github.com/Ar9av/PaperOrchestra)** (MIT, © 2026 ar9av): the
  Claude-compatible implementation of Song et al., *PaperOrchestra: A Multi-Agent Framework for
  Automated AI Research Paper Writing* (arXiv:2604.05018).
- **[PaperBanana](https://github.com/dwzhu-pku/PaperBanana)**: optional diagram backend used through
  PaperOrchestra's plotting skill. **[Semantic Scholar](https://www.semanticscholar.org/product/api)**,
  Crossref and OpenAlex provide citation verification.

ResearchOrchestra is MIT-licensed ([LICENSE](LICENSE)). Upstream projects keep their own licenses.
Their checkouts live in `./upstream`, and studies receive the upstream LICENSE files next to the
vendored skills.

<p align="right"><a href="#top">🔝 Back to top</a></p>
