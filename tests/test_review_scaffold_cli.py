"""Offline tests: review findings and proposals, study scaffolding, task packets, CLI behaviour."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
import yaml

from conftest import setup_toy, toy_definition
from researchorchestra.errors import PolicyViolation, ROError
from researchorchestra.project import Study
from researchorchestra.review import create_proposal, decide_proposal, import_findings
from researchorchestra.runs import execute_experiment
from researchorchestra.scaffold import AGENTS, SKILLS, init_study
from researchorchestra.util import atomic_write_text, dump_yaml

RO = [sys.executable, "-m", "researchorchestra.cli"]


def _finding(study, tmp_path):
    f = tmp_path / "f.yaml"
    f.write_text(dump_yaml({"findings": [{"severity": "major", "category": "generalization",
                                          "text": "single data draw", "rationale": "seeds vary init only"}]}))
    return import_findings(study, f, "methodology pass 1", "reviewer", "agent")


def _proposal(tmp_path, **kw):
    body = {"title": "repeat over draws", "motivating_findings": ["F-001"], "hypothesis": "sign holds",
            "comparison": "base vs var", "datasets_splits": "new draws", "metrics": ["score"],
            "estimated_resources": {"cpu_seconds": {"estimate": 10, "low": 5, "high": 40, "unit": "CPU seconds"}},
            "resource_uncertainty_note": "scaled from recorded runs", "expected_artifacts": ["snapshot"], **kw}
    p = tmp_path / "p.yaml"
    p.write_text(dump_yaml(body))
    return p


def test_findings_import_is_idempotent(study, tmp_path):
    assert [f.id for f in _finding(study, tmp_path)] == ["F-001"]
    assert _finding(study, tmp_path) == []
    assert study.findings()[0].label == "judgment"


def test_proposal_never_executes_until_accepted(study, tmp_path):
    exp = setup_toy(study, toy_definition(seeds=[0]))
    _finding(study, tmp_path)
    draft = toy_definition(seeds=[1])
    prop = create_proposal(study, _proposal(tmp_path, draft_definition=draft))
    assert prop.status == "proposed" and len(study.definitions()) == 1
    assert study.attempts(exp) == []
    res = decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "worth checking")
    new = res["experiment"]
    assert new == "exp-002" and study.definition(new).origin["proposal"] == prop.id
    assert study.attempts(new) == []  # acceptance creates a definition; it does not run it
    assert (study.p("reviews") / "decisions" / f"{res['decision']}.yaml").exists()


def test_protected_proposal_needs_researcher(study, tmp_path):
    setup_toy(study, toy_definition(seeds=[0]))
    _finding(study, tmp_path)
    prop = create_proposal(study, _proposal(tmp_path, changes_protected_protocol=True))
    with pytest.raises(PolicyViolation):
        decide_proposal(study, prop.id, "accepted", "an agent", "agent", "looks fine")
    res = decide_proposal(study, prop.id, "accepted", "Researcher", "researcher", "agreed change")
    assert "needs_definition" in res["status"]
    with pytest.raises(ROError):
        execute_experiment(study, res["experiment"])  # no runnable definition exists


def test_init_preserves_existing_instructions_and_settings(tmp_path):
    root = tmp_path / "existing"
    (root / ".claude" / "skills" / "research-plan").mkdir(parents=True)
    (root / ".claude" / "skills" / "research-plan" / "SKILL.md").write_text("---\nname: research-plan\n"
                                                                             "description: mine\n---\nmine\n")
    (root / ".claude" / "settings.json").write_text('{"permissions": {"allow": []}}')
    (root / "CLAUDE.md").write_text("# My project\nKeep this.\n")
    rep = init_study(root, python=sys.executable, install_integrations=False)
    assert (root / "CLAUDE.md").read_text().startswith("# My project\nKeep this.\n")
    assert "@.researchorchestra/CLAUDE.researchorchestra.md" in (root / "CLAUDE.md").read_text()
    assert list((root / ".researchorchestra" / "backup").glob("CLAUDE.md.*.orig"))
    assert "mine" in (root / ".claude/skills/research-plan/SKILL.md").read_text()
    assert any("research-plan" in s for s in rep["skipped"])
    assert (root / ".claude" / "settings.json").read_text() == '{"permissions": {"allow": []}}'


def test_generated_skills_and_agents_have_valid_frontmatter(study):
    for s in SKILLS:
        text = (study.root / ".claude" / "skills" / s / "SKILL.md").read_text()
        fm = yaml.safe_load(text.split("---")[1])
        assert fm["name"] == s and len(fm["description"]) > 40
        for section in ("## Purpose", "## Required inputs", "## CLI operations", "## Upstream workflow reference",
                        "## Expected artifacts", "## Completion checks", "## Recovery"):
            assert section in text, (s, section)
    for a in AGENTS:
        fm = yaml.safe_load((study.root / ".claude" / "agents" / f"{a}.md").read_text().split("---")[1])
        assert fm["name"] == a and fm["description"] and fm["tools"]
    assert len((study.root / "CLAUDE.md").read_text().splitlines()) < 60


def test_cli_init_status_and_exit_codes(tmp_path):
    root = tmp_path / "cli-study"
    r = subprocess.run([*RO, "init", str(root), "--no-integrations", "--json"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    st = subprocess.run([*RO, "-C", str(root), "status", "--json"], capture_output=True, text=True)
    assert st.returncode == 0 and json.loads(st.stdout)["experiments"] == []
    q = subprocess.run([*RO, "-C", str(root), "question", "add", "--text", "Q?"], capture_output=True, text=True)
    assert q.returncode == 0 and "recorded q-001" in q.stdout
    tp = subprocess.run([*RO, "-C", str(root), "task", "prepare", "plan", "q-001"], capture_output=True, text=True)
    assert tp.returncode == 0 and "prepared task T-0001" in tp.stdout
    assert "awaiting_agent" in tp.stdout
    tc = subprocess.run([*RO, "-C", str(root), "task", "complete", "T-0001"], capture_output=True, text=True)
    assert tc.returncode == 2 and "required output missing" in tc.stdout  # nothing produced -> not completed
    s = Study(root)
    assert s.task("T-0001").status == "failed_validation"
    bad = subprocess.run([*RO, "-C", str(root), "run", "exp-999", "--json"], capture_output=True, text=True)
    assert bad.returncode == 1 and json.loads(bad.stdout)["error"] == "ROError"


def test_analysis_task_rejects_untraceable_numbers(study):
    from researchorchestra.evidence import freeze
    from researchorchestra.research_tasks import prepare
    from researchorchestra.tasks import complete_task

    exp = setup_toy(study)
    execute_experiment(study, exp)
    snap, _ = freeze(study, [exp])
    t = prepare(study, "analyze", snap.id)
    out = study.abs(t.related["output"])
    atomic_write_text(out, "## Interpretation\nThe variant mean was 0.505 versus 1.005; a 49.75% reduction.\n")
    rep = complete_task(study, t.id)
    assert not rep["passed"] and any("49.75" in p for p in rep["problems"])
    atomic_write_text(out, "## Interpretation (labeled)\nThe variant mean was 0.505 versus 1.005.\n")
    t2 = study.task(t.id)
    assert t2.status == "failed_validation"
    assert complete_task(study, t.id)["passed"]


def test_ideation_packet_carries_topic_and_creates_workspace(study, tmp_path):
    from researchorchestra.adapters.nanoresearch import prepare_stage
    from researchorchestra.research import add_question

    add_question(study, "Do JEPA features improve scanpath prediction? (test topic)")
    ws = tmp_path / "nr-ws" / "topic-a"
    t = prepare_stage(study, "ideation", ws)
    assert ws.is_dir() and t.related["topic"].startswith("Do JEPA features")
    md = (study.tasks_dir / t.id / "TASK.md").read_text()
    assert "Research topic (from the study, use verbatim): Do JEPA features" in md
    with pytest.raises(ROError):
        prepare_stage(study, "planning", tmp_path / "missing-ws")


def test_doctor_reports_service_env_names_never_values(study, monkeypatch):
    from researchorchestra.status import doctor

    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "s2-secret-value-123")
    rep = doctor(study)
    chk = next(c for c in rep["checks"] if c["check"].startswith("external-service"))
    assert "SEMANTIC_SCHOLAR_API_KEY" in chk["detail"]["set"]
    assert "s2-secret-value-123" not in json.dumps(rep)


@pytest.mark.upstream
def test_write_packet_states_external_service_policy(po_study):
    from conftest import setup_toy
    from researchorchestra.adapters.paperorchestra import export
    from researchorchestra.evidence import freeze

    exp = setup_toy(po_study)
    execute_experiment(po_study, exp)
    snap, _ = freeze(po_study, [exp])
    _, _, rep = export(po_study, snap.id)
    md = (po_study.tasks_dir / rep["task"] / "TASK.md").read_text()
    assert "PaperBanana is not approved" in md and "SEMANTIC_SCHOLAR_API_KEY" in md
    assert "never let an image model draw numbers" in md


def test_cli_version_flag():
    r = subprocess.run([*RO, "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == __import__("researchorchestra").__version__


def test_task_packet_reused_only_when_identical_and_superseded_when_changed(study):
    from researchorchestra.tasks import complete_task, create_task

    kw = dict(kind="test.kind", title="test packet", stage_item="agent:test")
    t1 = create_task(study, body="services: PaperBanana not approved", **kw)
    assert create_task(study, body="services: PaperBanana not approved", **kw).id == t1.id
    t2 = create_task(study, body="services: PaperBanana approved", **kw)
    assert t2.id != t1.id and t2.related["supersedes_task"] == t1.id
    old = study.task(t1.id)
    assert old.status == "superseded" and old.completion["superseded_by"] == t2.id
    assert (study.tasks_dir / t1.id / "TASK.md").read_text().startswith(f"> **SUPERSEDED by {t2.id}")
    assert "packet_digest" not in (study.tasks_dir / t2.id / "TASK.md").read_text()
    assert complete_task(study, t1.id)["status"] == "superseded"
    assert study.state.read().items["agent:test"].task_id == t2.id


def test_interpreter_paths_expand_user():
    from researchorchestra.config import ExecutionSection, ManuscriptSection

    assert not ManuscriptSection(paperbanana_python="~/pb/.venv/bin/python").paperbanana_python.startswith("~")
    assert not ExecutionSection(python="~/env/bin/python").python.startswith("~")
    assert ExecutionSection(python="python3").python == "python3"


@pytest.mark.upstream
def test_paperbanana_checks_report_key_names_never_values(po_study, tmp_path, monkeypatch):
    """A constructed PaperBanana tree (module stubs only) stands in for the real clone."""
    from researchorchestra.adapters.paperorchestra import paperbanana_checks
    from researchorchestra.util import read_yaml

    pb = tmp_path / "PaperBanana"
    for rel, text in {"utils/__init__.py": "", "utils/paperviz_processor.py": "",
                      "agents/__init__.py": "", "agents/visualizer_agent.py": "class VisualizerAgent: pass\n",
                      "configs/model_config.yaml": "defaults:\n  main_model_name: gemini-main\n"
                                                   "  image_gen_model_name: gemini-image\napi_keys:\n"
                                                   "  google_api_key: ''\n"}.items():
        atomic_write_text(pb / rel, text)
    cfg_path = po_study.root / "researchorchestra.yaml"
    cfg = read_yaml(cfg_path)
    cfg["budget"]["paid_services"] = ["paperbanana"]
    cfg["manuscript"].update(figure_backend="paperbanana", paperbanana_python=sys.executable)
    atomic_write_text(cfg_path, dump_yaml(cfg))
    st = Study(po_study.root)
    for k in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "PAPERBANANA_MAIN_MODEL", "PAPERBANANA_IMAGE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PAPERBANANA_PATH", str(pb))

    def find(checks, needle):
        return next(c for c in checks if needle in c["check"])

    checks = paperbanana_checks(st)
    assert find(checks, "approved in budget.paid_services")["ok"]
    assert find(checks, "--check-backend")["ok"]
    assert find(checks, "modules import")["ok"]
    assert not find(checks, "main model `gemini-main`")["ok"]
    assert not find(checks, "image model `gemini-image`")["ok"]
    assert find(checks, "PaperBananaBench diagram references")["warning"]

    monkeypatch.setenv("GOOGLE_API_KEY", "g-secret-value-123")
    monkeypatch.setenv("PAPERBANANA_IMAGE_MODEL", "some-unknown-model")
    raw = paperbanana_checks(st)
    assert find(raw, "main model `gemini-main`")["detail"] == ["GOOGLE_API_KEY (environment)"]
    assert find(raw, "image model `some-unknown-model`")["warning"]
    assert "g-secret-value-123" not in json.dumps(raw)


def test_packet_service_text_when_paperbanana_approved(study):
    from researchorchestra.adapters.paperorchestra import external_services_text
    from researchorchestra.util import read_yaml

    cfg_path = study.root / "researchorchestra.yaml"
    cfg = read_yaml(cfg_path)
    cfg["budget"]["paid_services"] = ["paperbanana"]
    cfg["manuscript"].update(figure_backend="paperbanana", paperbanana_python="/opt/pb/.venv/bin/python")
    atomic_write_text(cfg_path, dump_yaml(cfg))
    text = external_services_text(Study(study.root))
    assert "PaperBanana is approved" in text and "--task diagram" in text
    assert "All 5 attempts failed" in text and "discard the image" in text
    assert "never let an image model draw numbers" in text


def test_log_scrubbing_and_header_rows_with_digits():
    """Found in a live export: a metric named ECE-15 and a citation in a metric definition."""
    from researchorchestra.adapters.paperorchestra import LOG_HEADINGS, scrub_log_text, strict_log_checks

    prose = "* **Evaluation Metrics:** ECE-15 = binned ECE (Guo et al., 2017, Eq. 3); see https://example.org/x."
    log = "\n".join(["# Experimental Log", "", LOG_HEADINGS[0], "", prose, "", LOG_HEADINGS[1], "",
                     "| Condition | ECE-15 (mean) |", "|---|---|", "| base | 0.0857 |", "", LOG_HEADINGS[2], ""])
    cleaned, n = scrub_log_text(log)
    assert n == 2 and "et al." not in cleaned and "https://" not in cleaned
    problems = strict_log_checks(cleaned, [{"log_line": 11}])
    assert problems == []  # header row "ECE-15 (mean)" is not a data row
    assert any("log line 11" in p for p in strict_log_checks(cleaned, []))  # data rows still need cell-map entries


def test_log_scrubbing_table_labels_and_figure_references():
    """Found in a live export: a condition label 'Wang et al. 2018' in table rows, and 'the Fig. 15 CNN' of a cited
    work in a metric definition."""
    from researchorchestra.adapters.paperorchestra import LOG_HEADINGS, scrub_log_text, strict_log_checks

    prose = "* **Evaluation Metrics:** b3 = CC of B3, Wang et al.'s model: the Fig. 15 CNN on normal renders."
    row = "| Wang et al. 2018 (16 objects) | baseline | 37.85 |"
    log = "\n".join(["# Experimental Log", "", LOG_HEADINGS[0], "", prose, "", LOG_HEADINGS[1], "",
                     "| Condition | Role | PSNR (mean) |", "|---|---|---|", row, "", LOG_HEADINGS[2], ""])
    cleaned, n = scrub_log_text(log)
    lines = cleaned.split("\n")
    assert n == 3 and "et al." not in cleaned and "Fig. 15" not in cleaned
    assert lines[10] == "| Wang 2018 (16 objects) | baseline | 37.85 |"   # same line, same columns, value unchanged
    assert strict_log_checks(cleaned, [{"log_line": 11}]) == []   # log lines count from 1
