"""Canonical, versioned ResearchOrchestra records.

All records carry ``schema_version``. Records owned by ResearchOrchestra forbid unknown
fields so typos fail loudly; upstream metadata that this package does not understand is
preserved verbatim in explicit ``upstream_metadata`` fields without assigned meaning.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from researchorchestra import SCHEMA_VERSION


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True, validate_assignment=True)
    schema_version: str = SCHEMA_VERSION


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True, validate_assignment=True)


# ---------------------------------------------------------------- enums


class Direction(StrEnum):
    minimize = "minimize"
    maximize = "maximize"
    none = "none"
    unknown = "unknown"  # not recorded by an imported upstream source


class ProvenanceCategory(StrEnum):
    fresh_execution = "fresh_execution"
    imported_historical = "imported_historical"
    test_fixture = "test_fixture"


class DataNature(StrEnum):
    synthetic = "synthetic"
    real_world = "real_world"
    unknown = "unknown"


class AttemptStatus(StrEnum):
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    timed_out = "timed_out"
    cancelled = "cancelled"
    interrupted = "interrupted"
    unknown = "unknown"  # imported runs whose execution status could not be established


class AnalysisKind(StrEnum):
    confirmatory = "confirmatory"
    exploratory = "exploratory"


class SemanticVerdict(StrEnum):
    supported = "supported"
    partially_supported = "partially_supported"
    not_supported = "not_supported"
    needs_review = "needs_review"


# ---------------------------------------------------------------- shared parts


class ArtifactReference(Strict):
    """A content-addressed reference to a file. ``path`` is relative to the study root
    for ``storage == 'study'`` and absolute (or URI) for ``external`` storage."""

    path: str
    sha256: str | None = None
    bytes: int | None = None
    role: str = "artifact"
    storage: Literal["study", "external", "snapshot"] = "study"
    hash_scope: str = "sha256 of full file bytes"
    immutable_location: str | None = None
    note: str | None = None


class SourceLocation(Strict):
    """Precise location of a value inside an artifact."""

    path: str
    sha256: str | None = None
    pointer: str | None = Field(default=None, description="JSON pointer (RFC 6901) or 'csv:row=..,col=..'")


class Uncertainty(Strict):
    kind: Literal["ci", "std", "sem", "iqr", "other"]
    level: float | None = Field(default=None, description="e.g. 0.95 for a 95% interval")
    low: float | None = None
    high: float | None = None
    value: float | None = None
    method: str = Field(description="How the estimate was actually computed")
    n_resamples: int | None = None


class Decision(Record):
    id: str
    subject: str = Field(description="Record id the decision is about, e.g. P-001")
    outcome: Literal["accepted", "rejected", "deferred"]
    decided_by: str
    role: Literal["researcher", "agent"]
    rationale: str
    at: str
    changes_protected_protocol: bool = False
    changes_scope: bool = False
    changes_budget: bool = False
    fingerprint: str | None = Field(
        default=None, description="Digest of what was accepted (budget or protocol), when the decision covers one")
    recorded_by: str | None = Field(
        default=None, description="Who entered the decision when that is not the decider, e.g. an agent acting on "
                                  "the researcher's explicit instruction")
    recorded_by_kind: Literal["human", "agent"] | None = None


class SemanticReview(Strict):
    """A labeled judgment. Never produced by deterministic code."""

    verdict: SemanticVerdict
    reviewer: str
    reviewer_kind: Literal["human", "agent"]
    rationale: str
    at: str
    label: Literal["judgment"] = "judgment"


# ---------------------------------------------------------------- research records


class Project(Record):
    id: str
    name: str
    created_at: str
    profile: str = "generic-ml"
    researchorchestra_version: str


class ResearchQuestion(Record):
    id: str
    text: str
    motivation: str = ""
    scope: str = ""
    expected_contribution: str = ""
    status: Literal["open", "answered", "retired"] = "open"
    status_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Recorded status changes, oldest first (at, from, to, by, kind, rationale); set only through ro")
    origin: dict[str, Any] = Field(default_factory=lambda: {"kind": "manual"})
    created_at: str


class Hypothesis(Record):
    id: str
    question_id: str | None = None
    statement: str
    rationale: str = ""
    predictions: list[str] = Field(default_factory=list)
    analysis_kind: AnalysisKind = AnalysisKind.confirmatory
    status: Literal["draft", "active", "retired"] = "active"
    status_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Recorded status changes, oldest first (at, from, to, by, kind, rationale); set only through ro")
    label: Literal["hypothesis"] = "hypothesis"
    origin: dict[str, Any] = Field(default_factory=lambda: {"kind": "manual"})
    upstream_metadata: dict[str, Any] | None = None
    created_at: str


class MetricSpec(Strict):
    name: str
    version: str = "1"
    definition: str
    units: str
    direction: Direction
    split: str
    aggregation: str = Field(description="How the per-run value is computed, e.g. 'mean over test examples'")
    unit_of_analysis: str = Field(description="What one independent unit is, e.g. 'test example'")
    primary: bool = False
    required: bool = True
    display_decimals: int = Field(default=4, ge=0, le=12)
    label: str | None = None


class Condition(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    label: str
    role: Literal["baseline", "treatment", "ablation", "control"]
    description: str = ""
    config_overrides: dict[str, Any] = Field(default_factory=dict)


class Comparison(Strict):
    kind: Literal["baseline_vs_variant", "ablation", "multi_condition"]
    description: str
    baseline: str
    treatments: list[str]


class SplitPolicy(Strict):
    method: str
    seed: int | None = None
    protected_splits: list[str] = Field(default_factory=lambda: ["test"])
    selection_split: str | None = Field(default="val", description="Split used for any model selection")
    grouping_keys: list[str] = Field(default_factory=list,
                                     description="Identities that must not cross splits (e.g. subject, scene)")
    frozen: bool = True
    notes: str = ""


class DatasetSpec(Strict):
    id: str
    manifest: str = Field(description="Study-relative path to the dataset manifest (data/manifests/<id>.json)")
    split_policy: SplitPolicy


class OutputContract(Strict):
    metrics_file: str = "metrics.json"
    required_files: list[str] = Field(default_factory=list)


class CommandSpec(Strict):
    argv: list[str] = Field(min_length=1, description="Argument vector; placeholders {python} {seed} {condition} {output_dir} {config} {study}")
    cwd: str = "."
    env: dict[str, str] = Field(default_factory=dict, description="Non-secret environment overrides")
    output_contract: OutputContract = Field(default_factory=OutputContract)


class ResourceLimits(Strict):
    device: Literal["cpu", "gpu"] = "cpu"
    timeout_seconds: int = Field(default=120, gt=0)
    max_attempts_per_run: int = Field(default=2, ge=1)
    cpu_threads: int = Field(default=1, ge=1)
    max_parallel: Literal[1] = 1


class ProtocolRef(Strict):
    id: str
    version: str
    path: str


class ExperimentDefinition(Record):
    id: str = Field(pattern=r"^exp-[0-9]{3,}$")
    version: int = 1
    title: str
    hypothesis_id: str
    protocol: ProtocolRef
    analysis_kind: AnalysisKind = AnalysisKind.confirmatory
    comparison: Comparison
    conditions: list[Condition] = Field(min_length=1)
    dataset: DatasetSpec
    command: CommandSpec
    config: str | None = Field(default=None, description="Study-relative path to the base configuration file")
    metrics: list[MetricSpec] = Field(min_length=1)
    seeds: list[int | None] = Field(
        min_length=1, description="Seeds per condition; null is allowed only for imported runs whose seed was not recorded")
    resources: ResourceLimits = Field(default_factory=ResourceLimits)
    source_paths: list[str] = Field(default_factory=lambda: ["src"])
    status: Literal["defined", "needs_definition", "retired"] = "defined"
    status_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Recorded status changes (defined <-> retired), oldest first; set only through ro experiment "
                    "set-status. Not part of any run fingerprint")
    origin: dict[str, Any] = Field(default_factory=lambda: {"kind": "manual"})
    upstream_link: dict[str, Any] | None = Field(
        default=None, description="Link to an upstream workspace whose execution status must be respected")
    notes: str = ""

    @model_validator(mode="after")
    def _check(self) -> ExperimentDefinition:
        ids = [c.id for c in self.conditions]
        if len(set(ids)) != len(ids):
            raise ValueError("condition ids must be unique")
        if self.comparison.baseline not in ids:
            raise ValueError(f"comparison.baseline '{self.comparison.baseline}' is not a condition id")
        for t in self.comparison.treatments:
            if t not in ids:
                raise ValueError(f"comparison treatment '{t}' is not a condition id")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("seeds must be unique")
        if None in self.seeds and (self.origin or {}).get("kind") != "nanoresearch_import":
            raise ValueError("a null seed is only allowed for imported historical runs")
        names = [m.name for m in self.metrics]
        if len(set(names)) != len(names):
            raise ValueError("metric names must be unique within an experiment (encode the split in the name, e.g. test_mse)")
        return self

    def condition(self, cid: str) -> Condition:
        for c in self.conditions:
            if c.id == cid:
                return c
        raise KeyError(cid)


class DatasetFile(Strict):
    path: str
    sha256: str | None
    bytes: int | None = None
    storage: Literal["study", "external"] = "study"


class DatasetManifest(Record):
    id: str
    description: str
    nature: DataNature
    files: list[DatasetFile]
    split_manifest: DatasetFile | None = None
    split_sizes: dict[str, int] = Field(default_factory=dict)
    hashing_scope: str = "sha256 over the full bytes of every listed file and of the split manifest"
    generated_by: str | None = Field(default=None, description="Declared generator command (not executed by ResearchOrchestra)")
    identity_fields: dict[str, Any] = Field(default_factory=dict, description="Profile identity fields, e.g. subjects/scenes")
    registered_at: str
    digest: str = Field(description="Digest over file hashes and split manifest hash")


# ---------------------------------------------------------------- execution records


class CodeRevision(Strict):
    vcs: Literal["git", "none"]
    commit: str | None = None
    dirty: bool | None = None
    patch: ArtifactReference | None = None
    source_manifest: ArtifactReference | None = None
    source_snapshot: ArtifactReference | None = None
    source_digest: str = Field(description="Digest over (relative path, sha256) of files under source_paths")
    source_paths: list[str]


class EnvironmentInfo(Strict):
    python: str | None = None
    executable: str | None = None
    platform: str | None = None
    packages: dict[str, str] = Field(default_factory=dict)
    env_allowlist: dict[str, str] = Field(default_factory=dict)
    note: str = "Only allow-listed environment variables are recorded."


class DeviceInfo(Strict):
    kind: Literal["cpu", "gpu", "unknown"] = "cpu"
    cpu_model: str | None = None
    logical_cpus: int | None = None
    gpus: list[str] = Field(default_factory=list)


class DatasetIdentity(Strict):
    id: str
    manifest_path: str
    manifest_digest: str | None
    split_manifest_sha256: str | None = None
    hashing_scope: str
    nature: DataNature


class FailureInfo(Strict):
    kind: Literal["nonzero_exit", "timeout", "cancelled", "output_contract", "interrupted", "launch_error", "unknown"]
    message: str


class Exclusion(Strict):
    reason: str
    by: str
    at: str


class AttemptProvenance(Strict):
    category: ProvenanceCategory
    data_nature: DataNature
    executor: str = "researchorchestra.local"
    gaps: list[str] = Field(default_factory=list, description="Provenance fields that could not be established")
    notes: str = ""


class RunAttempt(Record):
    id: str
    experiment_id: str
    experiment_version: int | None = None
    definition_digest: str | None = None
    condition_id: str
    seed: int | None
    run_key: str
    attempt_number: int
    retry_of: str | None = None
    argv: list[str] | None
    cwd: str | None
    started_at: str | None
    ended_at: str | None = None
    duration_seconds: float | None = None
    status: AttemptStatus
    exit_code: int | None = None
    failure: FailureInfo | None = None
    process: dict[str, Any] | None = Field(default=None, description="pid, start ticks, boot id, host")
    logs: dict[str, ArtifactReference] = Field(default_factory=dict)
    code: CodeRevision | None = None
    config: dict[str, Any] | None = Field(default=None, description="resolved values, path and digest")
    environment: EnvironmentInfo | None = None
    device: DeviceInfo | None = None
    dataset: DatasetIdentity | None = None
    outputs: list[ArtifactReference] = Field(default_factory=list)
    output_validation: dict[str, Any] | None = None
    fingerprint: str | None = None
    provenance: AttemptProvenance
    exclusion: Exclusion | None = None
    upstream_metadata: dict[str, Any] | None = None

    @property
    def included(self) -> bool:
        return self.status == AttemptStatus.succeeded and self.exclusion is None


class MetricRecord(Record):
    id: str
    experiment_id: str
    attempt_id: str | None
    condition_id: str
    seed: int | None
    metric: str
    metric_version: str
    definition: str
    value: float | None
    missing_reason: str | None = None
    units: str
    direction: Direction
    split: str
    aggregation: str
    n_units: int | None
    unit_kind: str
    uncertainty: Uncertainty | None = None
    source: SourceLocation
    derived_from: list[str] = Field(default_factory=list)
    provenance_category: ProvenanceCategory
    data_nature: DataNature
    analysis_kind: AnalysisKind = AnalysisKind.confirmatory
    display_decimals: int = 4
    notes: str = ""

    @model_validator(mode="after")
    def _missing(self) -> MetricRecord:
        if self.value is None and not self.missing_reason:
            raise ValueError("a missing value requires missing_reason (never convert missing to zero)")
        return self


# ---------------------------------------------------------------- evidence & manuscripts


class TableRef(Strict):
    id: str
    title: str
    csv: str
    markdown: str
    latex: str
    columns: list[str]
    rounding: str


class FigureRef(Strict):
    id: str
    title: str
    data_csv: str
    script: str
    image: str | None
    status: Literal["rendered", "not_rendered"]
    reason: str | None = None


class SnapshotExperiment(Strict):
    id: str
    version: int
    definition_digest: str
    run_fingerprints: dict[str, str]


class EvidenceSnapshot(Record):
    id: str
    created_at: str
    title: str
    experiments: list[SnapshotExperiment]
    included_attempts: list[str]
    excluded_attempts: list[dict[str, Any]] = Field(default_factory=list)
    unsuccessful_attempts: list[dict[str, Any]] = Field(default_factory=list)
    records: dict[str, str]
    tables: list[TableRef]
    figures: list[FigureRef]
    limitations: list[str]
    external_artifacts: list[ArtifactReference] = Field(default_factory=list)
    policy: dict[str, Any]
    content_digest: str = Field(description="Digest of the selection and all materialized evidence content")
    supersedes: str | None = None
    generator: dict[str, str]


class ClaimEvidenceRef(Strict):
    cell: str | None = Field(default=None, description="<table_id>/<row_key>/<column_key> from the export cell map")
    metric_record: str | None = None
    snapshot_id: str | None = None

    @model_validator(mode="after")
    def _one(self) -> ClaimEvidenceRef:
        if not (self.cell or self.metric_record):
            raise ValueError("evidence reference needs 'cell' or 'metric_record'")
        return self


class ManuscriptClaim(Strict):
    id: str = Field(pattern=r"^C[0-9]{3,}$")
    text: str
    kind: Literal["headline_result", "numeric_result", "comparison", "qualitative", "cited_fact", "method_description"]
    headline: bool = False
    evidence: list[ClaimEvidenceRef] = Field(default_factory=list)
    literature: list[str] = Field(default_factory=list, description="BibTeX keys")
    location: dict[str, Any] | None = None
    review: SemanticReview | None = None


class ClaimRegistry(Record):
    manuscript_id: str
    snapshot_id: str
    claims: list[ManuscriptClaim] = Field(default_factory=list)


class ReviewFinding(Record):
    id: str
    review_pass: str = Field(description="e.g. 'methodology review pass 1' (a separate pass, not guaranteed independent reasoning)")
    reviewer: str
    reviewer_kind: Literal["human", "agent"]
    manuscript_id: str | None = None
    snapshot_id: str | None = None
    severity: Literal["critical", "major", "minor"]
    category: str
    text: str
    rationale: str
    affected_claims: list[str] = Field(default_factory=list)
    disagrees_with: list[str] = Field(default_factory=list)
    status: Literal["open", "addressed", "declined"] = "open"
    status_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Recorded status changes, oldest first (at, from, to, by, kind, rationale); set only through ro")
    link_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Recorded changes of manuscript_id/snapshot_id, oldest first (at, field, from, to, by, kind, "
                    "rationale); set only through ro review link")
    label: Literal["judgment"] = "judgment"
    created_at: str


class ResourceEstimate(Strict):
    estimate: float
    low: float
    high: float
    unit: str

    @model_validator(mode="after")
    def _order(self) -> ResourceEstimate:
        if not (self.low <= self.estimate <= self.high):
            raise ValueError("resource estimate must satisfy low <= estimate <= high")
        return self


class ExperimentProposal(Record):
    id: str
    title: str
    motivating_findings: list[str] = Field(min_length=1)
    affected_claims: list[str] = Field(default_factory=list)
    hypothesis: str
    comparison: str
    datasets_splits: str
    metrics: list[str] = Field(min_length=1)
    estimated_resources: dict[str, ResourceEstimate]
    resource_uncertainty_note: str
    expected_artifacts: list[str] = Field(min_length=1)
    changes_protected_protocol: bool = False
    changes_scope: bool = False
    exceeds_budget: bool = False
    draft_definition: dict[str, Any] | None = Field(
        default=None, description="Optional complete ExperimentDefinition body used on acceptance")
    status: Literal["proposed", "accepted", "rejected", "deferred"] = "proposed"
    decision_id: str | None = None
    resulting_experiment_id: str | None = None
    amendments: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Amendments made before the decision, oldest first (at, by, kind, reason, previous: the earlier "
                    "value of every changed field); set only through ro proposal amend")
    created_at: str


class TaskOutput(Strict):
    path: str
    required: bool = True
    description: str = ""


class TaskInstruction(Strict):
    path: str
    revision: str | None = None
    sha256: str | None = None
    description: str = ""


class AgentTask(Record):
    """A packet describing work the host Claude Code session must perform.

    Creating a task never means the stage ran. Status stays ``awaiting_agent`` until
    ``ro task complete`` validates the produced artifacts.
    """

    id: str
    kind: str
    title: str
    status: Literal["awaiting_agent", "completed", "failed_validation", "cancelled", "superseded"] = "awaiting_agent"
    created_at: str
    stage_item: str | None = None
    workspace: str | None = None
    inputs: list[ArtifactReference] = Field(default_factory=list)
    instructions: list[TaskInstruction] = Field(default_factory=list)
    expected_outputs: list[TaskOutput] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    completion_checks: list[str] = Field(default_factory=list)
    recovery: list[str] = Field(default_factory=list)
    related: dict[str, Any] = Field(default_factory=dict)
    completion: dict[str, Any] | None = None


ALL_RECORD_MODELS: dict[str, type[BaseModel]] = {
    "Project": Project,
    "ResearchQuestion": ResearchQuestion,
    "Hypothesis": Hypothesis,
    "ExperimentDefinition": ExperimentDefinition,
    "DatasetManifest": DatasetManifest,
    "RunAttempt": RunAttempt,
    "MetricRecord": MetricRecord,
    "ArtifactReference": ArtifactReference,
    "EvidenceSnapshot": EvidenceSnapshot,
    "ManuscriptClaim": ManuscriptClaim,
    "ClaimRegistry": ClaimRegistry,
    "ReviewFinding": ReviewFinding,
    "ExperimentProposal": ExperimentProposal,
    "Decision": Decision,
    "AgentTask": AgentTask,
}
