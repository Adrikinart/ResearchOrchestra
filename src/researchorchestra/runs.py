"""Dataset registration, run fingerprints, run planning, execution recording and
reconciliation of interrupted attempts."""

from __future__ import annotations

import contextlib
import copy
import os
import shutil
import socket
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from researchorchestra import __version__
from researchorchestra.envinfo import (
    code_revision_info,
    deterministic_tar,
    device_info,
    env_allowlisted,
    looks_secret,
    package_versions,
    process_alive,
    process_identity,
    python_version,
    source_digest,
    source_manifest,
)
from researchorchestra.errors import PolicyViolation, ROError, ValidationFailed
from researchorchestra.executor import run_bounded
from researchorchestra.governance import check_budget, check_definition_budget, check_protocol
from researchorchestra.metrics import normalize_run_metrics
from researchorchestra.project import Study
from researchorchestra.schemas.records import (
    ArtifactReference,
    AttemptProvenance,
    AttemptStatus,
    CodeRevision,
    DatasetFile,
    DatasetIdentity,
    DatasetManifest,
    DeviceInfo,
    EnvironmentInfo,
    Exclusion,
    ExperimentDefinition,
    FailureInfo,
    ProvenanceCategory,
    RunAttempt,
)
from researchorchestra.state import StageItem
from researchorchestra.util import (
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    digest_obj,
    iter_files,
    read_json,
    read_structured,
    sha256_file,
    utcnow,
)

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

FAILED_STATES = {"failed", "timed_out", "cancelled", "interrupted"}


# ======================================================================= datasets


def register_dataset(study: Study, dataset_id: str, files: list[str], nature: str, description: str,
                     split_manifest: str | None = None, split_sizes: dict[str, int] | None = None,
                     generated_by: str | None = None, identity_fields: dict | None = None) -> tuple[DatasetManifest, bool]:
    """Hash dataset files (full bytes) and write ``data/manifests/<id>.json``.

    Returns (manifest, changed). Re-registering unchanged content is a no-op.
    """
    entries = []
    for f in files:
        p = study.abs(f)
        if not p.is_file():
            raise ROError(f"dataset file not found: {f}")
        storage = "study" if str(p.resolve()).startswith(str(study.root)) else "external"
        entries.append(DatasetFile(path=study.rel(p) if storage == "study" else str(p.resolve()),
                                   sha256=sha256_file(p), bytes=p.stat().st_size, storage=storage))
    split = None
    if split_manifest:
        sp = study.abs(split_manifest)
        if not sp.is_file():
            raise ROError(f"split manifest not found: {split_manifest}")
        split = DatasetFile(path=study.rel(sp), sha256=sha256_file(sp), bytes=sp.stat().st_size)
    digest = digest_obj({"files": [e.model_dump(mode="json") for e in entries],
                         "split": split.model_dump(mode="json") if split else None})
    path = study.dataset_manifest_path(dataset_id)
    if path.exists():
        old = DatasetManifest.model_validate(read_json(path))
        if old.digest == digest and old.nature == nature:
            return old, False
    man = DatasetManifest(id=dataset_id, description=description, nature=nature, files=entries,
                          split_manifest=split, split_sizes=split_sizes or {}, generated_by=generated_by,
                          identity_fields=identity_fields or {}, registered_at=utcnow(), digest=digest)
    study.save_json(path, man)
    return man, True


def verify_dataset(study: Study, man: DatasetManifest) -> list[str]:
    problems = []
    for f in [*man.files, *([man.split_manifest] if man.split_manifest else [])]:
        p = study.abs(f.path)
        if not p.is_file():
            problems.append(f"missing dataset file {f.path}")
        elif f.sha256 and sha256_file(p) != f.sha256:
            problems.append(f"dataset file {f.path} changed since registration (re-register it)")
    return problems


# ======================================================================= fingerprints


def run_key(condition_id: str, seed: int | None) -> str:
    """Stable run identity within an experiment. ``sNA`` marks an unrecorded (imported) seed."""
    return f"{condition_id}-s{'NA' if seed is None else seed}"


