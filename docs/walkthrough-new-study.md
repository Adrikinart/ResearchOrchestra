# New-study walkthrough

Commands assume `ro` is on PATH (`uv run ro ...` from the ResearchOrchestra checkout also works, with
`-C <study>`). Steps marked **(Claude)** are agent work that you ask Claude Code to do inside the study.
Everything else is the CLI.

## 1. Initialize
```bash
ro init ~/studies/gaze-jepa --profile vision-attention --python ~/miniconda3/envs/myenv/bin/python
cd ~/studies/gaze-jepa
ro doctor
```
This creates the study layout, a short `CLAUDE.md`, ten `research-*` skills, four roles
(`orchestrator`, `experiment-engineer`, `methodology-reviewer`, `manuscript-reviewer`), references in
`.researchorchestra/reference/`, and pinned PaperOrchestra skills plus NanoResearch reference files.
It also records the default budget as the initial decision. Existing `CLAUDE.md`, skills, agents and
`.claude/settings*.json` are preserved. Edit `researchorchestra.yaml` (`profile_settings`, budget,
venue). After any budget edit, record it: `ro decide budget --by "<you>" --rationale "..."`.

## 2. Question, hypothesis, protocol, definition — `/research-plan` (Claude)
```bash
ro question add --text "..." --motivation "..." --scope "..." --contribution "..."
ro task prepare plan q-001        # packet for Claude; nothing is executed
```
Claude follows the packet:
- `ro hypothesis add --question q-001 --statement "..." --prediction "..."`;
- writes `research/protocols/<id>-v1.md`;
- writes `experiments/_drafts/q-001-definition.yaml`
  (format: `.researchorchestra/reference/data-contracts.md`, example: `docs/examples/experiment_definition.yaml`).

Then:
```bash
ro data register gaze-v1 --file /data/gaze/fixations.parquet --split-manifest data/splits_v1.json \
   --nature real_world --description "..." --split-size train=40 --split-size test=10
ro experiment add experiments/_drafts/q-001-definition.yaml     # -> exp-001 (warnings listed)
ro task complete T-0001
```

## 3. Implement — `/research-implement exp-001` (Claude)
`ro task prepare implement exp-001` produces the packet. Code reads `--config`, writes
`$RO_OUTPUT_DIR/metrics.json` (see [pytorch-integration.md](pytorch-integration.md)), then:
```bash
ro experiment validate exp-001    # preflight: protocol, dataset hashes, budget, secrets, split policy
ro task complete T-0002
ro decide protocol exp-001 --by "<you>" --rationale "..."   # before the first run, if the protocol asks for it
```
Without a decision, the first `ro run` freezes the protocol as it is. `ro status` lists every experiment whose
protocol was never decided. A decision recorded after the runs makes no run stale while the protocol is unchanged.

## 4. Execute
```bash
ro run exp-001                     # bounded, sequential; completed runs are skipped
ro status                          # done / stale / failed / pending / running per experiment
ro attempt list exp-001
```

## 5. Freeze and analyze — `/research-analyze ev-0001` (Claude)
```bash
ro validate exp-001
ro evidence freeze exp-001 --limitation "Subjects were recruited from one lab."
ro task prepare analyze ev-0001    # Claude writes research/analysis/ev-0001/analysis.md
ro task complete T-0003            # rejects any number that is not a recorded snapshot value
ro task prepare review-methodology ev-0001    # a separate reviewer pass on the analysis, code and outputs
ro task complete T-0004
ro review import reviews/incoming/review-methodology-ev-0001.yaml --pass "methodology review pass 1" \
   --reviewer "methodology-reviewer role" --kind agent
ro review resolve --from-file resolutions.yaml --by "<you>" --kind human   # addressed / declined, with reasons
ro evidence review ev-0001 --verdict accepted --reviewer "<you>" --kind human --rationale "..."
```
When a manuscript already uses the active snapshot, freeze with `--keep-active`. The new snapshot is then current
but not active, and `ro status` still lists its analysis, its review pass and your evidence review.

## 6. Export and write — `/research-write ms-0001` (Claude)
```bash
ro manuscript export --snapshot ev-0001      # validated PaperOrchestra workspace + writing packet
ro task show T-0004                          # Claude runs the pinned paper-orchestra skill
ro task complete T-0005
ro audit claims ms-0001
ro claims review ms-0001 C001 --verdict supported --reviewer "<you>" --kind human --rationale "..."
ro audit release ms-0001
```

## 7. Review and next experiment — `/research-review ms-0001` (Claude)
```bash
ro task prepare review-manuscript ms-0001
ro task complete T-0006
ro review import reviews/incoming/review-manuscript-ms-0001.yaml --pass "manuscript review pass 1" \
   --reviewer "manuscript-reviewer role" --kind agent --manuscript ms-0001
ro proposal create proposal.yaml             # typed; never launches anything
ro proposal decide P-001 --accept --by "<you>" --role researcher --rationale "..."   # -> exp-002 (a stub)
ro task prepare plan q-001 --experiment exp-002   # plan the accepted stub: protocol, hypothesis, definition
ro review resolve F-001 --status addressed --by "<you>" --kind human --rationale "fixed by exp-002 / commit ..."
ro run exp-002                               # only when you decide to run it
```

At any time, `ro status` / `ro resume` show what is pending, stale or awaiting an agent.
