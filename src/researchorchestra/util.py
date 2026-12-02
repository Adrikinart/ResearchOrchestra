"""Small deterministic helpers: hashing, canonical JSON, atomic writes, YAML IO."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import yaml

CHUNK = 1 << 20
EXCLUDED_DIR_NAMES = {"__pycache__", ".git", ".pytest_cache", ".ruff_cache", ".venv", ".mypy_cache"}


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(obj: Any) -> str:
    """Deterministic JSON used for digests (sorted keys, no whitespace)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest_obj(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj).encode("utf-8"))


def iter_files(root: Path, exclude_names: set[str] | None = None) -> Iterator[Path]:
    """Yield regular files under root in sorted order, skipping cache directories."""
    exclude = EXCLUDED_DIR_NAMES | (exclude_names or set())
    if root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude)
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            yield Path(dirpath) / name


def tree_manifest(paths: Iterable[Path], base: Path) -> dict[str, str]:
    """Map relative path -> sha256 for all files under the given paths."""
    out: dict[str, str] = {}
    for p in paths:
        for f in iter_files(p):
            out[f.relative_to(base).as_posix()] = sha256_file(f)
    return dict(sorted(out.items()))


def fsync_dir(path: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def dump_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=False, ensure_ascii=False, default=str) + "\n"


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, dump_json(obj))


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class _Dumper(yaml.SafeDumper):
    pass


def _str_representer(dumper: yaml.SafeDumper, data: str):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _str_representer)


def dump_yaml(obj: Any) -> str:
    return yaml.dump(obj, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


def atomic_write_yaml(path: Path, obj: Any) -> None:
    atomic_write_text(path, dump_yaml(obj))


def read_yaml(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def read_structured(path: Path) -> Any:
    if path.suffix in {".yaml", ".yml"}:
        return read_yaml(path)
    return read_json(path)


def relpath(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def is_finite_number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(float(x))


def round_display(value: float | None, decimals: int) -> str:
    """Display rounding policy: round-half-up applied to the shortest repr of the float.

    Raw values are never replaced by this string; it is used only for rendered views.
    """
    if value is None:
        return "missing"
    q = Decimal(1).scaleb(-decimals) if decimals > 0 else Decimal(1)
    return str(Decimal(repr(float(value))).quantize(q, rounding=ROUND_HALF_UP))


ROUNDING_POLICY = (
    "Display values are rounded half-up from the shortest decimal representation of the raw "
    "IEEE-754 value, to the number of decimals declared per metric; raw values are stored "
    "unrounded in CSV/JSON records."
)


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, symlinks=False, dirs_exist_ok=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def make_read_only(root: Path) -> None:
    """Remove write permission bits from files under root (defense against accidental edits)."""
    for f in iter_files(root, exclude_names=set()):
        with contextlib.suppress(OSError):
            mode = f.stat().st_mode
            f.chmod(mode & ~0o222)


def make_writable(root: Path) -> None:
    for f in iter_files(root, exclude_names=set()):
        with contextlib.suppress(OSError):
            f.chmod(f.stat().st_mode | 0o200)
    for dirpath, _dirs, _files in os.walk(root):
        with contextlib.suppress(OSError):
            Path(dirpath).chmod(Path(dirpath).stat().st_mode | 0o200)