def run_item_id(exp_id: str, rk: str) -> str:
    return f"run:{exp_id}/{rk}"


def fingerprint_parts(study: Study, defn: ExperimentDefinition, condition_id: str, seed: int | None) -> dict[str, str]:
    """Inputs that determine a run's result. Changing any part makes the run stale."""
    cond = defn.condition(condition_id)
    exec_def = {
        "protocol": defn.protocol.model_dump(mode="json"),
        "dataset": defn.dataset.model_dump(mode="json"),
        "command": defn.command.model_dump(mode="json"),
        "config": defn.config,
        "metrics": [m.model_dump(mode="json") for m in defn.metrics],
        "source_paths": defn.source_paths,
        "condition": cond.model_dump(mode="json"),
    }
    proto = study.abs(defn.protocol.path)
    cfg = study.abs(defn.config) if defn.config else None
    dman = study.abs(defn.dataset.manifest)
    return {
        "definition": digest_obj(exec_def),
        "protocol_file": sha256_file(proto) if proto.is_file() else "missing",
        "config_file": (sha256_file(cfg) if cfg and cfg.is_file() else ("missing" if cfg else "none")),
        "dataset_manifest": sha256_file(dman) if dman.is_file() else "missing",
        "source": source_digest(study.root, defn.source_paths),
        "seed": str(seed),
    }


def combine(parts: dict[str, str]) -> str:
    return digest_obj(parts)


@dataclass
class RunPlan:
    experiment_id: str
    condition_id: str
    seed: int | None
    run_key: str
    fingerprint: str
    parts: dict[str, str]
    status: str  # done | stale | failed | running | pending
    latest: RunAttempt | None = None
    valid_attempt: RunAttempt | None = None
    attempts_same_fingerprint: int = 0
    notes: list[str] = field(default_factory=list)


def plan_runs(study: Study, defn: ExperimentDefinition, attempts: list[RunAttempt] | None = None) -> list[RunPlan]:
    attempts = attempts if attempts is not None else study.attempts(defn.id)
    plans = []
    for cond in defn.conditions:
        for seed in defn.seeds:
            rk = run_key(cond.id, seed)
            parts = fingerprint_parts(study, defn, cond.id, seed)
            fp = combine(parts)
            mine = [a for a in attempts if a.run_key == rk]
            latest = mine[-1] if mine else None
            valid = [a for a in mine if a.status == AttemptStatus.succeeded and a.exclusion is None]
            same_fp = [a for a in mine if a.fingerprint == fp]
            current_valid = [a for a in valid if a.fingerprint == fp]
            if latest is not None and latest.status == AttemptStatus.running:
                status = "running"
            elif current_valid:
                status = "done"
            elif valid:
                status = "stale"
            elif latest is not None and latest.status in FAILED_STATES:
                status = "failed"
            else:
                status = "pending"
            plans.append(RunPlan(defn.id, cond.id, seed, rk, fp, parts, status, latest,
                                 current_valid[-1] if current_valid else (valid[-1] if valid else None),
                                 len(same_fp)))
    return plans


def stale_reason(old_parts: dict[str, str], new_parts: dict[str, str]) -> str:
    changed = [k for k in new_parts if old_parts.get(k) != new_parts[k]]
    return "changed inputs: " + ", ".join(changed) if changed else "fingerprint changed"


# ======================================================================= execution


