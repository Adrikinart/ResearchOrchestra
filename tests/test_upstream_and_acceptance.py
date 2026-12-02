"""Upstream pin checks (local checkouts, no network) and the end-to-end acceptance command."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from conftest import requires_upstream
from researchorchestra.upstream import (
    PAPERORCHESTRA_STUDY_SKILLS,
    checkout_path,
    compatibility_checks,
    load_lock,
    status,
    verify_study_install,
)


@pytest.mark.upstream
@requires_upstream
@pytest.mark.parametrize("name", ["nanoresearch", "paperorchestra"])
def test_checkout_matches_lock_and_interfaces_hold(name):
    lock = load_lock()["upstreams"][name]
    st = status(name)
    assert st["ok"] and st["head"] == lock["commit"] and len(lock["commit"]) == 40
    assert lock["license"]["spdx"] == "MIT" and lock["license"]["sha256"]
    checks = compatibility_checks(name, checkout_path(name))
    assert checks and all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]


@pytest.mark.upstream
def test_installed_skill_trees_are_complete_and_tamper_evident(po_study):
    for s in PAPERORCHESTRA_STUDY_SKILLS:
        assert (po_study.root / ".claude" / "skills" / s).is_dir()
    assert not (po_study.root / ".claude" / "skills" / "agent-research-aggregator").exists()
    assert (po_study.ro_dir / "vendor" / "paperorchestra" / "LICENSE").read_text().startswith("MIT License")
    v = verify_study_install(po_study.root)
    assert v["paperorchestra"]["matches_lock"] and not v["paperorchestra"]["problems"]
    f = po_study.root / ".claude" / "skills" / "paper-orchestra" / "SKILL.md"
    f.write_text(f.read_text() + "\nlocal edit\n")
    assert "modified .claude/skills/paper-orchestra/SKILL.md" in verify_study_install(po_study.root)["paperorchestra"]["problems"]


@pytest.mark.acceptance
@requires_upstream
def test_cpu_demo_acceptance(tmp_path):
    """Integration acceptance: runs the synthetic CPU demonstration via the CLI and checks artifacts."""
    out = subprocess.run([sys.executable, "-m", "researchorchestra.cli", "demo", "run", str(tmp_path / "demo"),
                          "--json"], capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-3000:]
    rep = json.loads(out.stdout)
    assert rep["checks_passed"] == rep["checks_total"] >= 20
    assert all(s["ok"] for s in rep["steps"])
    again = subprocess.run([sys.executable, "-m", "researchorchestra.cli", "demo", "check", str(tmp_path / "demo")],
                           capture_output=True, text=True, timeout=300)
    assert again.returncode == 0, again.stdout
