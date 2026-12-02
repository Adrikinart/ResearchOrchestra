"""Canonical orchestration state: one JSON document, atomic updates, a project lock,
and an append-only change journal.

Crash model: every transaction appends its item-level diff to ``history.jsonl`` *before*
atomically replacing ``state.json``. A journal entry whose revision is newer than the
state file therefore marks a transaction that did not commit; it is ignored (and
reported) on load. Earlier states can be reconstructed from the journal diffs.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from researchorchestra import SCHEMA_VERSION
from researchorchestra.errors import LockTimeoutError, ROError
from researchorchestra.util import atomic_write_json, read_json, utcnow

try:  # POSIX advisory locks; native Windows is not supported in V1 (use WSL).
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

ItemStatus = Literal["pending", "awaiting_agent", "running", "completed", "failed", "blocked", "stale"]


class StageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    status: ItemStatus = "pending"
    depends_on: list[str] = Field(default_factory=list)
    fingerprint: str | None = None
    inputs: dict[str, str] = Field(default_factory=dict)
    outputs: dict[str, str] = Field(default_factory=dict)
    revision: dict[str, str] = Field(default_factory=dict)
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str | None = None
    machine_validation: dict[str, Any] | None = None
    scientific_review: dict[str, Any] | None = None
    task_id: str | None = None
    stale_reason: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class State(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str
    revision: int = 0
    updated_at: str | None = None
    counters: dict[str, int] = Field(default_factory=dict)
    items: dict[str, StageItem] = Field(default_factory=dict)
    active_snapshot: str | None = None
    integration_revisions: dict[str, str] = Field(default_factory=dict)

    def next_id(self, prefix: str, width: int = 3) -> str:
        n = self.counters.get(prefix, 0) + 1
        self.counters[prefix] = n
        return f"{prefix}-{n:0{width}d}"

    def upsert(self, item: StageItem) -> StageItem:
        item.updated_at = utcnow()
        self.items[item.id] = item
        return item

    def dependents(self, item_id: str) -> list[str]:
        """Transitive dependents of an item."""
        out: list[str] = []
        frontier = [item_id]
        seen = {item_id}
        while frontier:
            cur = frontier.pop()
            for it in self.items.values():
                if cur in it.depends_on and it.id not in seen:
                    seen.add(it.id)
                    out.append(it.id)
                    frontier.append(it.id)
        return out


class StateStore:
    def __init__(self, ro_dir: Path):
        self.ro_dir = ro_dir
        self.state_path = ro_dir / "state.json"
        self.history_path = ro_dir / "history.jsonl"
        self.lock_path = ro_dir / "lock"
        self._lock_depth = 0
        self._lock_fd: int | None = None

    # ------------------------------------------------------------- init/read
    def initialize(self, project_id: str) -> State:
        self.ro_dir.mkdir(parents=True, exist_ok=True)
        if self.state_path.exists():
            return self.read()
        st = State(project_id=project_id, updated_at=utcnow())
        atomic_write_json(self.state_path, st.model_dump(mode="json"))
        return st

    def read(self) -> State:
        if not self.state_path.exists():
            raise ROError(f"state file missing: {self.state_path}", hint="run `ro init` or `ro doctor`")
        return State.model_validate(read_json(self.state_path))

    def uncommitted_journal_entries(self) -> list[dict]:
        """Journal entries newer than the committed state (interrupted transactions)."""
        if not self.history_path.exists():
            return []
        rev = self.read().revision
        out = []
        with open(self.history_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    out.append({"corrupt_line": line[:200]})
                    continue
                if entry.get("revision", 0) > rev:
                    out.append(entry)
        return out

    # ------------------------------------------------------------- locking
    @contextlib.contextmanager
    def lock(self, timeout: float = 60.0) -> Iterator[None]:
        if fcntl is None:  # pragma: no cover
            raise ROError("project locking requires POSIX fcntl", hint="use Linux or WSL")
        if self._lock_depth > 0:  # re-entrant within one process
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
            return
        self.ro_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    holder = ""
                    with contextlib.suppress(OSError):
                        holder = Path(self.lock_path).read_text()[:300]
                    os.close(fd)
                    raise LockTimeoutError(
                        "project is locked by another ResearchOrchestra process",
                        hint="wait for it to finish; the OS releases the lock automatically if it died",
                        details={"holder": holder},
                    ) from None
                time.sleep(0.1)
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "at": utcnow()}).encode())
        self._lock_fd = fd
        self._lock_depth = 1
        try:
            yield
        finally:
            self._lock_depth = 0
            self._lock_fd = None
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    # ------------------------------------------------------------- transactions
    @contextlib.contextmanager
    def transaction(self, actor: str, action: str) -> Iterator[State]:
        with self.lock():
            before = self.read()
            st = before.model_copy(deep=True)
            yield st
            after_dump = st.model_dump(mode="json")
            before_dump = before.model_dump(mode="json")
            if after_dump == before_dump:
                return
            st.revision = before.revision + 1
            st.updated_at = utcnow()
            changes: dict[str, Any] = {}
            keys = set(before_dump["items"]) | set(after_dump["items"])
            for k in sorted(keys):
                b = before_dump["items"].get(k)
                a = st.items[k].model_dump(mode="json") if k in st.items else None
                if a != b:
                    changes[k] = {"before": b, "after": a}
            top = {
                k: {"before": before_dump[k], "after": after_dump[k]}
                for k in ("counters", "active_snapshot", "integration_revisions")
                if before_dump[k] != after_dump[k]
            }
            entry = {"revision": st.revision, "at": st.updated_at, "actor": actor, "action": action,
                     "item_changes": changes, "top_level_changes": top}
            with open(self.history_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            atomic_write_json(self.state_path, st.model_dump(mode="json"))