def json_key_changes(obj: Any, path: str = "") -> list[str]:
    """Mappings with keys that are not strings (YAML integers, booleans, ...), one entry per mapping. A run
    reads its config as resolved_config.json, where such keys arrive as strings, so `cfg["x"][0]` fails there."""
    out: list[str] = []
    if isinstance(obj, dict):
        bad = [k for k in obj if not isinstance(k, str)]
        if bad:
            kinds = sorted({type(k).__name__ for k in bad})
            out.append(f"{path or '<top>'} ({len(bad)} {'/'.join(kinds)} key{'s' if len(bad) > 1 else ''})")
        for k, v in obj.items():
            out += json_key_changes(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += json_key_changes(v, f"{path}[{i}]")
    return out


def config_key_warnings(study: Study, defn: ExperimentDefinition) -> list[str]:
    found: list[str] = []
    if defn.config and study.abs(defn.config).is_file():
        loaded = read_structured(study.abs(defn.config))
        found += [f"{defn.config}: {k}" for k in json_key_changes(loaded)]
    for c in defn.conditions:
        found += [f"condition {c.id} config_overrides: {k}" for k in json_key_changes(c.config_overrides or {})]
    if not found:
        return []
    return [f"non-string config keys: {', '.join(found)}. The run reads {{config}} as resolved_config.json, where "
            "these keys arrive as strings; read them with str()/int() in the code, or use string keys"]


def _resolve_config(study: Study, defn: ExperimentDefinition, condition_id: str, seed: int) -> dict[str, Any]:
    base: dict[str, Any] = {}
    if defn.config:
        p = study.abs(defn.config)
        if not p.is_file():
            raise ROError(f"config file {defn.config} for {defn.id} not found")
        loaded = read_structured(p)
        if not isinstance(loaded, dict):
            raise ROError(f"config file {defn.config} must contain a mapping")
        base = loaded

    def merge(a: dict, b: dict) -> dict:
        out = copy.deepcopy(a)
        for k, v in b.items():
            out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
        return out

    resolved = merge(base, defn.condition(condition_id).config_overrides)
    resolved["seed"] = seed
    resolved["condition"] = condition_id
    return resolved


def _artifact(study: Study, path: Path, role: str) -> ArtifactReference:
    return ArtifactReference(path=study.rel(path), sha256=sha256_file(path), bytes=path.stat().st_size, role=role)


def _write_attempt(study: Study, attempt: RunAttempt) -> None:
    study.save_json(study.attempt_path(attempt.experiment_id, attempt.id), attempt)


def _substitute(argv: list[str], mapping: dict[str, str]) -> list[str]:
    out = []
    for a in argv:
        try:
            out.append(a.format(**mapping))
        except (KeyError, IndexError, ValueError) as exc:
            raise ROError(f"cannot resolve argv element {a!r}: {exc}",
                          hint="allowed placeholders: " + ", ".join("{" + k + "}" for k in mapping)) from None
    return out


_SCRIPT_SUFFIXES = {".py", ".sh", ".r", ".jl", ".m"}


def command_scripts(defn: ExperimentDefinition) -> list[str]:
    """Script files named in the command argv (study-relative unless absolute)."""
    out = []
    for a in defn.command.argv:
        if "{" in a or a.startswith("-") or Path(a).suffix.lower() not in _SCRIPT_SUFFIXES:
            continue
        out.append(a if Path(a).is_absolute() or defn.command.cwd in ("", ".") else str(Path(defn.command.cwd) / a))
    return out


def missing_code(study: Study, defn: ExperimentDefinition) -> list[str]:
    """Files the command needs that do not exist yet: source paths, the base config and script files named in
    argv (cheap existence checks only; no hashing)."""
    missing = [p for p in defn.source_paths if not study.abs(p).exists()]
    if defn.config and not study.abs(defn.config).exists():
        missing.append(defn.config)
    missing += [s for s in command_scripts(defn) if not study.abs(s).exists()]
    return missing


def preflight(study: Study, defn: ExperimentDefinition) -> list[str]:
    """Problems that block launching any run of this experiment."""
    problems: list[str] = []
    if defn.status != "defined":
        problems.append(f"{defn.id} has status {defn.status!r}; only 'defined' experiments can run")
    elif (defn.origin or {}).get("kind") != "nanoresearch_import":
        problems += [f"{m} does not exist; write the experiment code first (`ro task prepare implement {defn.id}`, "
                     f"then `/research-implement {defn.id}`)" for m in missing_code(study, defn)]
        py = study.config.execution.python
        if "{python}" in defn.command.argv and not (shutil.which(py) if not Path(py).is_absolute()
                                                    else Path(py).exists()):
            problems.append(f"execution.python {py} not found; create the environment first")
    problems += check_definition_budget(study, defn)
    if (defn.origin or {}).get("kind") == "nanoresearch_import":
        problems.append(
            f"{defn.id} was imported from NanoResearch; its command and execution provenance are not recorded. "
            "Imported runs are historical evidence only. To execute, write a new definition with an explicit "
            "command (e.g. through an accepted proposal)")
    if defn.upstream_link and str(defn.upstream_link.get("execution_status", "")).lower() in {"completed", "running"}:
        problems.append(
            f"{defn.id} is linked to an upstream workspace whose execution is "
            f"{defn.upstream_link.get('execution_status')}; import its artifacts instead of executing again")
    if not study.abs(defn.protocol.path).is_file():
        problems.append(f"protocol document {defn.protocol.path} not found")
    sp = defn.dataset.split_policy
    if study.config.policy.require_frozen_splits and not sp.frozen:
        problems.append("dataset split policy is not frozen (policy.require_frozen_splits)")
    if study.config.policy.require_protected_split and not sp.protected_splits:
        problems.append("no protected evaluation split declared (policy.require_protected_split)")
    if sp.selection_split and sp.selection_split in sp.protected_splits:
        problems.append("the model-selection split must not be a protected split")
    dman = study.abs(defn.dataset.manifest)
    if not dman.is_file():
        problems.append(f"dataset manifest {defn.dataset.manifest} not found (register with `ro data register`)")
    else:
        dmanifest = study.dataset_manifest(defn.dataset.manifest)
        problems += verify_dataset(study, dmanifest)
        problems += check_grouping(study, defn, dmanifest)
    if study.config.policy.forbid_secrets_in_argv:
        for a in defn.command.argv:
            if looks_secret(a):
                problems.append(f"argv element {a!r} looks like a credential; pass secrets via a non-recorded mechanism")
        for k, v in defn.command.env.items():
            if looks_secret(k) or looks_secret(v):
                problems.append(f"command.env entry {k!r} looks like a credential; it would be recorded")
    if defn.resources.device == "gpu" and not study.config.budget.allow_gpu:
        problems.append("GPU device requested but not allowed by the budget")
    return problems


def check_grouping(study: Study, defn: ExperimentDefinition, dman: DatasetManifest) -> list[str]:
    """Verify declared grouping constraints when the split manifest lists group ids per split.

    Expected optional shape: ``{"groups": {"<split>": {"<grouping_key>": [ids...]}}}``. Without a
    ``groups`` section the constraint is declared but cannot be verified (not blocking).
    """
    keys = defn.dataset.split_policy.grouping_keys
    if not keys or not dman.split_manifest:
        return []
    p = study.abs(dman.split_manifest.path)
    try:
        data = read_structured(p) if p.suffix in {".json", ".yaml", ".yml"} else None
    except (OSError, ValueError):
        return []
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, dict):
        return []
    problems = []
    for key in keys:
        seen: dict[str, str] = {}
        for split, per in groups.items():
            for gid in (per or {}).get(key, []) if isinstance(per, dict) else []:
                if str(gid) in seen and seen[str(gid)] != split:
                    problems.append(f"grouping constraint violated: {key}={gid} appears in splits "
                                    f"{seen[str(gid)]!r} and {split!r}")
                seen[str(gid)] = split
    return problems


