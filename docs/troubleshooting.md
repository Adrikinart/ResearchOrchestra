# Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `UpstreamUnavailableError: PaperOrchestra checkout is not verified` on `ro init` | `./upstream` missing or not at the locked commit | `uv run ro upstream sync`; behind a proxy, clone manually into `$RO_UPSTREAM_DIR/<NanoResearch|PaperOrchestra>` and run `ro upstream sync` (it only checks out the locked commit) |
| `ro doctor` warns "personal skills with PaperOrchestra names" | `~/.claude/skills/paper-orchestra` etc. exist (possibly another revision); personal skills can shadow project skills | Expected; packets name the pinned project-local SKILL.md by path. Remove the global symlinks if you want only project-local copies |
| `PolicyViolation: ... differs from the last accepted budget` | `researchorchestra.yaml` budget edited | `ro decide budget --by <researcher> --rationale "..."` |
| `PolicyViolation: protected evaluation protocol ... changed` | protocol doc / split policy / metric definitions / dataset id changed after runs | `ro decide protocol <exp> --by <researcher> --rationale "..."`; affected runs become stale and re-run |
| `... looks like a credential` | argv or `command.env` contains a key/token pattern | pass secrets through your own environment; they are never recorded |
| run `failed` with `output_contract` | exit 0 but a required metric missing, non-finite, on the wrong split, or a required file missing | see `results/<exp>/<run>/<attempt>/stderr.log` and the attempt's `output_validation.issues` |
| `skipped_max_attempts` | retries with unchanged inputs exhausted | fix the code/config (this changes the fingerprint) or raise `max_attempts_per_run` |
| `ValidationFailed ... results are stale` on freeze | inputs changed since the runs | `ro run <exp>` then freeze again |
| export fails with `check_idea_density` | idea.md < 50 words or log < 5 numbers | add `research/method.md`, question motivation/contribution, or more recorded metrics |
| export fails `log_provenance_strict` | snapshot files changed after freezing | `ro evidence verify <ev>`; never edit snapshots, re-freeze instead |
| `ro task complete` → `input artifact was modified` | the writer edited `inputs/` | restore from the snapshot by re-exporting (new ms id); writers must not edit inputs |
| `ro audit claims` → `annotation ... not found` | claim line missing `% ro-claim: C###` | annotate the line containing the claim sentence |
| number on a claim line "does not match" | rounding differs from the cell's display precision, or a derived number | use the display value or `\ro...` macro; describe derived quantities qualitatively |
| `LockTimeoutError` | another `ro` process is mutating state | wait; the OS releases the lock if that process died |
| PDF not built | LaTeX not installed | install TeX Live (`latexmk`); the draft source in `final/paper.tex` is still delivered |
| Native Windows errors (`fcntl`) | unsupported platform | use WSL2 |
| `validate_outline.py` fails with `No module named jsonschema` during writing | PaperOrchestra helper deps missing in `execution.python` | `uv sync --extra paperorchestra` (or install `jsonschema`, `python-Levenshtein` in that environment); `ro doctor` warns about it |
| Semantic Scholar HTTP 429 during the literature step | public API rate limits | follow the literature-review skill's backoff; record any deviation (e.g. batch lookup by DOI/arXiv id) in `citation_pool.json`; never cite unverified papers — use TODO markers |
| a condition label number (e.g. "Weight decay 0.05") on a claim line | recorded parameter, not a result | allowed: the audit classifies it as a parameter |
| `ro doctor` fails "PaperBanana backend" | `figure_backend: paperbanana` but PaperBanana is not installed, `PAPERBANANA_PATH` is unset in this shell, or `paperbanana_python` lacks its requirements | follow [tutorial §0.3](tutorial.md#keys); load your secrets file before `ro doctor` and before `claude`; or set `figure_backend: matplotlib` |
| the writer did not use PaperBanana / a search backend | not listed in `budget.paid_services` (the packet forbids unapproved services) | add it, then `ro decide budget --by <you> --rationale ...`, then `ro manuscript handoff <ms>` to regenerate the packet |
| `ro status` suggests writing a definition for an imported plan | imported NanoResearch definitions are never executed by ro | write a runnable definition with `/research-plan` |
