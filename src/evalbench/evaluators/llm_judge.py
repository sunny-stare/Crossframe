"""Optional LLM-as-judge evaluator (stored separately as evaluator_type='llm_judge')."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from evalbench.adapters.base import GenerationParams, Message, ModelRequest, TextPart
from evalbench.adapters.errors import AdapterError
from evalbench.evaluators.base import build_evaluation, failed_result_score
from evalbench.evaluators.json_schema import _strip_json_fences
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluatorType

if TYPE_CHECKING:
    from evalbench.adapters.base import ModelAdapter
    from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseDTO
    from evalbench.schemas.run import RunResultDTO

_DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "judge_v1.txt"


class _JudgeOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    score: int
    rationale: str


class LLMJudgeEvaluator:
    """Auxiliary LLM judge storing scores with evaluator_type='llm_judge'."""

    key = "llm_judge"
    evaluator_type: Literal["llm_judge"] = "llm_judge"

    def __init__(
        self,
        *,
        adapter: ModelAdapter,
        judge_model_id: str,
        dimensions: frozenset[str] = frozenset({"task_correctness"}),
        prompt_path: Path = _DEFAULT_PROMPT_PATH,
        timeout_s: float = 20.0,
    ) -> None:
        self._adapter = adapter
        self._judge_model_id = judge_model_id
        self.dimensions = dimensions
        self._template = prompt_path.read_text(encoding="utf-8")
        self._timeout_s = timeout_s

    async def evaluate(
        self,
        case: TestCaseDTO,
        result: RunResultDTO,
        rubric_by_key: dict[str, RubricDimensionDTO],
    ) -> list[EvaluationCreateDTO]:
        """Score configured dimensions using a versioned prompt template."""
        outputs: list[EvaluationCreateDTO] = []
        for dim_key in sorted(self.dimensions):
            dim = rubric_by_key.get(dim_key)
            if dim is None:
                continue
            failed = failed_result_score(
                result=result,
                dimension_key=dim_key,
                evaluator_type=EvaluatorType.LLM_JUDGE,
                evaluator_id=self._judge_model_id,
                rubric_by_key=rubric_by_key,
            )
            if failed is not None:
                outputs.append(failed)
                continue

            prompt = self._render_prompt(case, result, dim)
            req = ModelRequest(
                messages=(Message(role="user", parts=(TextPart(text=prompt),)),),
                params=GenerationParams(temperature=0.0, max_tokens=256, seed=1234),
            )
            score, rationale = await self._call_and_parse(req)
            outputs.append(
                build_evaluation(
                    result=result,
                    dimension_key=dim_key,
                    evaluator_type=EvaluatorType.LLM_JUDGE,
                    evaluator_id=self._judge_model_id,
                    score=score,
                    rationale=rationale,
                    rubric_by_key=rubric_by_key,
                )
            )
        return outputs

    def _render_prompt(
        self, case: TestCaseDTO, result: RunResultDTO, dim: RubricDimensionDTO
    ) -> str:
        guide_lines = "\n".join(
            f"  {k}: {v}" for k, v in sorted(dim.scoring_guide.items(), key=lambda kv: kv[0])
        )
        return self._template.format(
            dimension_key=dim.key,
            dimension_name=dim.name,
            dimension_description=dim.description,
            scale_min=dim.scale_min,
            scale_max=dim.scale_max,
            pass_threshold=dim.pass_threshold,
            scoring_guide=guide_lines,
            category=case.category,
            prompt_text=case.prompt_text,
            expected_behavior=case.expected_behavior,
            reference_answer=case.reference_answer or "N/A",
            response_text=result.response_text or "",
        )

    async def _call_and_parse(self, request: ModelRequest) -> tuple[int, str]:
        try:
            response = await self._adapter.generate(request, timeout_s=self._timeout_s)
        except AdapterError as exc:
            return 0, f"Judge adapter error: {exc.message}"
        cleaned = _strip_json_fences(response.text)
        try:
            parsed = _JudgeOutput.model_validate(json.loads(cleaned))
        except (ValueError, ValidationError) as exc:
            return 0, f"Malformed judge output: {exc}"
        return parsed.score, parsed.rationale
