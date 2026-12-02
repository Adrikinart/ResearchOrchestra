"""Bounded local executor.

Runs one argument vector (never a shell string) with an explicit working directory,
captures stdout/stderr to files, enforces a timeout, records cancellation, and cleans
up the whole process group. SLURM/cluster execution is a documented extension point
(``execution.cluster`` in researchorchestra.yaml) and is not implemented in V1.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from researchorchestra.util import utcnow


@dataclass
class ExecResult:
    status: str  # succeeded | failed | timed_out | cancelled | launch_error
    exit_code: int | None
    started_at: str
    ended_at: str
    duration_seconds: float
    pid: int | None
    message: str = ""
    extra: dict = field(default_factory=dict)


class _Cancelled(Exception):
    pass


def _kill_group(pgid: int, grace: float) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGKILL)


def run_bounded(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    stdout_path: Path,
    stderr_path: Path,
    timeout_seconds: float,
    on_start: Callable[[int], None] | None = None,
    kill_grace_seconds: float = 5.0,
) -> ExecResult:
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    started = utcnow()
    t0 = time.monotonic()
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        try:
            proc = subprocess.Popen(
                argv, cwd=str(cwd), env=env, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                start_new_session=True, close_fds=True,
            )
        except OSError as exc:
            return ExecResult("launch_error", None, started, utcnow(), time.monotonic() - t0, None,
                              message=f"could not start process: {exc}")
        pgid = proc.pid  # start_new_session => the child leads its own process group

        previous = {}

        def _raise_cancel(signum, _frame):
            raise _Cancelled(signal.Signals(signum).name)

        for sig in (signal.SIGTERM, signal.SIGHUP):
            with contextlib.suppress(ValueError):  # not in main thread
                previous[sig] = signal.signal(sig, _raise_cancel)
        try:
            if on_start is not None:
                on_start(proc.pid)
            try:
                rc = proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                _kill_group(pgid, kill_grace_seconds)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=kill_grace_seconds + 5)
                return ExecResult("timed_out", proc.returncode, started, utcnow(), time.monotonic() - t0, proc.pid,
                                  message=f"exceeded timeout of {timeout_seconds}s; process group terminated")
            # Clean up any descendants left behind in the group.
            _kill_group(pgid, 0.5)
            status = "succeeded" if rc == 0 else "failed"
            msg = "" if rc == 0 else (f"terminated by signal {-rc}" if rc < 0 else f"exit code {rc}")
            return ExecResult(status, rc, started, utcnow(), time.monotonic() - t0, proc.pid, message=msg)
        except (KeyboardInterrupt, _Cancelled) as exc:
            _kill_group(pgid, kill_grace_seconds)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=kill_grace_seconds + 5)
            reason = "KeyboardInterrupt" if isinstance(exc, KeyboardInterrupt) else str(exc)
            return ExecResult("cancelled", proc.returncode, started, utcnow(), time.monotonic() - t0, proc.pid,
                              message=f"cancelled by {reason}; process group terminated")
        finally:
            for sig, handler in previous.items():
                with contextlib.suppress(ValueError, TypeError):
                    signal.signal(sig, handler)
