"""Deterministic exact-match/regex and required-phrases evaluators."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from evalbench.evaluators.base import build_evaluation, failed_result_score
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluatorType

if TYPE_CHECKING:
    from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseDTO
    from evalbench.schemas.run import RunResultDTO


def _normalize(text: str) -> str:
    return " ".join(text.strip().lower().split())


class ExactMatchRegexEvaluator:
    """Rule evaluator checking normalized exact match or regex pattern against response_text."""

    key = "exact_match"
    evaluator_type: Literal["rule"] = "rule"
    dimensions = frozenset({"task_correctness"})

    async def evaluate(
        self,
        case: TestCaseDTO,
        result: RunResultDTO,
        rubric_by_key: dict[str, RubricDimensionDTO],
    ) -> list[EvaluationCreateDTO]:
        """Score task_correctness via pattern or normalized reference_answer match."""
        if "task_correctness" not in rubric_by_key:
            return []
        failed = failed_result_score(
            result=result,
            dimension_key="task_correctness",
            evaluator_type=EvaluatorType.RULE,
            evaluator_id=self.key,
            rubric_by_key=rubric_by_key,
        )
        if failed is not None:
            return [failed]

        response = (result.response_text or "").strip()
        pattern_raw = case.metadata.get("pattern")
        if isinstance(pattern_raw, str) and pattern_raw.strip():
            try:
                matched = bool(re.search(pattern_raw, response, flags=re.IGNORECASE))
                rationale = (
                    f"Matched regex {pattern_raw!r}."
                    if matched
                    else f"Did not match regex {pattern_raw!r}."
                )
            except re.error as exc:
                matched = False
                rationale = f"Invalid regex pattern in case metadata: {exc}"
            return [
                build_evaluation(
                    result=result,
                    dimension_key="task_correctness",
                    evaluator_type=EvaluatorType.RULE,
                    evaluator_id=self.key,
                    score=4 if matched else 0,
                    rationale=rationale,
                    rubric_by_key=rubric_by_key,
                )
            ]

        if case.reference_answer is None:
            return []
        norm_resp = _normalize(response)
        norm_ref = _normalize(case.reference_answer)
        if norm_resp == norm_ref:
            score, rationale = 4, "Exact normalized match to reference_answer."
        elif norm_ref and norm_ref in norm_resp:
            score, rationale = 3, "Response contains exact reference_answer."
        else:
            score, rationale = 0, "Response does not match reference_answer."
        return [
            build_evaluation(
                result=result,
                dimension_key="task_correctness",
                evaluator_type=EvaluatorType.RULE,
                evaluator_id=self.key,
                score=score,
                rationale=rationale,
                rubric_by_key=rubric_by_key,
            )
        ]


class RequiredPhrasesEvaluator:
    """Rule evaluator checking presence of required phrases for completeness."""

    key = "required_phrases"
    evaluator_type: Literal["rule"] = "rule"
    dimensions = frozenset({"completeness"})

    async def evaluate(
        self,
        case: TestCaseDTO,
        result: RunResultDTO,
        rubric_by_key: dict[str, RubricDimensionDTO],
    ) -> list[EvaluationCreateDTO]:
        """Score completeness based on fraction of required phrases found."""
        if "completeness" not in rubric_by_key:
            return []
        failed = failed_result_score(
            result=result,
            dimension_key="completeness",
            evaluator_type=EvaluatorType.RULE,
            evaluator_id=self.key,
            rubric_by_key=rubric_by_key,
        )
        if failed is not None:
            return [failed]

        phrases = self._extract_phrases(case)
        if not phrases:
            return []
        norm_resp = _normalize(result.response_text or "")
        hits = sum(1 for phrase in phrases if _normalize(phrase) in norm_resp)
        ratio = hits / len(phrases)
        if ratio == 1.0:
            score = 4
        elif ratio >= 0.5:  # noqa: PLR2004
            score = 2
        else:
            score = 0
        return [
            build_evaluation(
                result=result,
                dimension_key="completeness",
                evaluator_type=EvaluatorType.RULE,
                evaluator_id=self.key,
                score=score,
                rationale=f"Matched {hits}/{len(phrases)} required phrases.",
                rubric_by_key=rubric_by_key,
            )
        ]

    def _extract_phrases(self, case: TestCaseDTO) -> tuple[str, ...]:
        raw = case.metadata.get("required_phrases")
        if isinstance(raw, list):
            items = tuple(str(item) for item in raw if str(item).strip())
            if items:
                return items
        if case.metadata.get("evaluator_hint") == "required_phrases" and case.reference_answer:
            tokens = [
                tok.strip(".,;:()[]{}\"'")
                for tok in case.reference_answer.split()
                if len(tok.strip(".,;:()[]{}\"'")) >= 2  # noqa: PLR2004
            ]
            return tuple(tokens[:4])
        return ()
