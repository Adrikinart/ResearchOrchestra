"""Study configuration (``researchorchestra.yaml``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from researchorchestra import SCHEMA_VERSION
from researchorchestra.util import atomic_write_text, dump_yaml, read_yaml

CONFIG_FILE = "researchorchestra.yaml"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _expand_user(v: str | None) -> str | None:
    """YAML does not expand ``~``; interpreter paths are used directly as argv[0]."""
    return str(Path(v).expanduser()) if isinstance(v, str) and v.startswith("~") else v


class ProjectSection(_M):
    id: str
    name: str
    profile: str = "generic-ml"


class PathsSection(_M):
    research: str = "research"
    src: str = "src"
    configs: str = "configs"
    data: str = "data"
    experiments: str = "experiments"
    results: str = "results"
    evidence: str = "evidence"
    manuscript: str = "manuscript"
    reviews: str = "reviews"


DEFAULT_ENV_ALLOWLIST = [
    "PYTHONHASHSEED", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
    "CUDA_VISIBLE_DEVICES", "CUBLAS_WORKSPACE_CONFIG", "CONDA_DEFAULT_ENV", "VIRTUAL_ENV",
    "LANG", "TZ",
]


class ExecutionSection(_M):
    backend: Literal["local"] = "local"
    python: str = Field(description="Interpreter substituted for {python} in experiment argv")
    env_allowlist: list[str] = Field(default_factory=lambda: list(DEFAULT_ENV_ALLOWLIST))
    package_allowlist: list[str] = Field(default_factory=lambda: ["numpy", "scipy", "torch", "scikit-learn", "pandas", "matplotlib"])
    kill_grace_seconds: float = 5.0
    cluster: dict[str, Any] | None = Field(
        default=None, description="Reserved extension point (e.g. SLURM). Not implemented in V1.")

    _expand_python = field_validator("python")(_expand_user)


class BudgetSection(_M):
    """Agreed resource budget. Changing it requires a recorded researcher decision."""

    device: Literal["cpu", "gpu"] = "cpu"
    allow_gpu: bool = False
    max_seeds_per_condition: int = 3
    max_run_timeout_seconds: int = 300
    max_runs_per_experiment: int = 12
    allow_network_downloads: bool = False
    paid_services: list[str] = Field(
        default_factory=list,
        description="External paid or LLM-backed services agents may call, e.g. paperbanana, exa, tavily, serply. "
                    "Anything not listed must not be used. Changing it is a budget decision.")


class PolicySection(_M):
    imported_historical_runs: Literal["label", "exclude"] = "label"
    require_frozen_splits: bool = True
    require_protected_split: bool = True
    forbid_secrets_in_argv: bool = True
    scientific_policy_file: str = ".researchorchestra/reference/scientific-policy.md"


class EvidenceSection(_M):
    materialize_max_bytes: int = 5_000_000
    render_figures: bool = True


class VenueSection(_M):
    name: str
    template: str = Field(description="Study-relative path to the venue LaTeX template (copied verbatim)")
    guidelines: str = Field(description="Study-relative path to venue guidelines markdown (copied verbatim)")
    anonymize: bool = True
    files: list[str] = Field(
        default_factory=list,
        description="Study-relative files or folders the template needs to compile (style and bibliography-style "
                    "files, kit sources). Export copies them into inputs/venue/, keeping each entry's own name.")


class ManuscriptSection(_M):
    venue: VenueSection | None = None
    default_profile: Literal["internal-draft"] = "internal-draft"
    target_pages_internal: int = 8
    literature_cutoff_date: str | None = None
    figure_backend: Literal["matplotlib", "paperbanana"] = Field(
        default="matplotlib",
        description="Conceptual-diagram backend for the PaperOrchestra plotting step. Data figures are always "
                    "rendered from recorded values by evidence-snapshot scripts. 'paperbanana' also requires "
                    "'paperbanana' in budget.paid_services and PAPERBANANA_PATH in the Claude session environment.")
    paperbanana_python: str | None = Field(
        default=None, description="Interpreter with PaperBanana's requirements installed (Python 3.12)")
    upstream_check_timeout_seconds: int = Field(
        default=1800, ge=1,
        description="Time limit for each pinned PaperOrchestra check script run by `ro audit claims` (the numeric "
                    "check grows with the experimental log). A check that exceeds it is recorded as timed out; the "
                    "audit itself still completes.")

    _expand_pb_python = field_validator("paperbanana_python")(_expand_user)


class ReleaseSection(_M):
    required_experiments: list[str] = Field(default_factory=list)
    allow_noncurrent_snapshot: bool = False
    block_on_any_unsupported_claim: bool = True
    require_snapshot_scientific_review: bool = True
    require_human_semantic_review: bool = True
    verified_citation_sources: list[str] = Field(
        default_factory=lambda: ["semantic_scholar"],
        description="citation_pool.json verified_via values accepted as verified (io-contract documents semantic_scholar)")


class IntegrationSection(_M):
    paperorchestra_enabled: bool = True
    nanoresearch_enabled: bool = True
    nanoresearch_workspaces: list[str] = Field(
        default_factory=list, description="Explicit NanoResearch workspace paths linked to this study")


class StudyConfig(_M):
    schema_version: str = SCHEMA_VERSION
    project: ProjectSection
    paths: PathsSection = Field(default_factory=PathsSection)
    execution: ExecutionSection
    budget: BudgetSection = Field(default_factory=BudgetSection)
    policy: PolicySection = Field(default_factory=PolicySection)
    evidence: EvidenceSection = Field(default_factory=EvidenceSection)
    manuscript: ManuscriptSection = Field(default_factory=ManuscriptSection)
    release: ReleaseSection = Field(default_factory=ReleaseSection)
    integrations: IntegrationSection = Field(default_factory=IntegrationSection)
    profile_settings: dict[str, Any] = Field(default_factory=dict)


def load_config(root: Path) -> StudyConfig:
    data = read_yaml(root / CONFIG_FILE) or {}
    return StudyConfig.model_validate(data)


HEADER = (
    "# ResearchOrchestra study configuration.\n"
    "# Paths are relative to this file. Budget and protected-protocol changes require a\n"
    "# recorded researcher decision (see .researchorchestra/reference/scientific-policy.md).\n"
)


def save_config(root: Path, cfg: StudyConfig) -> None:
    atomic_write_text(root / CONFIG_FILE, HEADER + dump_yaml(cfg.model_dump(mode="json")))
