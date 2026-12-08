"""Environment, device, process identity and code-revision capture.

Only allow-listed environment variables are recorded; the full environment is never
written to logs or manifests.
"""

from __future__ import annotations

import io
import os
import platform
import re
import socket
import subprocess
import sys
import tarfile
from importlib import metadata
from pathlib import Path

from researchorchestra.util import digest_obj, iter_files, sha256_file

SECRET_PATTERN = re.compile(
    r"(?i)(api[_-]?key|secret|token|passw(or)?d|credential|bearer|private[_-]?key|aws_|ghp_|sk-[a-z0-9]{8,})")


def looks_secret(value: str) -> bool:
    return bool(SECRET_PATTERN.search(value))


def env_allowlisted(allowlist: list[str], env: dict[str, str] | None = None) -> dict[str, str]:
    env = env if env is not None else dict(os.environ)
    out = {}
    for k in allowlist:
        if k in env and not looks_secret(k):
            v = env[k]
            out[k] = "<redacted>" if looks_secret(v) else v
    return out


def package_versions(names: list[str], python: str | None = None) -> dict[str, str]:
    """Versions of allow-listed packages in the interpreter that runs the experiment."""
    if python and Path(python).resolve() != Path(sys.executable).resolve():
        code = (
            "import json,sys\nfrom importlib import metadata\nout={}\n"
            "for n in sys.argv[1:]:\n    try: out[n]=metadata.version(n)\n    except Exception: pass\n"
            "print(json.dumps(out))"
        )
        try:
            res = subprocess.run([python, "-c", code, *names], capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                import json

                return json.loads(res.stdout.strip() or "{}")
        except (OSError, subprocess.SubprocessError, ValueError):
            return {}
        return {}
    out = {}
    for n in names:
        try:
            out[n] = metadata.version(n)
        except metadata.PackageNotFoundError:
            continue
    return out


def python_version(python: str) -> str | None:
    try:
        res = subprocess.run([python, "-c", "import sys;print(sys.version.split()[0])"],
                             capture_output=True, text=True, timeout=30)
        return res.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def visible_gpus() -> list[str]:
    """GPUs this process can see, as "<name> (driver <v>, <memory>)", from nvidia-smi; filtered by a numeric
    CUDA_VISIBLE_DEVICES when one is set. Empty when nvidia-smi is missing or fails (no GPU, or not NVIDIA)."""
    try:
        res = subprocess.run(["nvidia-smi", "--query-gpu=index,name,driver_version,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []
    rows = []
    for line in res.stdout.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) >= 4:
            rows.append((parts[0], f"{parts[1]} (driver {parts[2]}, {parts[3]})"))
    vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
    if vis and all(x.strip().isdigit() for x in vis.split(",")):
        keep = {x.strip() for x in vis.split(",")}
        if keep <= {i for i, _ in rows}:  # under SLURM cgroups nvidia-smi may already list only the allocated GPUs
            rows = [r for r in rows if r[0] in keep]
    return [name for _, name in rows]


def device_info() -> dict:
    cpu_model = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        cpu_model = platform.processor() or None
    try:
        cpus = len(os.sched_getaffinity(0))  # the CPUs this process may use (a SLURM allocation), not the node's
    except (AttributeError, OSError):
        cpus = os.cpu_count()
    gpus = visible_gpus()
    return {"kind": "gpu" if gpus else "cpu", "cpu_model": cpu_model, "logical_cpus": cpus, "gpus": gpus}


def boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return None


def proc_start_ticks(pid: int) -> int | None:
    """Process start time in clock ticks since boot (field 22 of /proc/<pid>/stat).

    Combined with the boot id this identifies a process instance even if its PID is reused.
    """
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:
        after = raw.rsplit(")", 1)[1].split()
        return int(after[19])
    except (IndexError, ValueError):
        return None


def process_identity(pid: int) -> dict:
    return {"pid": pid, "start_ticks": proc_start_ticks(pid), "boot_id": boot_id(), "host": socket.gethostname()}


def process_alive(identity: dict | None) -> bool:
    """True only if the recorded process instance (pid + start ticks + boot) still exists."""
    if not identity or not identity.get("pid"):
        return False
    if identity.get("host") and identity["host"] != socket.gethostname():
        return False  # cannot verify a process on another host; caller treats as not-alive-here
    if identity.get("boot_id") and boot_id() and identity["boot_id"] != boot_id():
        return False
    ticks = proc_start_ticks(int(identity["pid"]))
    if ticks is None:
        return False
    if identity.get("start_ticks") is None:
        return False  # never trust a bare PID
    return ticks == identity["start_ticks"]


# ------------------------------------------------------------------ code revision


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)


def git_root(path: Path) -> Path | None:
    try:
        res = _git(path, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return Path(res.stdout.strip())


def source_manifest(study_root: Path, source_paths: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for sp in source_paths:
        p = study_root / sp
        for f in iter_files(p):
            out[f.relative_to(study_root).as_posix()] = sha256_file(f)
    return dict(sorted(out.items()))


def source_digest(study_root: Path, source_paths: list[str]) -> str:
    return digest_obj(source_manifest(study_root, source_paths))


def deterministic_tar(study_root: Path, files: list[str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
        for rel in sorted(files):
            p = study_root / rel
            data = p.read_bytes()
            ti = tarfile.TarInfo(rel)
            ti.size = len(data)
            ti.mtime = 0
            ti.mode = 0o644
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def code_revision_info(study_root: Path, source_paths: list[str]) -> dict:
    """Return git commit / dirty state plus the patch (if dirty and tracked)."""
    root = git_root(study_root)
    if root is None:
        return {"vcs": "none"}
    head = _git(root, "rev-parse", "HEAD")
    commit = head.stdout.strip() if head.returncode == 0 else None
    rel_paths = []
    for sp in source_paths:
        rel_paths.append(os.path.relpath(study_root / sp, root))
    status = _git(root, "status", "--porcelain", "--", *rel_paths)
    dirty = bool(status.stdout.strip()) if status.returncode == 0 else None
    patch = None
    if dirty and commit:
        diff = _git(root, "diff", "HEAD", "--", *rel_paths)
        patch = diff.stdout if diff.returncode == 0 else None
    return {"vcs": "git", "commit": commit, "dirty": dirty, "patch_text": patch}
