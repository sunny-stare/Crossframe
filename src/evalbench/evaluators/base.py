"""Evaluator protocol and shared scoring helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluatorType
from evalbench.schemas.run import RunResultStatus

if TYPE_CHECKING:
    from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseDTO
    from evalbench.schemas.run import RunResultDTO


class Evaluator(Protocol):
    """Port implemented by every rule-based or LLM-judge scoring strategy."""

    @property
    def key(self) -> str:
        """Unique evaluator identifier."""

    @property
    def evaluator_type(self) -> Literal["rule", "llm_judge"]:
        """Evaluator category ('rule' or 'llm_judge')."""

    @property
    def dimensions(self) -> frozenset[str]:
        """Rubric dimension keys scored by this evaluator."""

    async def evaluate(
        self,
        case: TestCaseDTO,
        result: RunResultDTO,
        rubric_by_key: dict[str, RubricDimensionDTO],
    ) -> list[EvaluationCreateDTO]:
        """Compute per-dimension evaluation rows for one run result."""


def build_evaluation(
    *,
    result: RunResultDTO,
    dimension_key: str,
    evaluator_type: EvaluatorType,
    evaluator_id: str,
    score: int,
    rationale: str,
    rubric_by_key: dict[str, RubricDimensionDTO],
) -> EvaluationCreateDTO:
    """Build an EvaluationCreateDTO clamped to rubric bounds and pass threshold."""
    dim = rubric_by_key.get(dimension_key)
    scale_min = dim.scale_min if dim is not None else 0
    scale_max = dim.scale_max if dim is not None else 4
    threshold = dim.pass_threshold if dim is not None else 3
    clamped = max(scale_min, min(scale_max, score))
    return EvaluationCreateDTO(
        run_result_id=result.id,
        dimension_key=dimension_key,
        evaluator_type=evaluator_type,
        evaluator_id=evaluator_id,
        score=clamped,
        passed=clamped >= threshold,
        rationale=rationale,
    )


def failed_result_score(
    *,
    result: RunResultDTO,
    dimension_key: str,
    evaluator_type: EvaluatorType,
    evaluator_id: str,
    rubric_by_key: dict[str, RubricDimensionDTO],
) -> EvaluationCreateDTO | None:
    """Return a zero score when the model execution itself errored or timed out."""
    if result.status in {RunResultStatus.ERROR, RunResultStatus.TIMEOUT}:
        return build_evaluation(
            result=result,
            dimension_key=dimension_key,
            evaluator_type=evaluator_type,
            evaluator_id=evaluator_id,
            score=0,
            rationale=f"Execution status was {result.status.value}.",
            rubric_by_key=rubric_by_key,
        )
    return None