@contextlib.contextmanager
def _run_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _capture_code(study: Study, defn: ExperimentDefinition, res_dir: Path) -> CodeRevision:
    manifest = source_manifest(study.root, defn.source_paths)
    sdig = digest_obj(manifest)
    man_path = res_dir / "source_manifest.json"
    atomic_write_json(man_path, manifest)
    info = code_revision_info(study.root, defn.source_paths)
    patch_ref = snap_ref = None
    if info.get("patch_text"):
        pp = res_dir / "source.patch"
        atomic_write_text(pp, info["patch_text"])
        patch_ref = _artifact(study, pp, "uncommitted source patch")
    if info["vcs"] == "none" or info.get("dirty"):
        tp = res_dir / "source_snapshot.tar.gz"
        atomic_write_bytes(tp, deterministic_tar(study.root, list(manifest)))
        snap_ref = _artifact(study, tp, "source snapshot (deterministic tar of source_paths)")
    return CodeRevision(vcs=info["vcs"], commit=info.get("commit"), dirty=info.get("dirty"), patch=patch_ref,
                        source_manifest=_artifact(study, man_path, "source manifest"), source_snapshot=snap_ref,
                        source_digest=sdig, source_paths=defn.source_paths)


def _execute_one(study: Study, defn: ExperimentDefinition, plan: RunPlan, retry_of: str | None,
                 note: str = "") -> RunAttempt:
    existing = [a for a in study.attempts(defn.id) if a.run_key == plan.run_key]
    number = (max(a.attempt_number for a in existing) + 1) if existing else 1
    cond, _, seed_label = plan.run_key.rpartition("-s")  # only the seed separator, not '-s' inside ids
    attempt_id = f"{defn.id}.{cond}.s{seed_label}.a{number}"
    res_dir = study.attempt_results_dir(defn.id, plan.run_key, attempt_id)
    if res_dir.exists():
        raise ROError(f"result directory already exists for new attempt {attempt_id}; refusing to overwrite",
                      hint="run `ro resume` to reconcile")
    out_dir = res_dir / "outputs"
    out_dir.mkdir(parents=True)
    resolved = _resolve_config(study, defn, plan.condition_id, plan.seed)
    cfg_path = res_dir / "resolved_config.json"
    atomic_write_json(cfg_path, resolved)
    code = _capture_code(study, defn, res_dir)
    dman = study.dataset_manifest(defn.dataset.manifest)
    dataset = DatasetIdentity(id=dman.id, manifest_path=defn.dataset.manifest, manifest_digest=dman.digest,
                              split_manifest_sha256=dman.split_manifest.sha256 if dman.split_manifest else None,
                              hashing_scope=dman.hashing_scope, nature=dman.nature)
    python = study.config.execution.python
    mapping = {"python": python, "seed": str(plan.seed), "condition": plan.condition_id,
               "output_dir": str(out_dir), "config": str(cfg_path), "study": str(study.root)}
    argv = _substitute(defn.command.argv, mapping)
    cwd = study.abs(defn.command.cwd)
    env = dict(os.environ)
    env.update(defn.command.env)
    env.update({"RO_OUTPUT_DIR": str(out_dir), "RO_SEED": str(plan.seed), "RO_CONDITION": plan.condition_id,
                "RO_CONFIG": str(cfg_path), "RO_EXPERIMENT": defn.id, "RO_ATTEMPT": attempt_id,
                "PYTHONUNBUFFERED": "1", "PYTHONHASHSEED": str(plan.seed),
                "OMP_NUM_THREADS": str(defn.resources.cpu_threads),
                "MKL_NUM_THREADS": str(defn.resources.cpu_threads),
                "OPENBLAS_NUM_THREADS": str(defn.resources.cpu_threads)})
    if defn.resources.device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    allow = study.config.execution.env_allowlist
    environment = EnvironmentInfo(
        python=python_version(python), executable=python, platform=sys.platform,
        packages=package_versions(study.config.execution.package_allowlist, python),
        env_allowlist={**env_allowlisted(allow, env), **{k: v for k, v in env.items() if k.startswith("RO_")}})
    attempt = RunAttempt(
        id=attempt_id, experiment_id=defn.id, experiment_version=defn.version,
        definition_digest=digest_obj(defn.model_dump(mode="json")), condition_id=plan.condition_id,
        seed=plan.seed, run_key=plan.run_key, attempt_number=number, retry_of=retry_of, argv=argv,
        cwd=study.rel(cwd), started_at=utcnow(), status=AttemptStatus.running, code=code,
        config={"path": study.rel(cfg_path), "sha256": sha256_file(cfg_path), "values": resolved,
                "base": defn.config},
        environment=environment, device=DeviceInfo(**device_info()), dataset=dataset,
        fingerprint=plan.fingerprint,
        provenance=AttemptProvenance(category=ProvenanceCategory.fresh_execution, data_nature=dman.nature,
                                     notes=note))
    _write_attempt(study, attempt)  # durable "running" record before launch
    item_id = run_item_id(defn.id, plan.run_key)

    def on_start(pid: int) -> None:
        attempt.process = process_identity(pid)
        _write_attempt(study, attempt)
        with study.state.transaction("ro run", f"start {attempt_id}") as st:
            st.upsert(StageItem(id=item_id, kind="run", status="running", fingerprint=plan.fingerprint,
                                inputs=plan.parts, started_at=attempt.started_at,
                                detail={"attempt": attempt_id, "experiment": defn.id}))

    result = run_bounded(argv, cwd, env, res_dir / "stdout.log", res_dir / "stderr.log",
                         defn.resources.timeout_seconds, on_start=on_start,
                         kill_grace_seconds=study.config.execution.kill_grace_seconds)
    return _finalize(study, defn, plan, attempt, result, res_dir)


