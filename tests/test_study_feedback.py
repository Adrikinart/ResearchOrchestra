"""Fixes found while running a real study (Attention3DGS, 2026-12): experiment-id allocation, counter
reconciliation, recorded status changes of questions/hypotheses/findings, keeping the active snapshot on
freeze, and venue files on export."""

from __future__ import annotations

import json

import pytest

from conftest import setup_toy, toy_definition
from researchorchestra.errors import ROError
from researchorchestra.evidence import activate_snapshot, freeze
from researchorchestra.research import add_question, set_record_status
from researchorchestra.review import create_proposal, decide_proposal, import_findings
from researchorchestra.runs import execute_experiment
from researchorchestra.status import project_status, resume
from researchorchestra.util import atomic_write_json, dump_yaml


def _findings(study, tmp_path, n=2):
    f = tmp_path / "f.yaml"
    f.write_text(dump_yaml({"findings": [{"severity": "minor", "category": "c", "text": f"finding {i}",
                                          "rationale": "r"} for i in range(n)]}))
    return import_findings(study, f, "pass 1", "reviewer", "agent")


def _proposal(tmp_path, name, **kw):
    body = {"title": name, "motivating_findings": ["F-001"], "hypothesis": "h", "comparison": "a vs b",
            "datasets_splits": "s", "metrics": ["score"],
            "estimated_resources": {"cpu_seconds": {"estimate": 10, "low": 5, "high": 40, "unit": "CPU seconds"}},
            "resource_uncertainty_note": "n", "expected_artifacts": ["snapshot"], **kw}
    p = tmp_path / f"{name}.yaml"
    p.write_text(dump_yaml(body))
    return p


def test_accepted_proposals_without_definitions_get_distinct_ids(study, tmp_path):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    _findings(study, tmp_path, 1)
    ids = []
    for name in ("first", "second"):
        prop = create_proposal(study, _proposal(tmp_path, name))
        ids.append(decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "ok")["experiment"])
    assert ids == ["exp-002", "exp-003"] and exp == "exp-001"  # the second stub no longer reuses exp-002
    assert study.state.read().counters["exp"] == 3
    p = tmp_path / "next.yaml"
    p.write_text(dump_yaml(toy_definition(seeds=[0])))
    from researchorchestra.research import add_experiment

    assert add_experiment(study, p)[0].id == "exp-004"


def test_resume_raises_lagging_counters_and_never_lowers_them(study, tmp_path):
    setup_toy(study, toy_definition(seeds=[0]))
    _findings(study, tmp_path, 2)
    with study.state.transaction("test", "simulate counters lost by a manual repair") as st:
        st.counters.update({"exp": 0, "q": 0, "F": 1, "D": 99})
    rep = resume(study)
    changed = {c["counter"]: c["to"] for c in rep["counters"]}
    assert changed == {"exp": 1, "q": 1, "F": 2}
    counters = study.state.read().counters
    assert counters["D"] == 99 and counters["h"] == 1
    assert add_question(study, "another question").id == "q-002"  # q-001.yaml is not overwritten


def test_status_changes_are_labeled_and_keep_history(study, tmp_path):
    _findings(study, tmp_path, 2)
    rows = set_record_status(study, "finding", [{"id": "F-001", "status": "addressed", "rationale": "fixed in v2"}],
                             "an agent", "agent")
    assert rows[0]["from"] == "open" and rows[0]["to"] == "addressed"
    f1 = study.findings()[0]
    assert f1.status == "addressed" and f1.label == "judgment"
    assert [h["kind"] for h in f1.status_history] == ["agent"]
    item = study.state.read().items["status:F-001"]
    assert item.kind == "finding_status" and item.detail["changes"][0]["rationale"] == "fixed in v2"
    last = json.loads(study.state.history_path.read_text().splitlines()[-1])
    assert "F-001->addressed" in last["action"]
    # a repeat is a no-op; reopening appends to the history
    assert set_record_status(study, "finding", [{"id": "F-001", "status": "addressed", "rationale": "again"}],
                             "an agent", "agent")[0]["unchanged"]
    set_record_status(study, "finding", [{"id": "F-001", "status": "open", "rationale": "not fixed after all"}],
                      "Researcher", "human")
    assert [h["to"] for h in study.findings()[0].status_history] == ["addressed", "open"]


