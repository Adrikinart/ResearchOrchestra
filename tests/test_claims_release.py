"""Claim checks and release conditions, using a DETERMINISTIC TEST FIXTURE manuscript
(tests/fixture_manuscript.py) — never a live PaperOrchestra run. Exports run the pinned upstream
scripts locally."""

from __future__ import annotations

import pytest

from conftest import setup_toy
from fixture_manuscript import write_fixture_manuscript
from researchorchestra.adapters.paperorchestra import export
from researchorchestra.claims import audit_claims, record_claim_review, release_check
from researchorchestra.evidence import freeze, review_snapshot
from researchorchestra.runs import execute_experiment
from researchorchestra.tasks import complete_task

pytestmark = pytest.mark.upstream


@pytest.fixture
def ms(po_study):
    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    ms_id, _, rep = export(po_study, snap.id)
    return po_study, exp, snap, ms_id, rep["task"]


def _outcomes(rep):
    return {c["id"]: c for c in rep["claims"]}


def test_consistent_fixture_claims(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id)
    rep = audit_claims(study, ms_id, run_upstream=True)
    oc = _outcomes(rep)
    assert oc["C001"]["deterministic_outcome"] == "consistent"
    assert oc["C002"]["deterministic_outcome"] == "needs_review"
    assert rep["manuscript_checks"]["table_values_match_evidence"]["passed"]
    # upstream raw reports are retained but labeled as heuristics
    assert "claim_evidence_gate" in rep["upstream"] and "not proof" in rep["upstream"]["numeric_consistency"]["interpretation"]


def test_numeric_mismatch_and_broken_reference_are_unsupported(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id, headline_value="0.412")
    assert _outcomes(audit_claims(study, ms_id, run_upstream=False))["C001"]["deterministic_outcome"] == "unsupported"
    write_fixture_manuscript(study, ms_id, headline_cells=[f"{exp}_main/var/does_not_exist"])
    oc = _outcomes(audit_claims(study, ms_id, run_upstream=False))["C001"]
    assert oc["deterministic_outcome"] == "unsupported" and any("broken evidence reference" in r for r in oc["reasons"])


def test_bibliography_identity_is_separate_from_existence(ms):
    study, exp, snap, ms_id, task = ms
    bib = "@article{smith2020x,\n title={T}, year={2020}}\n"
    write_fixture_manuscript(study, ms_id, literature=["smith2020x"], bib=bib, pool={"papers": []})
    oc = _outcomes(audit_claims(study, ms_id, run_upstream=False))["C003"]
    assert oc["deterministic_outcome"] == "cannot_verify"  # present in refs.bib but not verified
    write_fixture_manuscript(study, ms_id, literature=["missing2021"], bib=bib)
    assert _outcomes(audit_claims(study, ms_id, run_upstream=False))["C003"]["deterministic_outcome"] == "unsupported"
    pool = {"papers": [{"bibtex_key": "smith2020x", "verified_via": "semantic_scholar"}]}
    write_fixture_manuscript(study, ms_id, literature=["smith2020x"], bib=bib, pool=pool)
    assert _outcomes(audit_claims(study, ms_id, run_upstream=False))["C003"]["deterministic_outcome"] == "consistent"


def test_missing_headline_support_blocks_release(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id, headline_value="0.412")  # unsupported headline number
    complete_task(study, task)
    review_snapshot(study, snap.id, "accepted", "Researcher", "human", "protocol followed")
    record_claim_review(study, ms_id, "C001", "supported", "Researcher", "human", "direction matches")
    record_claim_review(study, ms_id, "C002", "supported", "Researcher", "human", "stated in limitations")
    rel = release_check(study, ms_id, audit_claims(study, ms_id, run_upstream=False))
    assert rel["status"] == "not_release_ready" and "R7" in rel["failing_conditions"]


def test_release_requires_each_condition_and_can_pass(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id)
    assert complete_task(study, task)["passed"]
    rel = release_check(study, ms_id, audit_claims(study, ms_id, run_upstream=False))
    assert rel["status"] == "not_release_ready"
    assert {"R2", "R8"} <= set(rel["failing_conditions"])  # no scientific review, no semantic review
    review_snapshot(study, snap.id, "accepted", "Researcher", "human", "protocol followed")
    record_claim_review(study, ms_id, "C001", "supported", "Agent pass", "agent", "looks right")
    rel = release_check(study, ms_id, audit_claims(study, ms_id, run_upstream=False))
    assert "R8" in rel["failing_conditions"]  # agent judgment is not enough when a human review is required
    record_claim_review(study, ms_id, "C001", "supported", "Researcher", "human", "direction and scope match")
    record_claim_review(study, ms_id, "C002", "supported", "Researcher", "human", "synthetic data stated")
    rel = release_check(study, ms_id, audit_claims(study, ms_id, run_upstream=False))
    assert rel["status"] == "release_ready", rel["failing_conditions"]
    assert "not a statement about scientific validity" in rel["note"]