def _finalize(study: Study, defn: ExperimentDefinition, plan: RunPlan, attempt: RunAttempt, result,
              res_dir: Path) -> RunAttempt:
    out_dir = res_dir / "outputs"
    attempt.ended_at = result.ended_at
    attempt.duration_seconds = round(result.duration_seconds, 3)
    attempt.exit_code = result.exit_code
    attempt.logs = {k: _artifact(study, res_dir / f"{k}.log", f"{k} log") for k in ("stdout", "stderr")
                    if (res_dir / f"{k}.log").exists()}
    attempt.outputs = [_artifact(study, f, "run output") for f in iter_files(out_dir)]
    contract = defn.command.output_contract
    metrics_path = out_dir / contract.metrics_file
    records, issues = [], []
    if result.status == "succeeded":
        mrel = study.rel(metrics_path)
        records, issues = normalize_run_metrics(
            defn, attempt.id, plan.condition_id, plan.seed, metrics_path, mrel,
            sha256_file(metrics_path) if metrics_path.exists() else None,
            ProvenanceCategory.fresh_execution, attempt.provenance.data_nature)
        for req in contract.required_files:
            if not (out_dir / req).exists():
                issues.append({"code": "required_file_missing", "message": f"required output {req} missing",
                               "blocking": True})
    blocking = [i for i in issues if i.get("blocking")]
    attempt.output_validation = {"checked_at": utcnow(), "passed": result.status == "succeeded" and not blocking,
                                 "issues": issues}
    if result.status == "succeeded" and not blocking:
        attempt.status = AttemptStatus.succeeded
    elif result.status == "succeeded":
        attempt.status = AttemptStatus.failed
        attempt.failure = FailureInfo(kind="output_contract",
                                      message="; ".join(i["message"] for i in blocking))
    elif result.status == "timed_out":
        attempt.status = AttemptStatus.timed_out
        attempt.failure = FailureInfo(kind="timeout", message=result.message)
    elif result.status == "cancelled":
        attempt.status = AttemptStatus.cancelled
        attempt.failure = FailureInfo(kind="cancelled", message=result.message)
    elif result.status == "launch_error":
        attempt.status = AttemptStatus.failed
        attempt.failure = FailureInfo(kind="launch_error", message=result.message)
    else:
        attempt.status = AttemptStatus.failed
        attempt.failure = FailureInfo(kind="nonzero_exit", message=result.message)
    if records:
        atomic_write_json(res_dir / "metric_records.json", [r.model_dump(mode="json") for r in records])
    _write_attempt(study, attempt)
    item_id = run_item_id(defn.id, plan.run_key)
    with study.state.transaction("ro run", f"finish {attempt.id}") as st:
        ok = attempt.status == AttemptStatus.succeeded
        st.upsert(StageItem(
            id=item_id, kind="run", status="completed" if ok else "failed", fingerprint=plan.fingerprint,
            inputs=plan.parts, outputs={o.path: o.sha256 or "" for o in attempt.outputs},
            revision={"researchorchestra": __version__}, started_at=attempt.started_at,
            completed_at=attempt.ended_at if ok else None,
            machine_validation={"status": "passed" if ok else "failed", "at": utcnow(),
                                "issues": [i["message"] for i in blocking]},
            detail={"attempt": attempt.id, "experiment": defn.id, "attempt_status": attempt.status,
                    "failure": attempt.failure.model_dump() if attempt.failure else None}))
    return attempt