def test_status_change_batches_are_all_or_nothing(study, tmp_path):
    _findings(study, tmp_path, 2)
    with pytest.raises(ROError):
        set_record_status(study, "finding", [{"id": "F-002", "status": "declined", "rationale": "r"},
                                             {"id": "F-404", "status": "declined", "rationale": "r"}], "x", "agent")
    assert study.findings()[1].status == "open"
    for bad in ({"id": "F-001", "status": "fixed", "rationale": "r"}, {"id": "F-001", "status": "declined"}):
        with pytest.raises(ROError):
            set_record_status(study, "finding", [bad], "x", "agent")
    with pytest.raises(ROError):
        set_record_status(study, "finding", [{"id": "F-001", "status": "declined", "rationale": "r"}], "x", "robot")


def test_question_and_hypothesis_status_and_status_counts(study):
    setup_toy(study, toy_definition(seeds=[0]))  # records q-001 and h-001
    set_record_status(study, "question", [{"id": "q-001", "status": "answered", "rationale": "see analysis"}],
                      "Researcher", "human")
    set_record_status(study, "hypothesis", [{"id": "h-001", "status": "retired", "rationale": "re-scoped"}],
                      "Researcher", "human")
    assert study.question("q-001").status == "answered" and study.hypothesis("h-001").status == "retired"
    with pytest.raises(ROError):  # hypotheses are not "supported" by a status flag
        set_record_status(study, "hypothesis", [{"id": "h-001", "status": "supported", "rationale": "r"}], "x", "human")
    rec = project_status(study)["records"]
    assert rec["questions"] == {"answered": 1} and rec["hypotheses"] == {"retired": 1}


def test_freeze_can_keep_the_active_snapshot_and_activation_is_recorded(study):
    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    s1, _ = freeze(study, [a])
    assert study.state.read().active_snapshot == s1.id
    b = setup_toy(study, toy_definition(seeds=[0], conditions=None))
    execute_experiment(study, b)
    s2, created = freeze(study, [b], activate=False)
    assert created and study.state.read().active_snapshot == s1.id
    rec = activate_snapshot(study, s2.id, "Researcher", "writing from the second experiment")
    assert rec["previous"] == s1.id and study.state.read().active_snapshot == s2.id
    assert activate_snapshot(study, s2.id, "Researcher", "again")["unchanged"]
    item = study.state.read().items["evidence:active_snapshot"]
    assert [c["snapshot"] for c in item.detail["changes"]] == [s2.id]
    with pytest.raises(ROError):
        activate_snapshot(study, s1.id, "", "no name")


def test_first_freeze_activates_even_with_keep_active(study):
    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    s1, _ = freeze(study, [a], activate=False)
    assert study.state.read().active_snapshot == s1.id  # nothing to keep


def test_status_suggests_keep_active_when_a_manuscript_uses_the_active_snapshot(study):
    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    s1, _ = freeze(study, [a])
    b = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, b)
    atomic_write_json(study.p("manuscript") / "ms-0001" / "ro" / "export_manifest.json",
                      {"manuscript_id": "ms-0001", "snapshot_id": s1.id, "paperorchestra": {"commit": "x"}})
    acts = project_status(study)["next_actions"]
    assert any(f"`ro evidence freeze {b} --keep-active`" in x and "ms-0001" in x for x in acts)


