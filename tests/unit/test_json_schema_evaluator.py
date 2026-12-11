"""Targeted unit tests for JsonSchemaEvaluator edge cases and schema validation."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from evalbench.evaluators.json_schema import JsonSchemaEvaluator
from evalbench.schemas.benchmark import (
    CaseDifficulty,
    RubricAppliesTo,
    RubricDimensionDTO,
    TestCaseDTO,
)
from evalbench.schemas.run import RunResultDTO, RunResultStatus


def _rubric() -> dict[str, RubricDimensionDTO]:
    guide = {"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"}
    return {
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
        )
    }


def _case(metadata: dict[str, object]) -> TestCaseDTO:
    return TestCaseDTO(
        id=uuid4(),
        case_key="json-1",
        title="JSON Case",
        category="table_extraction",
        difficulty=CaseDifficulty.MEDIUM,
        prompt_text="Return JSON",
        expected_behavior="JSON",
        reference_answer=None,
        safety_relevant=False,
        authored_by="seed",
        metadata=metadata,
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
        latency_ms=50,
        input_tokens=10,
        output_tokens=10,
        cost_usd=None,
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )


async def test_json_schema_empty_and_failed_result() -> None:
    ev = JsonSchemaEvaluator()
    rubric = _rubric()
    case = _case({"evaluator": "json_schema"})

    failed = await ev.evaluate(case, _result(None, status=RunResultStatus.TIMEOUT), rubric)
    assert failed[0].score == 0

    empty = await ev.evaluate(case, _result("   "), rubric)
    assert empty[0].score == 0
    assert "Empty" in (empty[0].rationale or "")


async def test_json_schema_required_fields_paths() -> None:
    ev = JsonSchemaEvaluator()
    rubric = _rubric()
    case = _case({"schema_fields": ["model", "p50_ms"]})

    not_obj = await ev.evaluate(case, _result("[1, 2, 3]"), rubric)
    assert not_obj[0].score == 1
    assert "Expected JSON object" in (not_obj[0].rationale or "")

    missing = await ev.evaluate(case, _result('{"model": "A"}'), rubric)
    assert missing[0].score == 1
    assert "p50_ms" in (missing[0].rationale or "")

    ok = await ev.evaluate(case, _result('{"model": "A", "p50_ms": 100}'), rubric)
    assert ok[0].score == 4


async def test_json_schema_dict_type_and_property_validation() -> None:
    ev = JsonSchemaEvaluator()
    rubric = _rubric()
    schema: dict[str, object] = {
        "type": "object",
        "required": ["name", "count", "ratio"],
        "properties": {
            "name": {"type": "string"},
            "count": {"type": "integer"},
            "ratio": {"type": "number"},
        },
    }
    case = _case({"json_schema": schema})

    bad_root = await ev.evaluate(case, _result("[1]"), rubric)
    assert bad_root[0].score == 1
    assert "JSON object" in (bad_root[0].rationale or "")

    missing_req = await ev.evaluate(case, _result('{"name": "x"}'), rubric)
    assert missing_req[0].score == 1
    assert "missing required" in (missing_req[0].rationale or "").lower()

    bad_int = await ev.evaluate(case, _result('{"name": "x", "count": true, "ratio": 1.5}'), rubric)
    assert bad_int[0].score == 1
    assert "integer" in (bad_int[0].rationale or "")

    bad_num = await ev.evaluate(case, _result('{"name": "x", "count": 2, "ratio": "bad"}'), rubric)
    assert bad_num[0].score == 1
    assert "number" in (bad_num[0].rationale or "")

    bad_str = await ev.evaluate(case, _result('{"name": 123, "count": 2, "ratio": 1.5}'), rubric)
    assert bad_str[0].score == 1
    assert "string" in (bad_str[0].rationale or "")

    fenced_ok = await ev.evaluate(
        case,
        _result('```json\n{"name": "x", "count": 2, "ratio": 1.5}\n```'),
        rubric,
    )
    assert fenced_ok[0].score == 3

    arr_case = _case({"json_schema": {"type": "array"}})
    bad_arr = await ev.evaluate(arr_case, _result('{"a": 1}'), rubric)
    assert bad_arr[0].score == 1
    assert "JSON array" in (bad_arr[0].rationale or "")
