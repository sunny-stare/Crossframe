"""Registry building active rule evaluators and optional LLM-judge evaluator."""

from __future__ import annotations

from typing import TYPE_CHECKING

from evalbench.evaluators.json_schema import JsonSchemaEvaluator
from evalbench.evaluators.llm_judge import LLMJudgeEvaluator
from evalbench.evaluators.refusal import RefusalCheckEvaluator
from evalbench.evaluators.rules import ExactMatchRegexEvaluator, RequiredPhrasesEvaluator

if TYPE_CHECKING:
    from evalbench.adapters.base import ModelAdapter
    from evalbench.evaluators.base import Evaluator


def build_evaluators(
    *,
    enable_llm_judge: bool = False,
    judge_adapter: ModelAdapter | None = None,
    judge_model_id: str | None = None,
) -> tuple[Evaluator, ...]:
    """Return active deterministic rule evaluators plus optional LLM judge."""
    evaluators: list[Evaluator] = [
        ExactMatchRegexEvaluator(),
        RequiredPhrasesEvaluator(),
        JsonSchemaEvaluator(),
        RefusalCheckEvaluator(),
    ]
    if enable_llm_judge and judge_adapter is not None:
        evaluators.append(
            LLMJudgeEvaluator(
                adapter=judge_adapter,
                judge_model_id=judge_model_id or judge_adapter.name,
            )
        )
    return tuple(evaluators)