def test_status_lists_missing_review_steps_and_undecided_protocols(study):
    from researchorchestra.governance import accept_protocol
    from researchorchestra.research_tasks import prepare
    from researchorchestra.runs import plan_runs

    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    s1, _ = freeze(study, [a])
    b = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, b)
    s2, _ = freeze(study, [b], activate=False)  # current, not active: its review was never listed before
    acts = project_status(study)["next_actions"]
    assert any(f"ro task prepare analyze {s2.id}" in x for x in acts)
    assert any(f"ro evidence review {s2.id}" in x and "not the active one" in x for x in acts)
    assert any(f"ro decide protocol {a}" in x for x in acts) and any(f"ro decide protocol {b}" in x for x in acts)
    prepare(study, "analyze", s2.id)
    acts = project_status(study)["next_actions"]
    assert not any(f"prepare analyze {s2.id}" in x or f"review-methodology {s2.id}" in x for x in acts)
    with study.state.transaction("test", "retrospective protocol decision") as st:
        accept_protocol(study, st, study.definition(a), "Researcher", "departures accepted after the runs")
    acts = project_status(study)["next_actions"]
    assert not any(f"ro decide protocol {a}" in x for x in acts)
    assert all(p.status == "done" for p in plan_runs(study, study.definition(a)))  # a decision stales no run


def test_freeze_keeps_the_output_tree_of_same_named_files(study):
    conds = [{"id": "base", "label": "Baseline", "role": "baseline", "description": "base",
              "config_overrides": {"base": 1.0, "mode": "nested"}}]
    a = setup_toy(study, toy_definition(conditions=conds, seeds=[0]))
    execute_experiment(study, a)
    snap, _ = freeze(study, [a])
    att = study.attempts(a)[0]
    raw = study.p("evidence") / snap.id / "raw" / att.id
    assert (raw / "a" / "x.txt").read_text() == "a" and (raw / "b" / "x.txt").read_text() == "b"
    assert (raw / "metrics.json").is_file()


def test_analysis_may_state_recorded_unit_counts(study):
    from researchorchestra.research_tasks import snapshot_number_values

    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    snap, _ = freeze(study, [a])
    values = snapshot_number_values(study, snap.id)
    assert 10.0 in values and 5.0 in values  # the toy metrics' n_units (test 10, val 5)


