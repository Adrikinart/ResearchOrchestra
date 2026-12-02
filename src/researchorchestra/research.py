"""Recording research questions, hypotheses and experiment definitions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import ValidationError

from researchorchestra.errors import ROError, ValidationFailed
from researchorchestra.governance import check_definition_budget
from researchorchestra.project import Study
from researchorchestra.schemas.records import ExperimentDefinition, Hypothesis, ResearchQuestion
from researchorchestra.util import read_structured, utcnow


def add_question(study: Study, text: str, motivation: str = "", scope: str = "",
                 expected_contribution: str = "", origin: dict | None = None) -> ResearchQuestion:
    with study.state.transaction("ro question add", "add question") as st:
        qid = st.next_id("q")
        q = ResearchQuestion(id=qid, text=text, motivation=motivation, scope=scope,
                             expected_contribution=expected_contribution, created_at=utcnow(),
                             origin=origin or {"kind": "manual"})
        study.save_yaml(study.p("research") / "questions" / f"{qid}.yaml", q)
    return q


def add_hypothesis(study: Study, statement: str, question_id: str | None = None, rationale: str = "",
                   predictions: list[str] | None = None, exploratory: bool = False,
                   origin: dict | None = None, upstream_metadata: dict | None = None,
                   status: str = "active") -> Hypothesis:
    if question_id:
        study.question(question_id)
    with study.state.transaction("ro hypothesis add", "add hypothesis") as st:
        hid = st.next_id("h")
        h = Hypothesis(id=hid, question_id=question_id, statement=statement, rationale=rationale,
                       predictions=predictions or [], analysis_kind="exploratory" if exploratory else "confirmatory",
                       created_at=utcnow(), origin=origin or {"kind": "manual"},
                       upstream_metadata=upstream_metadata, status=status)
        study.save_yaml(study.p("research") / "hypotheses" / f"{hid}.yaml", h)
    return h


def validate_definition_data(study: Study, data: dict[str, Any]) -> tuple[ExperimentDefinition, list[str]]:
    try:
        defn = ExperimentDefinition.model_validate(data)
    except ValidationError as exc:
        raise ValidationFailed(f"invalid experiment definition:\n{exc}") from None
    warnings = []
    try:
        study.hypothesis(defn.hypothesis_id)
    except ROError:
        warnings.append(f"hypothesis {defn.hypothesis_id} is not recorded (ro hypothesis add)")
    warnings += [f"budget: {p}" for p in check_definition_budget(study, defn)]
    if not study.abs(defn.protocol.path).is_file():
        warnings.append(f"protocol document {defn.protocol.path} does not exist yet")
    if not study.abs(defn.dataset.manifest).is_file():
        warnings.append(f"dataset manifest {defn.dataset.manifest} does not exist yet (ro data register)")
    return defn, warnings


def add_experiment(study: Study, path: Path) -> tuple[ExperimentDefinition, list[str]]:
    data = read_structured(path)
    if not isinstance(data, dict):
        raise ValidationFailed(f"{path} must contain a mapping")
    with study.state.transaction("ro experiment add", f"add {path.name}") as st:
        if not data.get("id"):
            existing = {d.id for d in study.definitions()}
            n = st.counters.get("exp", 0) + 1
            while f"exp-{n:03d}" in existing or study.experiment_dir(f"exp-{n:03d}").exists():
                n += 1
            st.counters["exp"] = n
            data["id"] = f"exp-{n:03d}"
        elif study.definition_path(data["id"]).exists():
            raise ROError(f"{data['id']} already exists",
                          hint="edit experiments/<id>/definition.yaml directly (changes make affected runs stale)")
        defn, warnings = validate_definition_data(study, data)
        study.experiment_dir(defn.id).mkdir(parents=True, exist_ok=True)
        study.save_yaml(study.definition_path(defn.id), defn)
    return defn, warnings
