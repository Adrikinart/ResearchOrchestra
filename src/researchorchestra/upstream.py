"""Pinned upstream checkouts (NanoResearch, PaperOrchestra) and their project-local
installation into studies.

* ``resources/upstream.lock.json`` records URL, full commit SHA, license file hash and
  hashes of every upstream file whose interface ResearchOrchestra depends on.
* Checkouts live outside the package (``RO_UPSTREAM_DIR`` or ``<repo>/upstream``) and are
  never edited. ``ro upstream sync`` checks out exactly the locked commit.
* ``ro upstream update`` is explicit: it checks out a new ref, re-runs compatibility
  checks and only rewrites the lock with ``--accept``.
* Studies receive complete copies of the pinned PaperOrchestra skill trees (including
  ``skills/shared``) under ``.claude/skills/`` plus a VENDOR.json manifest and the
  upstream LICENSE. NanoResearch instruction files are vendored as read-only reference
  material (not as invocable commands) because their default execution path (SLURM,
  unbounded installs) is outside V1's execution policy.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path
from typing import Any

from researchorchestra.errors import ROError, UpstreamUnavailableError
from researchorchestra.util import atomic_write_json, digest_obj, iter_files, sha256_file, utcnow

LOCK_RESOURCE = "upstream.lock.json"

PAPERORCHESTRA_STUDY_SKILLS = [
    "paper-orchestra", "outline-agent", "plotting-agent", "literature-review-agent",
    "section-writing-agent", "content-refinement-agent", "claim-evidence-audit", "shared",
]
# Deliberately not installed into studies:
#   agent-research-aggregator: scans agent cache/history directories (outside V1 evidence policy)
#   paper-writing-bench, paper-autoraters: benchmarking utilities, not part of the study workflow
NOT_INSTALLED = {
    "agent-research-aggregator": "scans agent histories/cache directories; ResearchOrchestra exports inputs from evidence snapshots instead",
    "paper-writing-bench": "benchmark construction utility, not needed for study manuscripts",
    "paper-autoraters": "optional benchmark scoring, not a release gate",
}

NANORESEARCH_REFERENCE_FILES = [
    "LICENSE", "CLAUDE.md",
    ".claude/commands/ideation.md", ".claude/commands/planning.md", ".claude/commands/experiment.md",
    ".claude/commands/analysis.md", ".claude/commands/status.md", ".claude/commands/resume.md",
    ".claude/commands/research.md", ".claude/commands/review.md", ".claude/commands/writing.md",
]


def lock_path() -> Path:
    return Path(str(resources.files("researchorchestra.resources").joinpath(LOCK_RESOURCE)))


def load_lock() -> dict[str, Any]:
    return json.loads(lock_path().read_text(encoding="utf-8"))


def upstream_root() -> Path:
    env = os.environ.get("RO_UPSTREAM_DIR")
    if env:
        return Path(env).expanduser().resolve()
    pkg = Path(__file__).resolve()
    repo = pkg.parents[2]
    if (repo / "pyproject.toml").exists() and (repo / "src" / "researchorchestra").exists():
        return repo / "upstream"
    return Path.home() / ".local" / "share" / "researchorchestra" / "upstream"


def checkout_path(name: str, lock: dict | None = None) -> Path:
    lock = lock or load_lock()
    return upstream_root() / lock["upstreams"][name]["checkout_dirname"]


def _git(path: Path, *args: str, check: bool = False, timeout: int = 300) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=timeout)
    if check and res.returncode != 0:
        raise ROError(f"git {' '.join(args)} failed in {path}: {res.stderr.strip()}")
    return res


def verify_files(root: Path, expected: dict[str, str]) -> dict[str, str]:
    out = {}
    for rel, sha in expected.items():
        p = root / rel
        if not p.is_file():
            out[rel] = "missing"
        elif sha256_file(p) != sha:
            out[rel] = "changed"
        else:
            out[rel] = "ok"
    return out


def status(name: str) -> dict[str, Any]:
    lock = load_lock()
    entry = lock["upstreams"][name]
    path = checkout_path(name, lock)
    info: dict[str, Any] = {"name": name, "url": entry["url"], "locked_commit": entry["commit"],
                            "checkout": str(path), "present": path.is_dir()}
    if not path.is_dir():
        info["ok"] = False
        info["problem"] = "checkout missing; run `ro upstream sync`"
        return info
    head = _git(path, "rev-parse", "HEAD")
    info["head"] = head.stdout.strip() if head.returncode == 0 else None
    dirty = _git(path, "status", "--porcelain", "--untracked-files=no")
    info["dirty"] = bool(dirty.stdout.strip())
    vf = verify_files(path, entry["verified_files"])
    info["verified_files"] = {k: v for k, v in vf.items() if v != "ok"} or "all ok"
    info["ok"] = info["head"] == entry["commit"] and not info["dirty"] and all(v == "ok" for v in vf.values())
    if info["head"] != entry["commit"]:
        info["problem"] = "checkout is not at the locked commit; run `ro upstream sync`"
    return info


def sync(name: str) -> dict[str, Any]:
    lock = load_lock()
    entry = lock["upstreams"][name]
    path = checkout_path(name, lock)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(["git", "clone", "--quiet", entry["url"], str(path)], capture_output=True, text=True,
                             timeout=600)
        if res.returncode != 0:
            raise UpstreamUnavailableError(f"could not clone {entry['url']}: {res.stderr.strip()}",
                                           hint="check network access or set RO_UPSTREAM_DIR to an existing checkout")
    if _git(path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise ROError(f"upstream checkout {path} has local modifications; refusing to change it",
                      hint="upstream checkouts must not be edited; stash or re-clone")
    if _git(path, "cat-file", "-e", f"{entry['commit']}^{{commit}}").returncode != 0:
        _git(path, "fetch", "--quiet", "origin", check=True)
    _git(path, "checkout", "--quiet", "--detach", entry["commit"], check=True)
    return status(name)


# ------------------------------------------------------------------ compatibility checks


def _script_help(script: Path) -> str:
    res = subprocess.run([sys.executable, "-I", str(script), "--help"], capture_output=True, text=True, timeout=60)
    return res.stdout + res.stderr


def compatibility_checks(name: str, root: Path) -> list[dict[str, Any]]:
    """Behavioral checks of the upstream interfaces ResearchOrchestra relies on."""
    checks: list[dict[str, Any]] = []

    def add(check: str, ok: bool, detail: str = ""):
        checks.append({"check": check, "ok": bool(ok), "detail": detail})

    if name == "paperorchestra":
        s = root / "skills" / "paper-orchestra" / "scripts"
        for skill in PAPERORCHESTRA_STUDY_SKILLS:
            p = root / "skills" / skill
            add(f"skill tree present: skills/{skill}", p.is_dir())
        h = _script_help(s / "init_workspace.py") if (s / "init_workspace.py").exists() else ""
        add("init_workspace.py accepts --out and --force", "--out" in h and "--force" in h)
        h = _script_help(s / "validate_inputs.py") if (s / "validate_inputs.py").exists() else ""
        add("validate_inputs.py accepts --workspace", "--workspace" in h)
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            r = subprocess.run([sys.executable, "-I", str(s / "init_workspace.py"), "--out", str(ws)],
                               capture_output=True, text=True, timeout=60)
            add("init_workspace.py creates inputs/ and fallback template", r.returncode == 0 and
                (ws / "inputs" / "template.tex").exists(), r.stdout[-300:] + r.stderr[-300:])
            r2 = subprocess.run([sys.executable, "-I", str(s / "init_workspace.py"), "--out", str(ws)],
                                capture_output=True, text=True, timeout=60)
            add("init_workspace.py refuses a non-empty directory without --force", r2.returncode != 0)
            r3 = subprocess.run([sys.executable, "-I", str(s / "validate_inputs.py"), "--workspace", str(ws)],
                                capture_output=True, text=True, timeout=60)
            add("validate_inputs.py exits 1 when required inputs are missing", r3.returncode == 1,
                (r3.stdout + r3.stderr)[-300:])
        io = (root / "skills" / "paper-orchestra" / "references" / "io-contract.md")
        text = io.read_text() if io.exists() else ""
        for h in ("## 1. Experimental Setup", "## 2. Raw Numeric Data", "## 3. Qualitative Observations"):
            add(f"io-contract requires '{h}'", h in text)
        for f in ("idea.md", "experimental_log.md", "template.tex", "conference_guidelines.md"):
            add(f"io-contract lists inputs/{f}", f in text)
        cea = root / "skills" / "claim-evidence-audit" / "scripts"
        for script, flags in {"numeric_consistency.py": ["--paper", "--log", "--out"],
                              "log_provenance.py": ["--log", "--root", "--strict"],
                              "extract_claims.py": ["--paper", "--out"]}.items():
            hh = _script_help(cea / script) if (cea / script).exists() else ""
            add(f"claim-evidence-audit/{script} accepts {' '.join(flags)}", all(f in hh for f in flags))
        g = s / "claim_evidence_gate.py"
        hh = _script_help(g) if g.exists() else ""
        add("claim_evidence_gate.py accepts --paper --log --out", all(f in hh for f in ("--paper", "--log", "--out")))
    elif name == "nanoresearch":
        man = root / "nanoresearch" / "schemas" / "manifest.py"
        t = man.read_text() if man.exists() else ""
        for tok in ('schema_version: str = "1.1"', "class WorkspaceManifest", "class StageRecord",
                    "class ArtifactRecord", "current_stage"):
            add(f"schemas/manifest.py contains {tok!r}", tok in t)
        exp = root / "nanoresearch" / "schemas" / "experiment.py"
        t = exp.read_text() if exp.exists() else ""
        for tok in ("class ExperimentBlueprint", "hypothesis_ref", "experiment_matrix", "class MethodResult",
                    "class MetricResult"):
            add(f"schemas/experiment.py contains {tok!r}", tok in t)
        for rel in ("plans/experiment_blueprint.json", "plans/execution_output.json", "plans/analysis_output.json",
                    "papers/ideation_output.json"):
            hits = subprocess.run(["grep", "-rl", rel, str(root / "nanoresearch")], capture_output=True, text=True)
            add(f"python pipeline writes/reads {rel}", bool(hits.stdout.strip()))
        cmds = root / ".claude" / "commands"
        for c in ("ideation", "planning", "experiment", "analysis", "status", "resume"):
            add(f".claude/commands/{c}.md present", (cmds / f"{c}.md").exists())
        cli = (root / "nanoresearch" / "cli.py")
        t = cli.read_text() if cli.exists() else ""
        add("cli has no stop-after/until-stage option (V1 does not rely on one)",
            "stop-after" not in t and "stop_after" not in t)
    return checks


def build_lock_entry(name: str, root: Path, url: str, base_entry: dict) -> dict:
    head = _git(root, "rev-parse", "HEAD", check=True).stdout.strip()
    date = _git(root, "log", "-1", "--format=%cI").stdout.strip()
    entry = dict(base_entry)
    entry["url"] = url
    entry["commit"] = head
    entry["commit_date"] = date
    entry["verified_files"] = {rel: sha256_file(root / rel) for rel in sorted(base_entry["verified_files"])
                               if (root / rel).is_file()}
    entry["license"] = {**base_entry["license"], "sha256": sha256_file(root / base_entry["license"]["file"])}
    entry["verified_at"] = utcnow()
    return entry


def update(name: str, ref: str, accept: bool) -> dict[str, Any]:
    lock = load_lock()
    entry = lock["upstreams"][name]
    path = checkout_path(name, lock)
    if not path.is_dir():
        raise UpstreamUnavailableError(f"{name} checkout missing", hint="run `ro upstream sync` first")
    if _git(path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise ROError(f"{path} has local modifications; refusing to update")
    _git(path, "fetch", "--quiet", "origin", check=True)
    resolved = _git(path, "rev-parse", f"{ref}^{{commit}}")
    if resolved.returncode != 0:
        resolved = _git(path, "rev-parse", f"origin/{ref}^{{commit}}", check=True)
    new_sha = resolved.stdout.strip()
    _git(path, "checkout", "--quiet", "--detach", new_sha, check=True)
    checks = compatibility_checks(name, path)
    changed = {k: v for k, v in verify_files(path, entry["verified_files"]).items() if v != "ok"}
    report = {"name": name, "from": entry["commit"], "to": new_sha, "checks": checks,
              "changed_verified_files": changed, "accepted": False}
    if accept and all(c["ok"] for c in checks):
        lock["upstreams"][name] = build_lock_entry(name, path, entry["url"], entry)
        atomic_write_json(lock_path(), lock)
        report["accepted"] = True
        report["note"] = ("lock updated; review docs/upstream-compatibility.md for changed files and re-run "
                          "`ro doctor` in each study; studies keep their installed revision until "
                          "`ro integrations upgrade` is run there")
    else:
        _git(path, "checkout", "--quiet", "--detach", entry["commit"], check=True)
        report["note"] = ("not accepted: checkout restored to the locked commit" if accept
                          else "dry run: checkout restored to the locked commit; pass --accept to update the lock")
    return report


# ------------------------------------------------------------------ study installation


def _tree_manifest(root: Path) -> dict[str, str]:
    return {f.relative_to(root).as_posix(): sha256_file(f) for f in iter_files(root)}


def install_into_study(study_root: Path, upgrade: bool = False) -> dict[str, Any]:
    """Copy pinned PaperOrchestra skill trees and NanoResearch reference files into a study."""
    lock = load_lock()
    report: dict[str, Any] = {}
    po = lock["upstreams"]["paperorchestra"]
    po_root = checkout_path("paperorchestra", lock)
    st = status("paperorchestra")
    if not st["ok"]:
        raise UpstreamUnavailableError(
            f"PaperOrchestra checkout is not verified at the locked commit ({st.get('problem') or st})",
            hint="run `ro upstream sync paperorchestra`")
    skills_dst = study_root / ".claude" / "skills"
    vendor = study_root / ".researchorchestra" / "vendor" / "paperorchestra"
    existing_vendor = vendor / "VENDOR.json"
    if existing_vendor.exists() and not upgrade:
        old = json.loads(existing_vendor.read_text())
        report["paperorchestra"] = {"action": "kept", "commit": old.get("commit")}
    else:
        backup = None
        installed: dict[str, str] = {}
        for skill in PAPERORCHESTRA_STUDY_SKILLS:
            src = po_root / "skills" / skill
            dst = skills_dst / skill
            if dst.exists():
                if not upgrade:
                    raise ROError(f"{dst} already exists and is not a ResearchOrchestra-managed install",
                                  hint="move it away or re-run with --upgrade")
                backup = backup or (study_root / ".researchorchestra" / "vendor" / "backup" /
                                    utcnow().replace(":", ""))
                backup.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(backup / skill))
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            for rel, sha in _tree_manifest(dst).items():
                installed[f".claude/skills/{skill}/{rel}"] = sha
        vendor.mkdir(parents=True, exist_ok=True)
        shutil.copy2(po_root / po["license"]["file"], vendor / "LICENSE")
        atomic_write_json(vendor / "VENDOR.json", {
            "upstream": "paperorchestra", "url": po["url"], "commit": po["commit"], "installed_at": utcnow(),
            "skills": PAPERORCHESTRA_STUDY_SKILLS, "not_installed": NOT_INSTALLED,
            "path_resolution": "PaperOrchestra paths of the form skills/<name>/... resolve against <study>/.claude/",
            "files": installed, "tree_digest": digest_obj(installed), "license": "MIT (see LICENSE in this directory)",
        })
        report["paperorchestra"] = {"action": "installed", "commit": po["commit"], "files": len(installed),
                                    "backup": str(backup) if backup else None}
    nr = lock["upstreams"]["nanoresearch"]
    nr_root = checkout_path("nanoresearch", lock)
    nst = status("nanoresearch")
    nvendor = study_root / ".researchorchestra" / "vendor" / "nanoresearch"
    if not nst["ok"]:
        report["nanoresearch"] = {"action": "skipped", "reason": nst.get("problem", "checkout not verified")}
    elif (nvendor / "VENDOR.json").exists() and not upgrade:
        report["nanoresearch"] = {"action": "kept"}
    else:
        files = {}
        for rel in NANORESEARCH_REFERENCE_FILES:
            dst = nvendor / "reference" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(nr_root / rel, dst)
            dst.chmod(0o444)
            files[rel] = sha256_file(dst)
        shutil.copy2(nr_root / nr["license"]["file"], nvendor / "LICENSE")
        atomic_write_json(nvendor / "VENDOR.json", {
            "upstream": "nanoresearch", "url": nr["url"], "commit": nr["commit"], "installed_at": utcnow(),
            "usage": ("reference-only instruction files for ResearchOrchestra task packets; intentionally NOT "
                      "installed as invocable .claude/commands because their default execution path (SLURM "
                      "30-day jobs, unbounded installs/downloads) is outside the V1 execution policy"),
            "files": files, "license": "MIT (see LICENSE in this directory)",
        })
        report["nanoresearch"] = {"action": "installed", "commit": nr["commit"], "files": len(files)}
    return report


def verify_study_install(study_root: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    lock = load_lock()
    for name in ("paperorchestra", "nanoresearch"):
        vj = study_root / ".researchorchestra" / "vendor" / name / "VENDOR.json"
        if not vj.exists():
            out[name] = {"installed": False}
            continue
        v = json.loads(vj.read_text())
        problems = []
        base = study_root if name == "paperorchestra" else vj.parent / "reference"
        for rel, sha in v["files"].items():
            p = base / rel
            if not p.is_file():
                problems.append(f"missing {rel}")
            elif sha256_file(p) != sha:
                problems.append(f"modified {rel}")
        out[name] = {"installed": True, "commit": v["commit"], "lock_commit": lock["upstreams"][name]["commit"],
                     "matches_lock": v["commit"] == lock["upstreams"][name]["commit"],
                     "problems": problems}
    return out


def personal_skill_conflicts() -> list[dict[str, str]]:
    """Same-named skills in ~/.claude/skills (may shadow project-local copies)."""
    home = Path.home() / ".claude" / "skills"
    out = []
    for skill in PAPERORCHESTRA_STUDY_SKILLS + list(NOT_INSTALLED):
        p = home / skill
        if p.exists():
            out.append({"skill": skill, "path": str(p), "resolves_to": str(p.resolve())})
    return out