def test_unregistered_abstract_number_blocks_release(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id, abstract_extra="We also observed a gain of 12.5 points.")
    rep = audit_claims(study, ms_id, run_upstream=False)
    assert not rep["manuscript_checks"]["abstract_numbers_registered"]["passed"]
    assert "R11" in release_check(study, ms_id, rep)["failing_conditions"]


def test_write_task_rejects_modified_inputs(ms):
    study, exp, snap, ms_id, task = ms
    write_fixture_manuscript(study, ms_id)
    log = study.manuscript_dir(ms_id) / "workspace" / "inputs" / "experimental_log.md"
    log.write_text(log.read_text().replace("0.505", "0.405"))
    rep = complete_task(study, task)
    assert not rep["passed"] and any("modified" in p or "changed" in p for p in rep["problems"])
    assert study.task(task).status == "failed_validation"
    assert study.state.read().items[f"manuscript:{ms_id}:write"].status == "awaiting_agent"


def test_new_snapshot_does_not_alter_historical_manuscript(ms):
    study, exp, snap, ms_id, task = ms
    from researchorchestra.util import iter_files, sha256_file

    before = {str(f): sha256_file(f) for f in iter_files(study.manuscript_dir(ms_id))}
    (study.root / "src" / "toy.py").write_text((study.root / "src" / "toy.py").read_text() + "\n# v2\n")
    execute_experiment(study, exp)
    snap2, created = freeze(study, [exp])
    assert created and snap2.supersedes == snap.id
    assert before == {str(f): sha256_file(f) for f in iter_files(study.manuscript_dir(ms_id))}
    from researchorchestra.status import project_status

    m = [x for x in project_status(study)["manuscripts"] if x["id"] == ms_id][0]
    assert m["snapshot"] == snap.id and not m["uses_current_snapshot"] and not m["uses_active_snapshot"]


def test_correction_creates_superseding_manuscript_version(ms):
    study, exp, snap, ms_id, task = ms
    from researchorchestra.util import read_json

    (study.root / "src" / "toy.py").write_text((study.root / "src" / "toy.py").read_text() + "\n# fix\n")
    execute_experiment(study, exp)
    snap2, _ = freeze(study, [exp])
    ms2, created, _ = export(study, snap2.id)
    assert created and ms2 != ms_id
    em2 = read_json(study.manuscript_dir(ms2) / "ro" / "export_manifest.json")
    assert em2["supersedes_manuscript"] == ms_id and em2["snapshot_id"] == snap2.id
    em1 = read_json(study.manuscript_dir(ms_id) / "ro" / "export_manifest.json")
    assert em1["snapshot_id"] == snap.id  # the historical version stays inspectable and unchanged


def test_parameters_multi_claim_lines_and_citation_sources(ms):
    """Recorded parameters (e.g. a number in a condition label) are not results; a line annotated with
    several claims is checked against the union of their evidence; only configured verification
    sources count as verified."""
    from researchorchestra.claims import audit_claims, load_registry, save_registry
    from researchorchestra.util import read_json

    study, exp, snap, ms_id, task = ms
    paths = write_fixture_manuscript(study, ms_id, literature=["smith2020x"],
                                     bib="@article{smith2020x,\n title={T}}\n",
                                     pool={"papers": [{"bibtex_key": "smith2020x", "verified_via": "my_guess"}]})
    cells = {c["cell"]: c for c in read_json(study.manuscript_dir(ms_id) / "ro" / "cell_map.json")}
    base_aux = cells[f"{exp}_main/base/aux_mean"]["display"]
    tex = paths["tex"].read_text().replace(
        "The comparison used a synthetic dataset. % ro-claim: C002",
        f"With base level 1.000 configured, the baseline aux mean was {base_aux}. % ro-claim: C001, C002")
    paths["tex"].write_text(tex)
    reg = load_registry(study, ms_id)
    reg.claims[1].evidence = [{"cell": f"{exp}_main/base/aux_mean"}]
    reg.claims[1].kind = "numeric_result"
    save_registry(study, ms_id, reg)
    oc = {c["id"]: c for c in audit_claims(study, ms_id, run_upstream=True)["claims"]}
    assert oc["C002"]["deterministic_outcome"] == "consistent", oc["C002"]["reasons"]
    assert oc["C001"]["deterministic_outcome"] == "consistent", oc["C001"]["reasons"]
    assert any(n.get("classified_as") for n in oc["C001"]["checks"]["numeric_agreement"])  # "1.000" config value
    assert oc["C003"]["deterministic_outcome"] == "cannot_verify"  # verified_via not an accepted source
    rep = audit_claims(study, ms_id, run_upstream=True)
    assert "metric_sanity" in rep["upstream"]
