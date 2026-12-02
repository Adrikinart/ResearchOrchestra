"""Normalize a run's raw metric output into canonical ``MetricRecord`` objects.

The run writes ``<output_dir>/metrics.json``::

    {"schema": "researchorchestra.run_metrics/1",
     "metrics": [{"name": "test_mse", "value": 0.12, "split": "test", "n_units": 500,
                  "units": "squared target units",           # optional, must match definition
                  "uncertainty": {"kind": "ci", "level": 0.95, "low": .., "high": ..,
                                  "method": "...", "n_resamples": 1000},  # optional
                  "missing_reason": "..."}]}                  # when value is null

Definitions (units, direction, aggregation, unit of analysis) come from the experiment
definition, which is authoritative. A metrics file existing is never taken as success:
every required metric must be present, finite, on the declared split, and consistent.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from researchorchestra.schemas.records import (
    ExperimentDefinition,
    MetricRecord,
    SourceLocation,
    Uncertainty,
)

RUN_METRICS_SCHEMA = "researchorchestra.run_metrics/1"


def normalize_run_metrics(
    defn: ExperimentDefinition,
    attempt_id: str,
    condition_id: str,
    seed: int | None,
    metrics_path: Path,
    metrics_rel: str,
    metrics_sha256: str | None,
    provenance_category: str,
    data_nature: str,
) -> tuple[list[MetricRecord], list[dict[str, Any]]]:
    """Return (records, issues). Issues with ``blocking=True`` fail output validation."""
    issues: list[dict[str, Any]] = []
    records: list[MetricRecord] = []

    def issue(code: str, msg: str, blocking: bool = True, **kw):
        issues.append({"code": code, "message": msg, "blocking": blocking, **kw})

    payload: Any = None
    if not metrics_path.exists():
        issue("metrics_file_missing", f"run did not write {metrics_rel}")
    else:
        try:
            payload = json.loads(metrics_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            issue("metrics_file_invalid", f"{metrics_rel} is not valid JSON: {exc}")
    entries: list[dict] = []
    if isinstance(payload, dict):
        if payload.get("schema") != RUN_METRICS_SCHEMA:
            issue("metrics_schema_unsupported",
                  f"{metrics_rel} declares schema {payload.get('schema')!r}; expected {RUN_METRICS_SCHEMA!r}")
        raw = payload.get("metrics")
        if isinstance(raw, list):
            entries = [e for e in raw if isinstance(e, dict)]
        else:
            issue("metrics_list_missing", f"{metrics_rel} has no 'metrics' list")
    elif payload is not None:
        issue("metrics_file_invalid", f"{metrics_rel} must contain a JSON object")

    by_name: dict[str, list[tuple[int, dict]]] = {}
    for idx, e in enumerate(entries):
        by_name.setdefault(str(e.get("name")), []).append((idx, e))
    declared = {m.name for m in defn.metrics}
    for name in by_name:
        if name not in declared:
            issue("unexpected_metric", f"metric {name!r} is not declared in {defn.id}; not normalized",
                  blocking=False)

    for spec in defn.metrics:
        found = by_name.get(spec.name, [])
        base = dict(
            experiment_id=defn.id, attempt_id=attempt_id, condition_id=condition_id, seed=seed,
            metric=spec.name, metric_version=spec.version, definition=spec.definition, units=spec.units,
            direction=spec.direction, split=spec.split, aggregation=spec.aggregation,
            unit_kind=spec.unit_of_analysis, provenance_category=provenance_category,
            data_nature=data_nature, analysis_kind=defn.analysis_kind, display_decimals=spec.display_decimals,
        )
        rid = f"m:{attempt_id}:{spec.name}"
        if not found:
            if spec.required:
                issue("required_metric_missing", f"required metric {spec.name!r} not reported", metric=spec.name)
            records.append(MetricRecord(
                id=rid, value=None, missing_reason="metric not reported by the run", n_units=None,
                source=SourceLocation(path=metrics_rel, sha256=metrics_sha256, pointer=None), **base))
            continue
        if len(found) > 1:
            issue("duplicate_metric", f"metric {spec.name!r} reported {len(found)} times", metric=spec.name)
        idx, e = found[0]
        pointer = f"/metrics/{idx}"
        split = e.get("split")
        if split != spec.split:
            issue("split_mismatch", f"metric {spec.name!r} reported on split {split!r}, definition says {spec.split!r}",
                  metric=spec.name)
        if "units" in e and e["units"] != spec.units:
            issue("units_mismatch", f"metric {spec.name!r} units {e['units']!r} != definition {spec.units!r}",
                  metric=spec.name)
        value = e.get("value")
        missing_reason = None
        if value is None:
            missing_reason = str(e.get("missing_reason") or "run reported null")
        elif isinstance(value, bool) or not isinstance(value, int | float):
            missing_reason = f"non-numeric value {value!r} reported"
            value = None
        elif not math.isfinite(float(value)):
            missing_reason = f"non-finite value {value!r} reported"
            value = None
        else:
            value = float(value)
        if value is None and spec.required:
            issue("required_metric_missing_value", f"required metric {spec.name!r}: {missing_reason}", metric=spec.name)
        n_units = e.get("n_units")
        if n_units is not None and (isinstance(n_units, bool) or not isinstance(n_units, int) or n_units < 0):
            issue("invalid_n_units", f"metric {spec.name!r}: n_units must be a non-negative integer", metric=spec.name)
            n_units = None
        unc = None
        if e.get("uncertainty") is not None:
            try:
                unc = Uncertainty.model_validate(e["uncertainty"])
            except ValidationError as exc:
                issue("invalid_uncertainty", f"metric {spec.name!r}: uncertainty invalid ({exc.errors()[0]['msg']})",
                      metric=spec.name)
        records.append(MetricRecord(
            id=rid, value=value, missing_reason=missing_reason, n_units=n_units, uncertainty=unc,
            source=SourceLocation(path=metrics_rel, sha256=metrics_sha256, pointer=f"{pointer}/value"), **base))
    return records, issues