def test_device_info_records_visible_gpus(monkeypatch):
    import subprocess

    from researchorchestra import envinfo

    class R:
        returncode = 0
        stdout = "0, NVIDIA RTX PRO 6000, 580.65, 97887 MiB\n1, NVIDIA RTX PRO 6000, 580.65, 97887 MiB\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R())
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    d = envinfo.device_info()
    assert d["kind"] == "gpu" and d["gpus"] == ["NVIDIA RTX PRO 6000 (driver 580.65, 97887 MiB)"]
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES")
    assert len(envinfo.device_info()["gpus"]) == 2

    def boom(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(subprocess, "run", boom)
    d = envinfo.device_info()
    assert d["kind"] == "cpu" and d["gpus"] == [] and d["logical_cpus"] >= 1


@pytest.mark.upstream
def test_venue_files_are_copied_hashed_and_named_in_the_write_packet(po_study):
    from researchorchestra.adapters import paperorchestra as po
    from researchorchestra.config import VenueSection, save_config
    from researchorchestra.project import Study

    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    v = po_study.root / "venue"
    (v / "kit" / "sub").mkdir(parents=True)
    (v / "t.tex").write_text("\\documentclass{article}\n\\usepackage{kitstyle}\n\\begin{document}\n\\end{document}\n")
    (v / "g.md").write_text("# Venue Y\nPage limit: 8 pages. Double-blind.\n")
    (v / "kit" / "kitstyle.sty").write_text("% style\n")
    (v / "kit" / "sub" / "kit.bst").write_text("% bst\n")
    (v / "kit" / ".DS_Store").write_text("junk")
    (v / "extra.sty").write_text("% extra\n")
    po_study.config.manuscript.venue = VenueSection(name="Venue Y", template="venue/t.tex", guidelines="venue/g.md",
                                                    files=["venue/kit", "venue/extra.sty"])
    save_config(po_study.root, po_study.config)
    s = Study(po_study.root)
    ms, created, _ = po.export(s, snap.id)
    assert created
    inp = s.manuscript_dir(ms) / "workspace" / "inputs" / "venue"
    assert (inp / "kit" / "kitstyle.sty").read_text() == "% style\n"
    assert (inp / "kit" / "sub" / "kit.bst").exists() and (inp / "extra.sty").exists()
    assert not (inp / "kit" / ".DS_Store").exists()
    em = json.loads((s.manuscript_dir(ms) / "ro" / "export_manifest.json").read_text())
    assert "inputs/venue/kit/kitstyle.sty" in em["inputs"] and em["profile"] == "venue"
    task = po.prepare_write_task(s, ms)
    md = (s.tasks_dir / task.id / "TASK.md").read_text()
    assert "inputs/venue/" in md and "venue Venue Y" in md and "uses `short-report` (see guidelines)" not in md
    assert "Double-blind venue" in md


@pytest.mark.upstream
def test_export_stops_clearly_when_a_venue_file_is_missing(po_study):
    from researchorchestra.adapters import paperorchestra as po
    from researchorchestra.config import VenueSection, save_config
    from researchorchestra.project import Study
    from researchorchestra.status import doctor

    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    (po_study.root / "venue").mkdir()
    (po_study.root / "venue" / "g.md").write_text("# Venue Z\n")
    po_study.config.manuscript.venue = VenueSection(name="Venue Z", template="venue/missing.tex",
                                                    guidelines="venue/g.md")
    save_config(po_study.root, po_study.config)
    s = Study(po_study.root)
    with pytest.raises(ROError, match="missing"):
        po.export(s, snap.id)
    assert not list(s.p("manuscript").glob("ms-*"))
    chk = next(c for c in doctor(s)["checks"] if c["check"].startswith("venue files present"))
    assert chk["warning"] and "missing.tex" in chk["detail"]


# ---------------------------------------------------------------- second round (2026-12-07, evening)


def test_undecided_proposals_can_be_amended_with_history(study, tmp_path):
    _findings(study, tmp_path, 2)
    prop = create_proposal(study, _proposal(tmp_path, "first"))
    ch = tmp_path / "amend.yaml"
    ch.write_text(dump_yaml({"comparison": "a vs b vs c", "motivating_findings": ["F-001", "F-002"]}))
    from researchorchestra.review import amend_proposal

    rep = amend_proposal(study, prop.id, ch, "an agent", "agent", "researcher asked for a third arm")
    assert rep["changed"] == ["comparison", "motivating_findings"] and rep["amendment"] == 1
    p = study.proposals()[0]
    assert p.comparison == "a vs b vs c" and p.amendments[0]["previous"]["comparison"] == "a vs b"
    assert amend_proposal(study, prop.id, ch, "an agent", "agent", "again")["unchanged"]
    for bad in ({"status": "accepted"}, {"motivating_findings": ["F-404"]}, {"nonsense": 1}, {"metrics": []}):
        ch.write_text(dump_yaml(bad))
        with pytest.raises(ROError):
            amend_proposal(study, prop.id, ch, "an agent", "agent", "bad")
    assert study.proposals()[0].amendments.__len__() == 1
    decide_proposal(study, prop.id, "rejected", "Researcher", "researcher", "no")
    ch.write_text(dump_yaml({"comparison": "late"}))
    with pytest.raises(ROError, match="already decided"):
        amend_proposal(study, prop.id, ch, "an agent", "agent", "too late")


def test_findings_can_be_linked_to_a_manuscript_all_or_nothing(study, tmp_path):
    _findings(study, tmp_path, 2)
    atomic_write_json(study.p("manuscript") / "ms-0001" / "ro" / "export_manifest.json",
                      {"manuscript_id": "ms-0001", "snapshot_id": "ev-0001", "paperorchestra": {"commit": "x"}})
    from researchorchestra.review import link_findings

    with pytest.raises(ROError):
        link_findings(study, ["F-001", "F-404"], "ms-0001", None, "an agent", "agent", "imported without --manuscript")
    assert study.findings()[0].manuscript_id is None
    with pytest.raises(ROError, match="unknown manuscript"):
        link_findings(study, ["F-001"], "ms-0009", None, "an agent", "agent", "r")
    rows = link_findings(study, ["F-001", "F-002"], "ms-0001", None, "an agent", "agent", "review pass named ms-0001")
    assert all(r["changed"] == ["manuscript_id"] for r in rows)
    f1 = study.findings()[0]
    assert f1.manuscript_id == "ms-0001" and f1.link_history[0]["from"] is None
    assert link_findings(study, ["F-001"], "ms-0001", None, "an agent", "agent", "again")[0]["changed"] == []


def test_identical_decisions_are_not_duplicated_and_recorded_by_is_kept(study, tmp_path):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    from researchorchestra.governance import accept_protocol

    defn = study.definition(exp)
    with study.state.transaction("test", "protocol twice") as st:
        d1 = accept_protocol(study, st, defn, "Researcher", "clarified text")
        d2 = accept_protocol(study, st, defn, "Researcher", "clarified text")
        d3 = accept_protocol(study, st, defn, "Researcher", "clarified text again", recorded_by="an agent",
                             recorded_by_kind="agent")
    assert d1.id == d2.id and d3.id != d1.id and d1.fingerprint
    assert d3.recorded_by == "an agent" and d3.recorded_by_kind == "agent"
    _findings(study, tmp_path, 1)
    prop = create_proposal(study, _proposal(tmp_path, "p"))
    rep = decide_proposal(study, prop.id, "rejected", "Researcher", "researcher", "not now",
                          recorded_by="an agent", recorded_by_kind="agent")
    from researchorchestra.schemas.records import Decision
    from researchorchestra.util import read_structured

    dec = Decision.model_validate(read_structured(study.p("reviews") / "decisions" / f"{rep['decision']}.yaml"))
    assert dec.recorded_by == "an agent" and dec.decided_by == "Researcher"


def test_accepted_stubs_are_next_actions_and_experiment_add_fills_them(study, tmp_path):
    setup_toy(study, toy_definition(seeds=[0]))  # exp-001
    _findings(study, tmp_path, 1)
    prop = create_proposal(study, _proposal(tmp_path, "p"))
    rep = decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "go")
    stub = rep["experiment"]
    acts = project_status(study)["next_actions"]
    assert any(f"complete the definition of {stub}" in a and prop.id in a for a in acts)
    from researchorchestra.research import add_experiment

    body = toy_definition(seeds=[0])
    body["id"] = stub
    p = tmp_path / "def.yaml"
    p.write_text(dump_yaml(body))
    defn, _ = add_experiment(study, p)
    assert defn.id == stub and defn.origin == {"kind": "proposal", "proposal": prop.id, "decision": rep["decision"]}
    assert not any(f"complete the definition of {stub}" in a for a in project_status(study)["next_actions"])


