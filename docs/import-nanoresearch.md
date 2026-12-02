# Importing an existing NanoResearch workspace

Workspaces are always passed by explicit path. ResearchOrchestra never searches
`~/.nanoresearch/workspace/research/`, home directories or agent histories. The source workspace
is never modified. ResearchOrchestra parses the JSON itself and never loads NanoResearch's Python
`Workspace`, which rewrites manifests on load.

```bash
ro nanoresearch inspect /path/to/nanoresearch/workspace            # read-only compatibility report
ro -C my-study nanoresearch import /path/to/nanoresearch/workspace # idempotent import
ro -C my-study status
```

## What `inspect` reports
- the dialect: Python pipeline manifest `schema_version 1.1` (UPPERCASE stages), or `/project:*`
  command dialect (lowercase stages);
- the canonical stage list, with unknown stages such as `INIT`, `EXPERIMENT` and `FORMAT_FIX`
  listed as skipped;
- for each known artifact: presence, SHA-256, recognized shape (e.g. `blueprint:python_pydantic`,
  `blueprint:claude_command`), missing fields, and `unknown_fields` (preserved, no meaning assigned);
- the results directory found: the `code_dir` recorded upstream if it lies inside the workspace,
  else `code/results/` or `experiment/results/`;
- the execution status, `compatible`, `problems`, `notes`, and the supported revision
  (`584fd06…`).

## What `import` does
1. **Unrecognized shapes stop the import before anything is written.** Examples are a blueprint
   matching neither verified shape, or a `metrics.json` that is not the `ExperimentResults` shape.
   The `IncompatibleUpstreamError` names the file, the expected keys, the keys found and the pinned
   revision. Nothing is guessed.
2. Byte-identical copies of every recognized artifact and the raw results files go to
   `.researchorchestra/imports/nanoresearch/<session>/<digest12>/source/`, with
   `import_manifest.json` (source path, hashes, dialect, revision assumption, time).
3. Normalized records:
   - a research question from the topic and hypotheses from ideation, with
     `origin.kind: nanoresearch_import` and raw upstream dicts in `upstream_metadata`;
   - one ExperimentDefinition from the blueprint. Conditions come from the proposed method,
     baselines and ablations. Units, split, aggregation and unit of analysis are
     `unknown (not recorded upstream)`; direction comes from `higher_is_better`, else `unknown`;
     `seeds: [null]`; the command is a placeholder; `upstream_link` records the session and its
     execution status;
   - a protocol document stating that it was derived from the blueprint and where the byte-identical
     copy lives;
   - a dataset manifest with no files and nature `unknown`;
   - one RunAttempt per condition, with `provenance.category: imported_historical` and `gaps`
     (argv, cwd, timestamps, exit code, code revision, seed, dataset identity, environment, device,
     split, …). Status comes from `run_manifest.json`; `partial` becomes `unknown`; for the command
     dialect, success is inferred from the stage status and the presence of values, and labeled
     inferred;
   - MetricRecords pointing at the preserved copy (path, SHA-256, JSON pointer), with upstream
     `std` as `Uncertainty(kind=std, method="reported by NanoResearch output; computation method
     not recorded")` and `num_runs` as `n_units`. Missing values stay `null` with a reason.
4. `analysis_output.json` is preserved as narrative only and never becomes measurements.
5. Re-importing unchanged content returns `changed: false` and creates nothing.

## After import
- **Failed upstream runs** are preserved as `failed` and block `ro evidence freeze` until a
  researcher excludes them with a reason: `ro attempt exclude <exp> <attempt> --reason ... --by ...`.
  The import report lists these under `action_required`.
- **Imported definitions are never executed by ResearchOrchestra.** Preflight refuses them, which
  also prevents double execution when NanoResearch already ran the experiment. To run the
  experiment yourself, write a new definition with an explicit command, e.g. through an accepted
  proposal.
- **Snapshots** label imported runs. Limitations list the provenance gaps. Tables show upstream SDs
  as "SD (reported)". The PaperOrchestra log says the runs were executed outside
  ResearchOrchestra and lists what was not recorded. `policy.imported_historical_runs: exclude`
  keeps them out of snapshots entirely.

## Claude-mediated NanoResearch stages
```bash
ro -C my-study nanoresearch prepare planning --workspace /path/to/ws   # also: ideation, coding, analysis
```
This prepares a packet pointing at the vendored, pinned command file
(`.researchorchestra/vendor/nanoresearch/reference/.claude/commands/<stage>.md`) with explicit
adaptations: use the given workspace, no SLURM, no `~/.nanoresearch` discovery, budget limits, no
fabricated numbers. `coding` covers Phase 2 only. `analysis` requires that execution artifacts were
imported first. `execution` is refused in V1. `ro task complete <id>` validates that the output
parses as a recognized upstream shape.

Fixture caveat: adapter tests use **constructed** workspaces derived from the pinned schemas
(`tests/fixtures/nanoresearch/README.md`). No real NanoResearch output was available when V1 was
built.
