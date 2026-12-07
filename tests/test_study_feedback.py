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