def test_a_stub_refuses_a_definition_from_another_proposal(study, tmp_path):
    setup_toy(study, toy_definition(seeds=[0]))
    _findings(study, tmp_path, 1)
    prop = create_proposal(study, _proposal(tmp_path, "p"))
    stub = decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "go")["experiment"]
    body = toy_definition(seeds=[0])
    body.update(id=stub, origin={"kind": "proposal", "proposal": "P-999"})
    p = tmp_path / "def.yaml"
    p.write_text(dump_yaml(body))
    from researchorchestra.research import add_experiment

    with pytest.raises(ROError, match="stub of"):
        add_experiment(study, p)


def test_experiments_can_be_retired_out_of_next_actions(study, tmp_path):
    a = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, a)
    freeze(study, [a])
    b = setup_toy(study, toy_definition(seeds=[0]))
    execute_experiment(study, b)
    assert any(f"freeze {b}" in x for x in project_status(study)["next_actions"])
    with pytest.raises(ROError, match="current snapshot"):  # a is held by the active snapshot
        set_record_status(study, "experiment", [{"id": a, "status": "retired", "rationale": "r"}], "x", "human")
    with pytest.raises(ROError):
        set_record_status(study, "experiment", [{"id": b, "status": "needs_definition", "rationale": "r"}], "x",
                          "human")
    rows = set_record_status(study, "experiment", [{"id": b, "status": "retired", "rationale": "superseded"}],
                             "Researcher", "human")
    assert rows[0]["to"] == "retired" and study.definition(b).status_history[0]["from"] == "defined"
    assert not any(b in x for x in project_status(study)["next_actions"])
    with pytest.raises(ROError):
        execute_experiment(study, b, rerun=True)
    snap_current = project_status(study)["snapshots"][0]["current"]
    assert snap_current  # retiring b did not touch a's snapshot


