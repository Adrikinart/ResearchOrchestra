"""Adapter path: CONSTRUCTED NanoResearch fixture -> import -> evidence -> PaperOrchestra export.

Uses the pinned upstream PaperOrchestra scripts locally. The fixture is constructed from the verified
NanoResearch schema; it is not the output of a real NanoResearch run.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from researchorchestra.adapters.nanoresearch import import_workspace
from researchorchestra.adapters.paperorchestra import export
from researchorchestra.errors import ValidationFailed
from researchorchestra.evidence import freeze
from researchorchestra.runs import exclude_attempt, preflight

pytestmark = pytest.mark.upstream
FX = Path(__file__).parent / "fixtures" / "nanoresearch" / "python_v11"


def test_imported_evidence_exports_truthfully(po_study):
    rep = import_workspace(po_study, FX)
    assert rep["changed"]
    exp = po_study.definitions()[0].id
    assert any("imported from NanoResearch" in p for p in preflight(po_study, po_study.definition(exp)))
    with pytest.raises(ValidationFailed):
        freeze(po_study, [exp])  # the failed upstream run blocks until a researcher excludes it
    failed = [a for a in po_study.attempts(exp) if a.status == "failed"]
    for a in failed:
        exclude_attempt(po_study, exp, a.id, "failed upstream; no measurement", "Researcher")
    snap, _ = freeze(po_study, [exp])
    ms, created, _ = export(po_study, snap.id)
    assert created
    log = (po_study.manuscript_dir(ms) / "workspace" / "inputs" / "experimental_log.md").read_text()
    assert "We ran" not in log  # ResearchOrchestra did not execute imported runs
    assert "imported as historical records" in log and "not recorded" in log
    assert "missing" in log  # absent values stay explicit, never zero
    assert not re.search(r"\|\s*0\.0+\s*\|", log)
    assert any("imported historical" in lim for lim in snap.limitations)
