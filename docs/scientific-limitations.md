# Scientific limitations

ResearchOrchestra improves traceability. It does not make research correct.

- **Completion is not validity.** "Artifact validation passed", "task completed" and
  "release_ready" mean that recorded files, schemas, hashes and configured conditions are
  consistent. Whether the protocol is adequate, whether the interpretation is justified, and
  whether the work is publishable are human judgments, recorded separately as reviews.
- **Claim checks are narrow.** Deterministic checks resolve references, compare numbers on
  annotated lines with recorded values at display precision, and check that citations exist and are
  marked verified by PaperOrchestra. They do not determine the truth of prose, the correctness of a
  derived statement, or whether a citation supports a sentence. Unannotated text is only checked
  heuristically: abstract numbers, table values and upstream scripts.
- **Upstream checks are heuristics.** PaperOrchestra's validators, coverage gate, numeric checks and
  leakage scans are retained as raw reports. They can miss problems and can flag correct text.
- **Uncertainty is only what was computed.** The demo's across-seed SD reflects optimization
  variability on one data split. Its per-run bootstrap intervals reflect evaluation-sample
  variability within a run. Neither is a significance test, and none is computed or claimed.
- **Units of analysis must be declared by the researcher.** The tool records them and repeats them
  in exports, but cannot detect pseudo-replication in code (e.g. treating fixations as independent).
- **Imported historical runs** carry explicit provenance gaps (command, code revision, seed, data
  identity, environment). They are labeled in tables and limitations, or excluded by policy.
- **The synthetic demo** demonstrates the workflow only. It is not evidence about human attention,
  gaze, scanpaths or any benchmark.
- **The vision/attention profile** records identities, coordinate systems and grouping constraints.
  It does not implement established scanpath or saliency metrics; these must come from cited
  reference implementations, and approximations must use their own metric names.
- **Literature** is handled entirely by PaperOrchestra's literature-review agent and its
  verification procedure. ResearchOrchestra only checks that cited keys are present and marked
  verified.