def test_number_check_skips_ids_references_and_years_but_not_quantities():
    from researchorchestra.claims import extract_numbers

    def kinds(text):
        return [(n["raw"], n["kind"], n["trivial"]) for n in extract_numbers(text)]

    # study record ids are not quantities (exp-012 used to fail an analysis as the number 12)
    assert kinds("exp-012, h-011, F-054, ev-0010 and T-0034") == [
        ("012", "identifier", True), ("011", "identifier", True), ("054", "identifier", True),
        ("0010", "identifier", True), ("0034", "identifier", True)]
    # section, figure and table references, in Markdown and in LaTeX
    assert [k for _, k, _ in kinds(r"protocol §4.1, \S 3.3, Fig. 15, Table~12")] == ["reference"] * 4
    # ordinals are labels
    assert kinds("the 95th percentile and the 21st view") == [("95", "ordinal", True), ("21", "ordinal", True)]
    # a year after a name or "et al."
    assert [k for _, k, _ in kinds("Lavoue 2018, Wang et al. 2018, ICCV~2027, Smith et al. (2020)")] == ["year"] * 4
    # quantities stay checked: decimals, negatives, percents, counts and four-digit values without a name before them
    # (Markdown: a percent sign does not start a comment, so the numbers after it are still checked)
    assert [(n["raw"], n["kind"], n["trivial"]) for n in extract_numbers(
        "CC 0.3313, mean -0.1526, 95% CI, over 2018 Gaussians, N 2018, CC 0.76-0.90", latex=False)] == [
        ("0.3313", "number", False), ("-0.1526", "number", False), ("95%", "number", False),
        ("2018", "number", False), ("2018", "number", False), ("0.76", "number", False), ("0.90", "number", False)]
    # the typographic minus sign (U+2212) is a minus sign; an en dash between numbers stays a range
    assert [n["value"] for n in extract_numbers("ΔCC \u22120.1457 [\u22120.1608, \u22120.1306], CC 0.76\u20130.90",
                                                latex=False)] == [-0.1457, -0.1608, -0.1306, 0.76, 0.90]
    # ISO dates are labels: no number is extracted from them, but a value after one still is
    assert [n["value"] for n in extract_numbers("decided on 2026-12-08 (2026-12-08T10:00:00Z): CC 0.2387",
                                                latex=False)] == [0.2387]
    assert [n["value"] for n in extract_numbers("see notes/decisions-2026-12-08.md; CC 0.2387",
                                                latex=False)] == [0.2387]
    # LaTeX: the comment after an unescaped % is still dropped
    assert [n["raw"] for n in extract_numbers(r"CC 0.3313 % was 0.2999")] == ["0.3313"]


