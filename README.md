# ResearchOrchestra

ResearchOrchestra connects two upstream tools in one local, provenance-tracked research workflow:

- [NanoResearch](https://github.com/OpenRaiser/NanoResearch) for research planning, implementation,
  experiments and analysis;
- [PaperOrchestra (Claude-compatible, Ar9av)](https://github.com/Ar9av/PaperOrchestra) for manuscript
  preparation and refinement.

**Claude Code is the reasoning runtime.** ResearchOrchestra is the deterministic layer around it. It
owns study state, execution records, hashes, immutable evidence snapshots, validated handoffs to
PaperOrchestra, claim audits and release conditions. Agent-operated stages are expressed as task
packets that the host Claude Code session executes. Python validates and records what comes back.
It never claims that an LLM stage ran. No separate model API, LLM SDK or nested Claude process is
needed.

```
question ─► hypothesis ─► protocol + ExperimentDefinition ─► code (agent) ─► ro run (bounded local executor)
   ─► normalized MetricRecords ─► ro evidence freeze (immutable snapshot, tables, figures, limitations)
   ─► ro manuscript export (PaperOrchestra inputs + provenance sidecar; upstream validators)
   ─► writing task packet ─► Claude runs the pinned PaperOrchestra skill ─► ro task complete
   ─► ro audit claims / ro audit release ─► review findings ─► typed proposal ─► recorded decision
```

## Install (Linux / WSL)

```bash
git clone <this repository> ResearchOrchestra && cd ResearchOrchestra
uv sync                    # Python 3.11+ (3.12 used for development); locked by uv.lock
uv sync --extra demo       # optional: numpy + matplotlib for the demo and figure rendering
uv sync --extra demo --extra paperorchestra   # + PaperOrchestra helper deps (jsonschema, python-Levenshtein)
uv run ro upstream sync    # clones NanoResearch and PaperOrchestra into ./upstream at the locked commits
uv run ro doctor
```

`ro` and `researchorchestra` are the same CLI. Every command accepts `--json`, and failed mandatory
checks exit non-zero (2 validation, 3 policy, 4 incompatible upstream shape, 5 upstream unavailable).
Native Windows is not supported (POSIX locks, process groups and `/proc` process identity); use WSL.
LaTeX (`latexmk`) is only needed to compile PDFs.

## Quickstart: the CPU demonstration

```bash
uv run ro demo run ./demo-study        # ~10 s on CPU; prints each step and 23 artifact checks
uv run ro -C demo-study status
```

The demo initializes a study and installs its Claude instructions. It records a question,
hypothesis, protocol, dataset and experiment definition, then runs a NumPy linear-regression
baseline and a weight-decay variant (3 seeds each, protected test split). It freezes a snapshot,
exports a PaperOrchestra workspace that passes the pinned `validate_inputs.py`, renders tables and a
figure from recorded values, and prepares the writing handoff (`awaiting_agent`). It then turns a
scripted finding into an unexecuted proposal, and shows that resume and repeated export redo
nothing. **The data are synthetic; the results are not evidence about human attention or any real
dataset.**

To execute the writing handoff, open Claude Code in `demo-study/` and ask it to complete the awaiting
task (`/research-write ms-0001`). Then run `ro task complete T-0001`, `ro audit claims ms-0001` and
`ro audit release ms-0001`.

## Start a new study

```bash
uv run ro init ~/studies/my-gaze-study --profile vision-attention
cd ~/studies/my-gaze-study && claude    # then: /research-status, /research-init, /research-plan ...
```

See [docs/walkthrough-new-study.md](docs/walkthrough-new-study.md). To bring in an existing
NanoResearch workspace, see [docs/import-nanoresearch.md](docs/import-nanoresearch.md).

## Documentation

| Topic | File |
| --- | --- |
| Architecture and ownership | [docs/architecture.md](docs/architecture.md) |
| New-project walkthrough | [docs/walkthrough-new-study.md](docs/walkthrough-new-study.md) |
| Importing a NanoResearch workspace | [docs/import-nanoresearch.md](docs/import-nanoresearch.md) |
| Upstream compatibility matrix (pinned revisions, entry points, mappings, limits) | [docs/upstream-compatibility.md](docs/upstream-compatibility.md) |
| Data contracts (+ JSON Schemas in `docs/schemas/`, examples in `docs/examples/`) | [docs/data-contracts.md](docs/data-contracts.md) |
| Evidence → manuscript mapping, claims and release | [docs/evidence-to-manuscript.md](docs/evidence-to-manuscript.md) |
| Resume, invalidation and corrections | [docs/resume-and-corrections.md](docs/resume-and-corrections.md) |
| Connecting existing PyTorch code; optional integrations | [docs/pytorch-integration.md](docs/pytorch-integration.md) |
| Scientific limitations of the tooling | [docs/scientific-limitations.md](docs/scientific-limitations.md) |
| Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Vision/attention profile example | [examples/vision-attention/](examples/vision-attention/) |
| Build status, validation results, blockers | [BUILD_STATUS.md](BUILD_STATUS.md) |

## Testing

```bash
./scripts/ci.sh                              # lint + all deterministic test groups
uv run pytest -m "not upstream and not adapter and not acceptance"   # level 1: offline core tests
uv run pytest -m "upstream or adapter"       # level 2: pinned upstream scripts + constructed schema fixtures
uv run pytest -m acceptance                  # CPU demonstration acceptance test
```

No test needs a model API, paid service, GPU, private data or network access. Upstream tests run
the locally checked-out pinned scripts.

## Licenses and attribution

ResearchOrchestra is MIT-licensed (see [LICENSE](LICENSE)). NanoResearch (© 2026 NanoResearch
Contributors) and PaperOrchestra (© 2026 ar9av) are separate MIT-licensed projects. Their checkouts
keep their own licenses and histories. Studies receive copies of the upstream LICENSE files next
to the vendored files (`.researchorchestra/vendor/<name>/LICENSE`). This repository's license does
not replace theirs. PaperOrchestra implements Song et al., *PaperOrchestra: A Multi-Agent Framework
for Automated AI Research Paper Writing* (arXiv:2604.05018).
