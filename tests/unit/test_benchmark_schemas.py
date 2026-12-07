"""Unit tests for strict benchmark YAML and DTO schema validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from evalbench.schemas.benchmark import (
    BenchmarkYaml,
    CaseDifficulty,
    CaseYaml,
    RubricDimensionYaml,
)


def _valid_guide() -> dict[str, str]:
    return {"0": "bad", "1": "poor", "2": "partial", "3": "good", "4": "exact"}


def test_rubric_dimension_validation_edge_cases() -> None:
    with pytest.raises(ValidationError, match="snake_case"):
        RubricDimensionYaml(
            key="Bad-Key",
            name="Bad",
            description="Desc",
            pass_threshold=3,
            scoring_guide=_valid_guide(),
        )

    with pytest.raises(ValidationError, match="scale_min must be strictly less"):
        RubricDimensionYaml(
            key="good_key",
            name="Name",
            description="Desc",
            scale_min=4,
            scale_max=4,
            pass_threshold=4,
            scoring_guide={"4": "x"},
        )

    with pytest.raises(ValidationError, match="pass_threshold"):
        RubricDimensionYaml(
            key="good_key",
            name="Name",
            description="Desc",
            pass_threshold=5,
            scoring_guide=_valid_guide(),
        )

    with pytest.raises(ValidationError, match="missing score level"):
        RubricDimensionYaml(
            key="good_key",
            name="Name",
            description="Desc",
            pass_threshold=3,
            scoring_guide={"0": "bad"},
        )


def test_benchmark_and_case_yaml_forbid_extra_fields_and_bad_versions() -> None:
    dim = RubricDimensionYaml(
        key="task_correctness",
        name="Task",
        description="Accuracy",
        pass_threshold=3,
        scoring_guide=_valid_guide(),
    )
    with pytest.raises(ValidationError, match="semver"):
        BenchmarkYaml(
            slug="demo",
            version="v1",
            name="Demo",
            description="Desc",
            license="MIT",
            inclusion_criteria="Criteria",
            rubric=(dim,),
        )

    with pytest.raises(ValidationError, match="kebab-case"):
        BenchmarkYaml(
            slug="Bad_Slug",
            version="0.1.0",
            name="Demo",
            description="Desc",
            license="MIT",
            inclusion_criteria="Criteria",
            rubric=(dim,),
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CaseYaml(
            case_key="c1",
            title="Title",
            category="bar_chart_qa",
            difficulty=CaseDifficulty.EASY,
            prompt_text="Prompt",
            expected_behavior="Expected",
            authored_by="author",
            unknown_field="nope",  # type: ignore[call-arg]  # testing extra="forbid"
        )
