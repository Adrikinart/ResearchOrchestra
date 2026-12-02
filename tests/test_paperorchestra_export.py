"""Adapter tests against the pinned PaperOrchestra scripts (local checkout, no network).

These run the real upstream ``init_workspace.py`` / ``validate_inputs.py`` / ``log_provenance.py``
from the study's project-local skill copy."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from conftest import setup_toy
from researchorchestra.adapters import paperorchestra as po
from researchorchestra.errors import ValidationFailed
from researchorchestra.evidence import freeze
from researchorchestra.runs import execute_experiment
from researchorchestra.util import iter_files, read_json, sha256_file

pytestmark = pytest.mark.upstream


@pytest.fixture
def exported(po_study):
    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    ms, created, rep = po.export(po_study, snap.id)
    assert created
    return po_study, exp, snap, ms, rep


def test_export_satisfies_pinned_input_contract(exported):
    study, exp, snap, ms, rep = exported
    ws = study.manuscript_dir(ms) / "workspace"
    for f in ("idea.md", "experimental_log.md", "template.tex", "conference_guidelines.md"):
        assert (ws / "inputs" / f).stat().st_size > 0
    assert list((ws / "inputs" / "figures").glob("*.png"))
    # re-run the pinned upstream validator on the *published* workspace and check its exit semantics
    r = subprocess.run([sys.executable, "-I", str(po.po_paths(study)["validate"]), "--workspace", str(ws)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "OK: all 4 required inputs present" in r.stdout
    log = (ws / "inputs" / "experimental_log.md").read_text()
    assert [h for h in po.LOG_HEADINGS if h in log] == po.LOG_HEADINGS
    body = re.sub(r"<!--.*?-->", "", log, flags=re.S)
    assert not re.search(r"https?://|\\cite|et al\.|\b(Table|Figure|Fig\.)\s*\d", body)
    # upstream provenance check of the log against the frozen snapshot
    r2 = subprocess.run([sys.executable, "-I", str(po.po_paths(study)["provenance"]), "--log",
                         str(ws / "inputs" / "experimental_log.md"), "--root", str(study.snapshot_dir(snap.id)),
                         "--strict"], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert rep["upstream"]["init_workspace"]["exit_code"] == 0


def test_sidecar_maps_every_exported_numeric_cell(exported):
    study, exp, snap, ms, _ = exported
    mdir = study.manuscript_dir(ms)
    log_lines = (mdir / "workspace" / "inputs" / "experimental_log.md").read_text().split("\n")
    cm = read_json(mdir / "ro" / "cell_map.json")
    by_line: dict[int, list] = {}
    for c in cm:
        by_line.setdefault(c["log_line"], []).append(c)
        assert c["display"] in log_lines[c["log_line"] - 1]
        assert c["snapshot_sources"]["table_csv"]["sha256"]
        if c["record"] and c["record"].startswith("m:"):
            src = c["original_sources"][0]
            assert src["path"].startswith("results/") and sha256_file(study.abs(src["path"])) == src["sha256"]
    sec2 = "\n".join(log_lines).split("## 2. Raw Numeric Data")[1].split("## 3.")[0]
    start = "\n".join(log_lines).split("\n").index("## 2. Raw Numeric Data") + 1
    for i, line in enumerate(sec2.split("\n")):
        lineno = start + i
        if line.startswith("|") and not set(line.replace("|", "").strip()) <= {"-", " "} and re.search(r"\d", line):
            cells = [x.strip() for x in line.strip("|").split("|")]
            numeric = [x for x in cells if re.fullmatch(r"-?\d+(\.\d+)?", x)]
            assert len(by_line.get(lineno, [])) >= len(numeric), f"unmapped numeric cells on log line {lineno}"
    em = read_json(mdir / "ro" / "export_manifest.json")
    assert em["snapshot_id"] == snap.id and em["paperorchestra"]["commit"]


def test_repeat_export_is_idempotent_and_never_overwrites(exported):
    study, exp, snap, ms, _ = exported
    before = {str(f): sha256_file(f) for f in iter_files(study.manuscript_dir(ms))}
    ms2, created, rep = po.export(study, snap.id)
    assert ms2 == ms and not created and "nothing overwritten" in rep["note"]
    assert before == {str(f): sha256_file(f) for f in iter_files(study.manuscript_dir(ms))}
    assert len(list(study.p("manuscript").glob("ms-*"))) == 1


def test_validation_failure_publishes_nothing(po_study, monkeypatch):
    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    real = po.build_experimental_log

    def leaky(study, s):
        text, cm, om = real(study, s)
        return text.replace("## 3. Qualitative Observations", "## 3. Qualitative Observations\n\n* See Table 1."), cm, om

    monkeypatch.setattr(po, "build_experimental_log", leaky)
    with pytest.raises(ValidationFailed) as ei:
        po.export(po_study, snap.id)
    assert ei.value.details["strict_log"] or ei.value.details["failed_upstream_checks"]
    assert not list(po_study.p("manuscript").glob("ms-*")) and not list(po_study.p("manuscript").glob(".staging-*"))


def test_internal_draft_guidelines_invent_nothing(exported):
    study, exp, snap, ms, _ = exported
    g = (study.manuscript_dir(ms) / "workspace" / "inputs" / "conference_guidelines.md").read_text()
    t = (study.manuscript_dir(ms) / "workspace" / "inputs" / "template.tex").read_text()
    assert "Internal Article Draft" in g and "no venue configured" in g
    assert "not configured" in g and not re.search(r"\b20\d\d-\d\d-\d\d\b", g)  # no invented deadline date
    assert "Author information not configured" in t and "Internal draft" in t


def test_venue_template_is_copied_verbatim(po_study):
    from researchorchestra.config import VenueSection, save_config
    from researchorchestra.project import Study

    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    tpl = "\\documentclass{article}\n% VENUE TEMPLATE\n\\begin{document}\n\\section{Intro}\n\\end{document}\n"
    gl = "# Venue X guidelines\nPage limit: 8 pages. Submission deadline is set by the venue.\nAnonymous.\n"
    (po_study.root / "venue").mkdir()
    (po_study.root / "venue" / "t.tex").write_text(tpl)
    (po_study.root / "venue" / "g.md").write_text(gl)
    po_study.config.manuscript.venue = VenueSection(name="Venue X", template="venue/t.tex", guidelines="venue/g.md")
    save_config(po_study.root, po_study.config)
    s = Study(po_study.root)
    ms, _, _ = po.export(s, snap.id)
    ws = s.manuscript_dir(ms) / "workspace" / "inputs"
    assert (ws / "template.tex").read_text() == tpl and (ws / "conference_guidelines.md").read_text() == gl
