"""A pinned upstream check that runs past its time limit is recorded as timed out; it does not abort the audit."""

from __future__ import annotations

import pytest

from researchorchestra.adapters import paperorchestra as po


def test_run_script_reports_timeout(tmp_path):
    script = tmp_path / "slow.py"
    script.write_text("import sys, time\nprint('started', flush=True)\ntime.sleep(30)\n")
    res = po.run_script([str(script)], timeout=1)
    assert res["timed_out"] is True and res["exit_code"] is None and res["timeout_seconds"] == 1
    assert "killed after 1 s" in res["stderr"]


def test_run_script_reports_normal_exit(tmp_path):
    script = tmp_path / "ok.py"
    script.write_text("print('fine')\n")
    res = po.run_script([str(script)], timeout=30)
    assert res["timed_out"] is False and res["exit_code"] == 0 and "fine" in res["stdout"]


@pytest.mark.upstream
def test_audit_records_timed_out_upstream_check(po_study, monkeypatch):
    from conftest import setup_toy
    from fixture_manuscript import write_fixture_manuscript
    from researchorchestra import claims
    from researchorchestra.adapters.paperorchestra import export
    from researchorchestra.evidence import freeze
    from researchorchestra.runs import execute_experiment

    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    ms_id, _, _ = export(po_study, snap.id)
    write_fixture_manuscript(po_study, ms_id)
    assert po_study.config.manuscript.upstream_check_timeout_seconds == 1800

    real = claims.run_script

    def fake(argv, cwd=None, timeout=300):
        if "numeric_consistency" in str(argv[0]):
            return {"argv": argv, "exit_code": None, "timed_out": True, "timeout_seconds": timeout,
                    "stdout": "", "stderr": "[ro] killed"}
        return real(argv, cwd=cwd, timeout=timeout)

    monkeypatch.setattr(claims, "run_script", fake)
    rep = claims.audit_claims(po_study, ms_id, run_upstream=True)
    num = rep["upstream"]["numeric_consistency"]
    assert num["timed_out"] is True and num["exit_code"] is None and num["timeout_seconds"] == 1800
    assert num["interpretation"].startswith("timed out")
    assert rep["upstream"]["claim_evidence_gate"]["timed_out"] is False
    assert rep["summary"]  # the audit completed and was recorded
