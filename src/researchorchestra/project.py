"""The ``Study`` handle: paths, configuration, record IO and state access."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from researchorchestra.config import CONFIG_FILE, StudyConfig, load_config
from researchorchestra.errors import NotAStudyError, ROError
from researchorchestra.schemas.records import (
    AgentTask,
    DatasetManifest,
    EvidenceSnapshot,
    ExperimentDefinition,
    ExperimentProposal,
    Hypothesis,
    MetricRecord,
    ResearchQuestion,
    ReviewFinding,
    RunAttempt,
)
from researchorchestra.state import StateStore
from researchorchestra.util import (
    atomic_write_json,
    atomic_write_yaml,
    read_json,
    read_structured,
    relpath,
)

M = TypeVar("M", bound=BaseModel)
RO_DIR = ".researchorchestra"


def load_model(model: type[M], path: Path) -> M:
    try:
        data = read_structured(path)
    except FileNotFoundError:
        raise ROError(f"record not found: {path}") from None
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ROError(f"invalid {model.__name__} record in {path}:\n{exc}",
                      hint="fix the record or regenerate it with the CLI") from None


class Study:
    def __init__(self, root: Path):
        self.root = root.resolve()
        if not (self.root / CONFIG_FILE).exists():
            raise NotAStudyError(f"no {CONFIG_FILE} in {self.root}",
                                 hint="run `ro init <path>` or pass --study <path>")
        self.config: StudyConfig = load_config(self.root)
        self.ro_dir = self.root / RO_DIR
        self.state = StateStore(self.ro_dir)

    @classmethod
    def find(cls, start: Path | None = None) -> Study:
        cur = (start or Path.cwd()).resolve()
        for cand in [cur, *cur.parents]:
            if (cand / CONFIG_FILE).exists():
                return cls(cand)
        raise NotAStudyError(f"no {CONFIG_FILE} found in {cur} or its parents",
                             hint="run `ro init <path>` or pass --study <path>")

    # ------------------------------------------------------------------ paths
    def p(self, key: str) -> Path:
        return self.root / getattr(self.config.paths, key)

    def rel(self, path: Path) -> str:
        return relpath(path, self.root)

    def abs(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    @property
    def tasks_dir(self) -> Path:
        return self.ro_dir / "tasks"

    def experiment_dir(self, exp_id: str) -> Path:
        return self.p("experiments") / exp_id

    def attempts_dir(self, exp_id: str) -> Path:
        return self.experiment_dir(exp_id) / "attempts"

    def attempt_results_dir(self, exp_id: str, run_key: str, attempt_id: str) -> Path:
        return self.p("results") / exp_id / run_key / attempt_id

    # ------------------------------------------------------------------ records
    def save_yaml(self, path: Path, model: BaseModel) -> None:
        atomic_write_yaml(path, model.model_dump(mode="json", exclude_none=False))

    def save_json(self, path: Path, model: BaseModel) -> None:
        atomic_write_json(path, model.model_dump(mode="json"))

    def questions(self) -> list[ResearchQuestion]:
        d = self.p("research") / "questions"
        return [load_model(ResearchQuestion, f) for f in sorted(d.glob("*.yaml"))]

    def hypotheses(self) -> list[Hypothesis]:
        d = self.p("research") / "hypotheses"
        return [load_model(Hypothesis, f) for f in sorted(d.glob("*.yaml"))]

    def hypothesis(self, hid: str) -> Hypothesis:
        return load_model(Hypothesis, self.p("research") / "hypotheses" / f"{hid}.yaml")

    def question(self, qid: str) -> ResearchQuestion:
        return load_model(ResearchQuestion, self.p("research") / "questions" / f"{qid}.yaml")

    def definition_path(self, exp_id: str) -> Path:
        return self.experiment_dir(exp_id) / "definition.yaml"

    def definition(self, exp_id: str) -> ExperimentDefinition:
        path = self.definition_path(exp_id)
        if not path.exists():
            raise ROError(f"unknown experiment {exp_id}", hint="list experiments with `ro status`")
        return load_model(ExperimentDefinition, path)

    def definitions(self) -> list[ExperimentDefinition]:
        d = self.p("experiments")
        return [load_model(ExperimentDefinition, f) for f in sorted(d.glob("exp-*/definition.yaml"))]

    def attempts(self, exp_id: str) -> list[RunAttempt]:
        d = self.attempts_dir(exp_id)
        out = [load_model(RunAttempt, f) for f in sorted(d.glob("*.json"))]
        return sorted(out, key=lambda a: (a.run_key, a.attempt_number))

    def attempt_path(self, exp_id: str, attempt_id: str) -> Path:
        return self.attempts_dir(exp_id) / f"{attempt_id}.json"

    def attempt(self, exp_id: str, attempt_id: str) -> RunAttempt:
        return load_model(RunAttempt, self.attempt_path(exp_id, attempt_id))

    def metric_records(self, attempt: RunAttempt) -> list[MetricRecord]:
        path = self.attempt_results_dir(attempt.experiment_id, attempt.run_key, attempt.id) / "metric_records.json"
        if not path.exists():
            return []
        return [MetricRecord.model_validate(r) for r in read_json(path)]

    def dataset_manifest_path(self, dataset_id: str) -> Path:
        return self.p("data") / "manifests" / f"{dataset_id}.json"

    def dataset_manifest(self, rel_path: str) -> DatasetManifest:
        return load_model(DatasetManifest, self.abs(rel_path))

    def snapshot_dir(self, snap_id: str) -> Path:
        return self.p("evidence") / snap_id

    def snapshot(self, snap_id: str) -> EvidenceSnapshot:
        return load_model(EvidenceSnapshot, self.snapshot_dir(snap_id) / "snapshot.json")

    def snapshots(self) -> list[EvidenceSnapshot]:
        d = self.p("evidence")
        return [load_model(EvidenceSnapshot, f) for f in sorted(d.glob("ev-*/snapshot.json"))]

    def manuscript_dir(self, ms_id: str) -> Path:
        return self.p("manuscript") / ms_id

    def task_path(self, task_id: str) -> Path:
        return self.tasks_dir / task_id / "task.json"

    def task(self, task_id: str) -> AgentTask:
        return load_model(AgentTask, self.task_path(task_id))

    def tasks(self) -> list[AgentTask]:
        return [load_model(AgentTask, f) for f in sorted(self.tasks_dir.glob("*/task.json"))]

    def findings(self) -> list[ReviewFinding]:
        d = self.p("reviews") / "findings"
        return [load_model(ReviewFinding, f) for f in sorted(d.glob("*.yaml"))]

    def proposals(self) -> list[ExperimentProposal]:
        d = self.p("reviews") / "proposals"
        return [load_model(ExperimentProposal, f) for f in sorted(d.glob("*.yaml"))]

    def proposal_path(self, pid: str) -> Path:
        return self.p("reviews") / "proposals" / f"{pid}.yaml"