def test_an_analysis_edited_after_validation_is_listed_and_checked_again(study):
    from researchorchestra.research_tasks import prepare
    from researchorchestra.tasks import complete_task

    exp = setup_toy(study)
    execute_experiment(study, exp)
    snap, _ = freeze(study, [exp])
    t = prepare(study, "analyze", snap.id)
    out = study.abs(t.related["output"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# Analysis\n\nInterpretation (labeled): the variant differs from the baseline.\n")
    assert complete_task(study, t.id)["passed"]
    assert "unchanged since validation" in complete_task(study, t.id)["note"]

    # an edit after validation is listed as a next action ...
    out.write_text(out.read_text() + "\nThe score was 0.123456 higher (not a recorded value).\n")
    st = project_status(study)
    assert [x for x in st["tasks"] if x["id"] == t.id][0]["outputs_changed_since_validation"] == [t.related["output"]]
    assert any(f"`ro task complete {t.id}`" in a and "edited after validation" in a for a in st["next_actions"])
    # ... and checked again: the unrecorded number fails, and the earlier completion is kept
    rep = complete_task(study, t.id)
    assert not rep["passed"] and any("0.123456" in p for p in rep["problems"])
    task = study.task(t.id)
    assert task.status == "failed_validation" and task.completion["previous"][0]["passed"]
    assert task.completion["revalidated_changed_outputs"] == [t.related["output"]]
    # fixing the edit completes the task again
    out.write_text(out.read_text().replace("0.123456 higher (not a recorded value)", "higher"))
    assert complete_task(study, t.id)["passed"] and study.task(t.id).status == "completed"
    assert [c["passed"] for c in study.task(t.id).completion["previous"]] == [True, False]


def test_non_string_config_keys_are_reported_because_runs_read_json(study, tmp_path):
    """The study's exp-011 failed on cfg[...][seed]: YAML integer keys arrive as strings in resolved_config.json."""
    from researchorchestra.research import add_experiment
    from researchorchestra.runs import json_key_changes

    assert json_key_changes({"a": {0: "x", 1: "y"}, "b": [{True: 1}], "c": {"0": 1}}) == [
        "a (2 int keys)", "b[0] (1 bool key)"]
    setup_toy(study)
    (study.root / "configs" / "toy.yaml").write_text("base: 1.0\nmode: ok\nattempts:\n  0: a\n  1: b\n")
    d = toy_definition(exp_id="exp-002")
    f = tmp_path / "d.yaml"
    f.write_text(dump_yaml(d))
    _, warnings = add_experiment(study, f)
    assert any("configs/toy.yaml: attempts (2 int keys)" in w and "resolved_config.json" in w for w in warnings)


def test_a_question_with_two_stubs_gets_one_plan_task_per_experiment(study, tmp_path):
    """The study's q-002 led to exp-009 and exp-010; one plan task per question had one draft path for both."""
    from researchorchestra.research_tasks import prepare
    from researchorchestra.tasks import complete_task

    setup_toy(study, toy_definition(seeds=[0]))
    _findings(study, tmp_path, 1)
    qid = add_question(study, "Which?", "why").id
    stubs = []
    for name in ("a", "b"):
        prop = create_proposal(study, _proposal(tmp_path, name))
        stubs.append(decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "go")["experiment"])
    t1 = prepare(study, "plan", qid, experiment=stubs[0])
    t2 = prepare(study, "plan", qid, experiment=stubs[1])
    assert t1.related["draft"] != t2.related["draft"] and t1.stage_item != t2.stage_item
    assert t1.related["draft"].endswith(f"{qid}-{stubs[0]}-definition.yaml")
    assert any(f"id: {stubs[0]}" in c for c in t1.constraints)
    with pytest.raises(ROError):
        prepare(study, "plan", qid, experiment="exp-999")  # not a stub
    # the draft must fill the stub it plans
    body = toy_definition(seeds=[0])
    body["id"] = stubs[1]
    draft = study.abs(t1.related["draft"])
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(dump_yaml(body))
    rep = complete_task(study, t1.id)
    assert not rep["passed"] and any(f"id: {stubs[0]}" in p for p in rep["problems"])
    body["id"] = stubs[0]
    draft.write_text(dump_yaml(body))
    assert complete_task(study, t1.id)["passed"]
    # an edit of the completed draft is named, with where it is checked, instead of "unchanged" (the study's T-0041)
    draft.write_text(dump_yaml({**body, "title": "edited after validation"}))
    rep = complete_task(study, t1.id)
    assert rep["edited_after_validation"] == [t1.related["draft"]]
    assert "unchanged" not in rep["note"] and "`ro experiment add`" in rep["note"]
    assert study.task(t1.id).status == "completed"
