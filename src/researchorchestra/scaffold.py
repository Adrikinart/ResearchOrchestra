"""Study initialization (``ro init``).

Creates the study layout, renders CLAUDE.md, project skills, agents and reference docs, records the
initial budget decision, and installs pinned upstream integrations project-locally. Existing files
are preserved: an existing CLAUDE.md gets a marked import block (with a backup), existing skills or
agents with the same name are left untouched and reported, and `.claude/settings*.json` is never
written.
"""

from __future__ import annotations

import shutil
import uuid
from importlib import resources
from pathlib import Path
from typing import Any

import jinja2
import yaml

from researchorchestra import SCHEMA_VERSION, __version__
from researchorchestra.config import (
    CONFIG_FILE,
    ExecutionSection,
    ProjectSection,
    StudyConfig,
    save_config,
)
from researchorchestra.errors import ROError
from researchorchestra.governance import accept_budget
from researchorchestra.project import RO_DIR, Study
from researchorchestra.schemas.records import Project
from researchorchestra.util import atomic_write_text, utcnow

STUDY_DIRS = [
    "research/questions", "research/hypotheses", "research/protocols", "research/literature",
    "research/analysis", "src", "configs", "data/manifests", "experiments", "results", "evidence",
    "manuscript", "reviews/findings", "reviews/proposals", "reviews/decisions", "reviews/incoming",
]
SKILLS = ["research-init", "research-plan", "research-implement", "research-experiment", "research-analyze",
          "research-export", "research-write", "research-review", "research-status", "research-task"]
AGENTS = ["orchestrator", "experiment-engineer", "methodology-reviewer", "manuscript-reviewer"]
IMPORT_BEGIN = "<!-- researchorchestra:begin -->"
IMPORT_END = "<!-- researchorchestra:end -->"


def _templates() -> Path:
    return Path(str(resources.files("researchorchestra").joinpath("templates")))


def _env() -> jinja2.Environment:
    return jinja2.Environment(loader=jinja2.FileSystemLoader(str(_templates())), keep_trailing_newline=True,
                              undefined=jinja2.StrictUndefined, autoescape=False)


def load_profile(name: str) -> dict[str, Any]:
    p = Path(str(resources.files("researchorchestra.resources").joinpath("profiles", f"{name}.yaml")))
    if not p.exists():
        raise ROError(f"unknown profile {name}", hint="generic-ml | vision-attention")
    return yaml.safe_load(p.read_text())


def init_study(path: Path, name: str | None = None, profile: str = "generic-ml", python: str | None = None,
               researcher: str = "invoking user (ro init defaults)", install_integrations: bool = True) -> dict:
    root = path.resolve()
    if (root / CONFIG_FILE).exists():
        raise ROError(f"{root} is already a ResearchOrchestra study",
                      hint="use `ro doctor` / `ro integrations install --upgrade` instead of re-initializing")
    root.mkdir(parents=True, exist_ok=True)
    prof = load_profile(profile)
    report: dict[str, Any] = {"study": str(root), "created": [], "preserved": [], "skipped": [], "warnings": []}
    for d in STUDY_DIRS:
        p = root / d
        if p.exists():
            report["preserved"].append(d)
        p.mkdir(parents=True, exist_ok=True)
    import sys

    project_id = f"prj-{uuid.uuid4().hex[:10]}"
    cfg = StudyConfig(
        project=ProjectSection(id=project_id, name=name or root.name, profile=profile),
        execution=ExecutionSection(python=python or sys.executable),
        profile_settings={k: v for k, v in prof.items() if k not in ("profile",)},
    )
    save_config(root, cfg)
    report["created"].append(CONFIG_FILE)
    ro = root / RO_DIR
    (ro / "reference").mkdir(parents=True, exist_ok=True)
    (ro / "tasks").mkdir(exist_ok=True)
    env = _env()
    ctx = {"name": cfg.project.name, "profile": profile, "version": __version__, "schema_version": SCHEMA_VERSION,
           "max_seeds": cfg.budget.max_seeds_per_condition}
    for ref in ("scientific-policy", "data-contracts", "handoff-protocol"):
        atomic_write_text(ro / "reference" / f"{ref}.md", env.get_template(f"reference/{ref}.md.j2").render(**ctx))
    claude_text = env.get_template("study/CLAUDE.md.j2").render(**ctx)
    claude = root / "CLAUDE.md"
    if claude.exists():
        backup = ro / "backup"
        backup.mkdir(exist_ok=True)
        shutil.copy2(claude, backup / f"CLAUDE.md.{utcnow().replace(':', '')}.orig")
        atomic_write_text(ro / "CLAUDE.researchorchestra.md", claude_text)
        existing = claude.read_text()
        if IMPORT_BEGIN not in existing:
            atomic_write_text(claude, existing.rstrip("\n") + f"\n\n{IMPORT_BEGIN}\n@{RO_DIR}/CLAUDE.researchorchestra.md\n"
                              f"{IMPORT_END}\n")
        report["preserved"].append("CLAUDE.md (appended a marked @import block; original backed up)")
    else:
        atomic_write_text(claude, claude_text)
        report["created"].append("CLAUDE.md")
    skills_dir = root / ".claude" / "skills"
    for s in SKILLS:
        dst = skills_dir / s
        if dst.exists():
            report["skipped"].append(f".claude/skills/{s} (exists; left untouched)")
            continue
        shutil.copytree(_templates() / "skills" / s, dst)
        report["created"].append(f".claude/skills/{s}")
    agents_dir = root / ".claude" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    for a in AGENTS:
        dst = agents_dir / f"{a}.md"
        if dst.exists():
            report["skipped"].append(f".claude/agents/{a}.md (exists; left untouched)")
            continue
        shutil.copy2(_templates() / "agents" / f"{a}.md", dst)
        report["created"].append(f".claude/agents/{a}.md")
    gi = root / ".gitignore"
    lines = ["# ResearchOrchestra", ".researchorchestra/lock", "*.ckpt", "*.pt", "*.pth", "data/raw/", ""]
    if not gi.exists():
        atomic_write_text(gi, "\n".join(lines))
        report["created"].append(".gitignore")
    else:
        report["preserved"].append(".gitignore")
    study = Study(root)
    st0 = study.state.initialize(project_id)
    del st0
    proj = Project(id=project_id, name=cfg.project.name, created_at=utcnow(), profile=profile,
                   researchorchestra_version=__version__)
    study.save_json(ro / "project.json", proj)
    with study.state.transaction("ro init", "record initial budget") as st:
        accept_budget(study, st, decided_by=researcher,
                      rationale="initial budget accepted at study initialization (ResearchOrchestra defaults: CPU, "
                                "sequential, <=3 seeds, no downloads, short timeouts)")
    if install_integrations:
        from researchorchestra.upstream import install_into_study

        try:
            inst = install_into_study(root)
            report["integrations"] = inst
            with study.state.transaction("ro init", "record integration revisions") as st:
                for k, v in inst.items():
                    if v.get("commit"):
                        st.integration_revisions[k] = v["commit"]
        except ROError as exc:
            report["integrations"] = {"error": exc.message, "hint": exc.hint}
            report["warnings"].append("integrations not installed: " + exc.message)
    else:
        report["integrations"] = {"skipped": "install later with `ro integrations install`"}
    return report