def execute_experiment(study: Study, exp_id: str, conditions: list[str] | None = None,
                       seeds: list[int] | None = None, rerun: bool = False, retry_failed: bool = True) -> list[dict]:
    defn = study.definition(exp_id)
    problems = preflight(study, defn)
    if problems:
        with study.state.transaction("ro run", f"blocked {exp_id}") as st:
            for c in defn.conditions:
                for s in defn.seeds:
                    iid = run_item_id(exp_id, run_key(c.id, s))
                    if iid not in st.items or st.items[iid].status != "completed":
                        st.upsert(StageItem(id=iid, kind="run", status="blocked",
                                            detail={"experiment": exp_id, "problems": problems}))
        raise PolicyViolation(f"cannot execute {exp_id}:\n  - " + "\n  - ".join(problems))
    with study.state.transaction("ro run", f"governance check {exp_id}") as st:
        check_budget(study, st)
        check_protocol(study, st, defn)
    reconcile(study)
    report = []
    for plan in plan_runs(study, defn):
        if conditions and plan.condition_id not in conditions:
            continue
        if seeds is not None and plan.seed not in seeds:
            continue
        entry: dict[str, Any] = {"run_key": plan.run_key, "previous_status": plan.status}
        lock_path = study.p("results") / exp_id / plan.run_key / ".run.lock"
        with _run_lock(lock_path) as acquired:
            if not acquired:
                entry["action"] = "skipped_running_elsewhere"
                report.append(entry)
                continue
            # Re-plan under the run lock to avoid races with a concurrent invocation.
            plan = next(p for p in plan_runs(study, defn) if p.run_key == plan.run_key)
            if plan.status == "running":
                entry["action"] = "skipped_running"
                entry["attempt"] = plan.latest.id if plan.latest else None
            elif plan.status == "done" and not rerun:
                entry["action"] = "skipped_completed"
                entry["attempt"] = plan.valid_attempt.id if plan.valid_attempt else None
            elif plan.status == "failed" and not retry_failed:
                entry["action"] = "skipped_failed"
            elif plan.status == "failed" and plan.attempts_same_fingerprint >= defn.resources.max_attempts_per_run:
                entry["action"] = "skipped_max_attempts"
                entry["message"] = (f"{plan.attempts_same_fingerprint} attempts with unchanged inputs reached "
                                    f"max_attempts_per_run={defn.resources.max_attempts_per_run}")
            else:
                retry_of = plan.latest.id if plan.status == "failed" and plan.latest else None
                note = ""
                if plan.status == "done":
                    note = f"rerun requested explicitly; previous valid attempt {plan.valid_attempt.id}"
                elif plan.status == "stale":
                    note = f"inputs changed since {plan.valid_attempt.id}; previous attempt kept for history"
                att = _execute_one(study, defn, plan, retry_of, note)
                entry["action"] = "executed"
                entry["attempt"] = att.id
                entry["status"] = att.status
                if att.failure:
                    entry["failure"] = att.failure.model_dump()
                if att.status == AttemptStatus.cancelled:
                    report.append(entry)
                    break
        report.append(entry)
    return report


