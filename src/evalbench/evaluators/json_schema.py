"""Rule-based JSON output and schema compliance evaluator."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Literal

from evalbench.evaluators.base import build_evaluation, failed_result_score
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluatorType

if TYPE_CHECKING:
    from pydantic import JsonValue

    from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseDTO
    from evalbench.schemas.run import RunResultDTO

_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _validate_required_fields(parsed: object, required_fields: tuple[str, ...]) -> tuple[bool, str]:
    if not isinstance(parsed, dict):
        return False, "Expected JSON object."
    missing = [field for field in required_fields if field not in parsed]
    if missing:
        return False, f"Missing required JSON field(s): {', '.join(missing)}."
    return True, "Valid JSON matching required schema fields."


def _check_property_type(prop_name: str, prop_type: object, val: object) -> str | None:
    if prop_type == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
        return f"Field {prop_name!r} must be integer."
    if prop_type == "number" and (isinstance(val, bool) or not isinstance(val, int | float)):
        return f"Field {prop_name!r} must be number."
    if prop_type == "string" and not isinstance(val, str):
        return f"Field {prop_name!r} must be string."
    return None


def _validate_json_schema_dict(parsed: object, schema: dict[str, JsonValue]) -> tuple[bool, str]:
    expected_type = schema.get("type")
    error: str | None = None
    if expected_type == "object" and not isinstance(parsed, dict):
        error = "Schema requires JSON object."
    elif expected_type == "array" and not isinstance(parsed, list):
        error = "Schema requires JSON array."

    required_raw = schema.get("required")
    if error is None and isinstance(required_raw, list) and isinstance(parsed, dict):
        missing = [str(k) for k in required_raw if str(k) not in parsed]
        if missing:
            error = f"Schema missing required key(s): {', '.join(missing)}."

    props_raw = schema.get("properties")
    if error is None and isinstance(props_raw, dict) and isinstance(parsed, dict):
        for prop_name, prop_spec in props_raw.items():
            if prop_name in parsed and isinstance(prop_spec, dict):
                error = _check_property_type(prop_name, prop_spec.get("type"), parsed[prop_name])
                if error is not None:
                    break

    if error is not None:
        return False, error
    return True, "Valid JSON matching schema."


class JsonSchemaEvaluator:
    """Rule evaluator checking JSON syntax and schema compliance on instruction_adherence."""

    key = "json_schema"
    evaluator_type: Literal["rule"] = "rule"
    dimensions = frozenset({"instruction_adherence"})

    async def evaluate(
        self,
        case: TestCaseDTO,
        result: RunResultDTO,
        rubric_by_key: dict[str, RubricDimensionDTO],
    ) -> list[EvaluationCreateDTO]:
        """Score instruction_adherence for cases requesting structured JSON output."""
        if "instruction_adherence" not in rubric_by_key or not self._applies(case):
            return []
        failed = failed_result_score(
            result=result,
            dimension_key="instruction_adherence",
            evaluator_type=EvaluatorType.RULE,
            evaluator_id=self.key,
            rubric_by_key=rubric_by_key,
        )
        if failed is not None:
            return [failed]

        raw_text = (result.response_text or "").strip()
        if not raw_text:
            return [
                build_evaluation(
                    result=result,
                    dimension_key="instruction_adherence",
                    evaluator_type=EvaluatorType.RULE,
                    evaluator_id=self.key,
                    score=0,
                    rationale="Empty response where JSON was required.",
                    rubric_by_key=rubric_by_key,
                )
            ]
        candidate = _strip_json_fences(raw_text)
        try:
            parsed: object = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return [
                build_evaluation(
                    result=result,
                    dimension_key="instruction_adherence",
                    evaluator_type=EvaluatorType.RULE,
                    evaluator_id=self.key,
                    score=0,
                    rationale=f"Invalid JSON output: {exc.msg}.",
                    rubric_by_key=rubric_by_key,
                )
            ]

        ok, rationale = self._check_structure(case, parsed)
        score = 4 if (ok and candidate == raw_text) else (3 if ok else 1)
        return [
            build_evaluation(
                result=result,
                dimension_key="instruction_adherence",
                evaluator_type=EvaluatorType.RULE,
                evaluator_id=self.key,
                score=score,
                rationale=rationale,
                rubric_by_key=rubric_by_key,
            )
        ]

    def _applies(self, case: TestCaseDTO) -> bool:
        return (
            case.metadata.get("evaluator") == "json_schema"
            or case.metadata.get("evaluator_hint") == "json_schema"
            or "json_schema" in case.metadata
            or "schema_fields" in case.metadata
        )

    def _check_structure(self, case: TestCaseDTO, parsed: object) -> tuple[bool, str]:
        schema_raw = case.metadata.get("json_schema")
        if isinstance(schema_raw, dict):
            return _validate_json_schema_dict(parsed, schema_raw)
        fields_raw = case.metadata.get("schema_fields")
        if isinstance(fields_raw, list):
            fields = tuple(str(item) for item in fields_raw if str(item).strip())
            if fields:
                return _validate_required_fields(parsed, fields)
        return (isinstance(parsed, dict | list), "Valid JSON payload.")
