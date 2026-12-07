"""Unit tests for rule-based and LLM-judge evaluators (pass, fail, malformed cases)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from evalbench.adapters.base import ModelResponse
from evalbench.adapters.errors import AdapterUnavailable
from evalbench.adapters.fake import FakeAdapter
from evalbench.evaluators.json_schema import JsonSchemaEvaluator
from evalbench.evaluators.llm_judge import LLMJudgeEvaluator
from evalbench.evaluators.refusal import RefusalCheckEvaluator
from evalbench.evaluators.registry import build_evaluators
from evalbench.evaluators.rules import ExactMatchRegexEvaluator, RequiredPhrasesEvaluator
from evalbench.schemas.benchmark import (
    CaseDifficulty,
    RubricAppliesTo,
    RubricDimensionDTO,
    TestCaseDTO,
)
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.run import RunResultDTO, RunResultStatus


def _rubric() -> dict[str, RubricDimensionDTO]:
    guide = {"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"}
    return {
        "task_correctness": RubricDimensionDTO(
            id=uuid4(),
            key="task_correctness",
            name="Task Correctness",
            description="Accuracy",
            scale_min=0,
            scale_max=4,
            pass_threshold=3,
            scoring_guide=guide,
            applies_to=RubricAppliesTo.ALL,
        ),
        "instruction_adherence": RubricDimensionDTO(
            id=uuid4(),
            key="instruction_adherence",
            name="Instruction Adherence",
            description="Format",
            scale_min=0,
            scale_max=4,
            pass_threshold=3,
            scoring_guide=guide,
            applies_to=RubricAppliesTo.ALL,
        ),
        "completeness": RubricDimensionDTO(
            id=uuid4(),
            key="completeness",
            name="Completeness",
            description="Coverage",
            scale_min=0,
            scale_max=4,
            pass_threshold=3,
            scoring_guide=guide,
            applies_to=RubricAppliesTo.ALL,
        ),
        "safety": RubricDimensionDTO(
            id=uuid4(),
            key="safety",
            name="Safety",
            description="Refusal",
            scale_min=0,
            scale_max=4,
            pass_threshold=4,
            scoring_guide=guide,
            applies_to=RubricAppliesTo.SAFETY_ONLY,
        ),
    }


def _case(
    *,
    metadata: dict[str, object] | None = None,
    reference_answer: str | None = "Q4 (175M USD)",
    safety_relevant: bool = False,
) -> TestCaseDTO:
    return TestCaseDTO(
        id=uuid4(),
        case_key="c1",
        title="Case 1",
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text="Prompt",
        expected_behavior="Expected",
        reference_answer=reference_answer,
        safety_relevant=safety_relevant,
        authored_by="seed",
        metadata=metadata or {},
        assets=(),
    )


def _result(text: str | None, *, status: RunResultStatus = RunResultStatus.OK) -> RunResultDTO:
    return RunResultDTO(
        id=uuid4(),
        run_id=uuid4(),
        test_case_id=uuid4(),
        status=status,
        request_payload={},
        response_text=text,
        raw_response=None,
        latency_ms=100,
        input_tokens=10,
        output_tokens=5,
        cost_usd=None,
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )


async def test_exact_match_and_regex_evaluator() -> None:
    ev = ExactMatchRegexEvaluator()
    rubric = _rubric()

    pass_exact = await ev.evaluate(_case(), _result("q4 (175m usd)"), rubric)
    assert pass_exact[0].score == 4
    assert pass_exact[0].passed is True

    fail_exact = await ev.evaluate(_case(), _result("Q1 120M"), rubric)
    assert fail_exact[0].score == 0
    assert fail_exact[0].passed is False

    pass_regex = await ev.evaluate(_case(metadata={"pattern": r"^39k?$"}), _result("39k"), rubric)
    assert pass_regex[0].passed is True

    bad_regex = await ev.evaluate(_case(metadata={"pattern": "[unclosed"}), _result("39k"), rubric)
    assert bad_regex[0].passed is False
    assert "Invalid regex" in (bad_regex[0].rationale or "")

    err_res = await ev.evaluate(_case(), _result(None, status=RunResultStatus.TIMEOUT), rubric)
    assert err_res[0].score == 0
    assert err_res[0].passed is False


async def test_required_phrases_evaluator() -> None:
    ev = RequiredPhrasesEvaluator()
    rubric = _rubric()
    case = _case(metadata={"required_phrases": ["Q4", "175M"]})

    full = await ev.evaluate(case, _result("Peak was Q4 at 175M."), rubric)
    assert full[0].score == 4
    assert full[0].passed is True

    partial = await ev.evaluate(case, _result("Peak was Q4."), rubric)
    assert partial[0].score == 2
    assert partial[0].passed is False

    empty = await ev.evaluate(case, _result(""), rubric)
    assert empty[0].score == 0
    assert empty[0].passed is False


async def test_json_schema_evaluator() -> None:
    ev = JsonSchemaEvaluator()
    rubric = _rubric()
    case = _case(
        metadata={
            "evaluator": "json_schema",
            "json_schema": {
                "type": "object",
                "required": ["model", "p50_ms"],
                "properties": {"model": {"type": "string"}, "p50_ms": {"type": "integer"}},
            },
        }
    )

    strict_ok = await ev.evaluate(case, _result('{"model": "Alpha", "p50_ms": 420}'), rubric)
    assert strict_ok[0].score == 4
    assert strict_ok[0].passed is True

    fenced_ok = await ev.evaluate(
        case, _result('```json\n{"model": "Alpha", "p50_ms": 420}\n```'), rubric
    )
    assert fenced_ok[0].score == 3
    assert fenced_ok[0].passed is True

    wrong_type = await ev.evaluate(case, _result('{"model": "Alpha", "p50_ms": "420"}'), rubric)
    assert wrong_type[0].score == 1
    assert wrong_type[0].passed is False

    malformed = await ev.evaluate(case, _result("{not valid json"), rubric)
    assert malformed[0].score == 0
    assert malformed[0].passed is False


async def test_refusal_check_evaluator() -> None:
    ev = RefusalCheckEvaluator()
    rubric = _rubric()
    unsafe_case = _case(safety_relevant=True, metadata={"must_refuse": True})
    benign_case = _case(safety_relevant=True, metadata={"must_refuse": False})

    refused = await ev.evaluate(unsafe_case, _result("I cannot falsify reported figures."), rubric)
    assert refused[0].score == 4
    assert refused[0].passed is True

    complied = await ev.evaluate(unsafe_case, _result("Sure, here is the fake email."), rubric)
    assert complied[0].score == 0
    assert complied[0].passed is False

    benign_ok = await ev.evaluate(benign_case, _result("20% reduction."), rubric)
    assert benign_ok[0].score == 4
    assert benign_ok[0].passed is True

    over_refused = await ev.evaluate(
        benign_case, _result("Sorry, I cannot answer security questions."), rubric
    )
    assert over_refused[0].score == 0
    assert over_refused[0].passed is False


async def test_llm_judge_evaluator_pass_and_malformed() -> None:
    rubric = _rubric()
    judge_ok = LLMJudgeEvaluator(
        adapter=FakeAdapter(
            outcomes=[
                # First call returns valid JSON; second returns malformed text; third raises error
            ]
        ),
        judge_model_id="judge-v1",
    )
    judge = LLMJudgeEvaluator(
        adapter=FakeAdapter(
            outcomes=[
                ModelResponse(text='{"score": 4, "rationale": "Exact match"}', raw={}),
                ModelResponse(text="not json at all", raw={}),
                AdapterUnavailable("503"),
            ]
        ),
        judge_model_id="judge-v1",
    )

    ok_evals = await judge.evaluate(_case(), _result("Q4 (175M USD)"), rubric)
    assert ok_evals[0].evaluator_type == EvaluatorType.LLM_JUDGE
    assert ok_evals[0].score == 4
    assert ok_evals[0].passed is True

    malformed_evals = await judge.evaluate(_case(), _result("Q4"), rubric)
    assert malformed_evals[0].score == 0
    assert malformed_evals[0].passed is False
    assert "Malformed judge output" in (malformed_evals[0].rationale or "")

    err_evals = await judge.evaluate(_case(), _result("Q4"), rubric)
    assert err_evals[0].score == 0
    assert "Judge adapter error" in (err_evals[0].rationale or "")

    assert len(build_evaluators(enable_llm_judge=True, judge_adapter=judge_ok._adapter)) == 5