# ======================================================================= reconciliation


def _past_hard_limit(study: Study, defn: ExperimentDefinition, att: RunAttempt) -> bool:
    """True when the bounded executor would already have killed this attempt (timeout + kill grace + margin)."""
    if not att.started_at:
        return True
    try:
        started = datetime.fromisoformat(att.started_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    limit = defn.resources.timeout_seconds + study.config.execution.kill_grace_seconds + 300
    return (datetime.now(UTC) - started).total_seconds() > limit


def reconcile(study: Study) -> list[dict]:
    """Reconcile attempts left in 'running' with the recorded process identity.

    A recorded PID alone is never trusted: the process must match the recorded start
    time and boot id. Outputs found for a dead attempt are hashed and preserved but not
    treated as results.
    """
    changes = []
    for defn in study.definitions():
        for att in study.attempts(defn.id):
            if att.status != AttemptStatus.running:
                continue
            if process_alive(att.process):
                changes.append({"attempt": att.id, "action": "still_running", "process": att.process})
                continue
            other_host = (att.process or {}).get("host")
            if other_host and other_host != socket.gethostname() and not _past_hard_limit(study, defn, att):
                # e.g. started on a GPU node and checked from a login node: cannot verify, must not mark dead
                changes.append({"attempt": att.id, "action": "running_on_other_host", "host": other_host,
                                "note": f"cannot verify from {socket.gethostname()}; run `ro resume` on {other_host} "
                                        "or wait for the run's time limit"})
                continue
            res_dir = study.attempt_results_dir(defn.id, att.run_key, att.id)
            outs = [_artifact(study, f, "output present at reconciliation (untrusted)")
                    for f in iter_files(res_dir / "outputs")] if (res_dir / "outputs").exists() else []
            att.outputs = outs
            att.status = AttemptStatus.interrupted
            att.failure = FailureInfo(
                kind="interrupted",
                message=("recorded process is no longer running (identity "
                         f"{att.process or 'never recorded: launch not confirmed'}); exit status unknown; "
                         f"{len(outs)} output file(s) found and preserved but not trusted"))
            att.output_validation = {"checked_at": utcnow(), "passed": False,
                                     "issues": [{"code": "interrupted", "message": att.failure.message,
                                                 "blocking": True}]}
            _write_attempt(study, att)
            changes.append({"attempt": att.id, "action": "marked_interrupted", "outputs_found": len(outs)})
    with study.state.transaction("ro reconcile", "sync run items with attempt records") as st:
        for defn in study.definitions():
            for plan in plan_runs(study, defn):
                iid = run_item_id(defn.id, plan.run_key)
                item = st.items.get(iid)
                target = {"done": "completed", "stale": "stale", "failed": "failed", "running": "running",
                          "pending": "pending"}[plan.status]
                if item is None and plan.status == "pending":
                    continue
                if item is None:
                    item = StageItem(id=iid, kind="run", detail={"experiment": defn.id})
                if item.status == "blocked" and plan.status == "pending":
                    continue
                new_reason = None
                if plan.status == "stale" and plan.valid_attempt is not None:
                    old = item.inputs or {}
                    new_reason = stale_reason(old, plan.parts) if old else "inputs changed since last valid attempt"
                ref = plan.valid_attempt or plan.latest
                if item.status != target or item.stale_reason != new_reason:
                    item.status = target
                    item.stale_reason = new_reason
                    if ref is not None:
                        item.detail = {**item.detail, "attempt": ref.id}
                    if target == "completed" and ref is not None:
                        item.fingerprint = ref.fingerprint
                        item.inputs = plan.parts
                    st.upsert(item)
    return changes


def exclude_attempt(study: Study, exp_id: str, attempt_id: str, reason: str, by: str) -> RunAttempt:
    if not reason.strip():
        raise ValidationFailed("an exclusion requires a reason")
    att = study.attempt(exp_id, attempt_id)
    att.exclusion = Exclusion(reason=reason, by=by, at=utcnow())
    with study.state.lock():
        _write_attempt(study, att)
    reconcile(study)
    return att


def experiment_summary(study: Study, defn: ExperimentDefinition) -> dict:
    plans = plan_runs(study, defn)
    counts: dict[str, int] = {}
    for p in plans:
        counts[p.status] = counts.get(p.status, 0) + 1
    return {"id": defn.id, "title": defn.title, "status": defn.status, "runs": counts, "total_runs": len(plans),
            "origin": (defn.origin or {}).get("kind", "manual")}


def default_python() -> str:
    return sys.executable


def is_relative_to(p: Path, base: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False
