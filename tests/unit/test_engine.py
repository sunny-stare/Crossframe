"""Unit tests for cost calculation, redaction, rate limiting, retries, and resume."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from evalbench.adapters.base import GenerationParams, ModelResponse
from evalbench.adapters.errors import (
    AdapterBadRequest,
    AdapterRateLimited,
    AdapterTimeout,
    AdapterUnavailable,
)
from evalbench.adapters.fake import FakeAdapter
from evalbench.engine.cost import compute_cost_usd
from evalbench.engine.executor import CaseExecutionResult, RunExecutor
from evalbench.engine.rate_limit import AsyncRateLimiter
from evalbench.engine.redact import redact_json_dict
from evalbench.engine.resume import select_resumable_cases
from evalbench.schemas.benchmark import CaseDifficulty, TestCaseDTO
from evalbench.schemas.run import RunResultStatus


def _case(key: str) -> TestCaseDTO:
    return TestCaseDTO(
        id=uuid4(),
        case_key=key,
        title=key,
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text=f"Prompt {key}",
        expected_behavior="Expected",
        reference_answer="Ref",
        safety_relevant=False,
        authored_by="seed",
        metadata={},
        assets=(),
    )


async def _noop_sleep(_seconds: float) -> None:
    return None


def test_compute_cost_usd() -> None:
    cost = compute_cost_usd(
        input_tokens=1_500,
        output_tokens=500,
        price_input_per_mtok=Decimal("0.15"),
        price_output_per_mtok=Decimal("0.60"),
    )
    assert cost == Decimal("0.00052500")
    assert (
        compute_cost_usd(
            input_tokens=None,
            output_tokens=None,
            price_input_per_mtok=Decimal("1"),
            price_output_per_mtok=Decimal("2"),
        )
        is None
    )


def test_redact_json_dict_scrubs_secrets() -> None:
    cleaned = redact_json_dict(
        {
            "headers": {"Authorization": "Bearer sk-secret-abc", "x-api-key": "topsecret"},
            "nested": [{"token": "xyz"}, "prefix sk-abc123456 suffix", "hf_abcdef123"],
            "safe": 42,
        }
    )
    assert cleaned is not None
    serialized = str(cleaned)
    assert "sk-secret-abc" not in serialized
    assert "topsecret" not in serialized
    assert "sk-abc123456" not in serialized
    assert "hf_abcdef123" not in serialized
    assert cleaned["safe"] == 42
    assert redact_json_dict(None) is None


async def test_rate_limiter_enforces_min_interval() -> None:
    now = 10.0
    slept: list[float] = []

    def _monotonic() -> float:
        return now

    async def _sleep(dt: float) -> None:
        nonlocal now
        slept.append(dt)
        now += dt

    limiter = AsyncRateLimiter(2.0, monotonic_fn=_monotonic, sleep_fn=_sleep)
    await limiter.acquire()
    await limiter.acquire()
    assert slept == [0.5]


async def test_executor_retries_429_and_5xx_up_to_3_times_and_recovers() -> None:
    adapter = FakeAdapter(
        outcomes=[
            AdapterRateLimited("429"),
            AdapterUnavailable("503"),
            ModelResponse(text="Recovered", raw={"ok": True}, input_tokens=10, output_tokens=2),
        ]
    )
    persisted: list[CaseExecutionResult] = []

    async def _on_result(res: CaseExecutionResult) -> None:
        persisted.append(res)

    executor = RunExecutor(
        adapter=adapter,
        params=GenerationParams(),
        concurrency=2,
        timeout_s=5.0,
        price_input_per_mtok=Decimal("1.0"),
        price_output_per_mtok=Decimal("2.0"),
        sleep_fn=_noop_sleep,
    )
    results = await executor.execute_cases((_case("c1"),), on_result=_on_result)

    assert len(results) == 1
    assert results[0].status == RunResultStatus.OK
    assert results[0].attempts == 3
    assert results[0].response_text == "Recovered"
    assert results[0].cost_usd == Decimal("0.00001400")
    assert len(persisted) == 1


async def test_executor_stops_after_3_retries_and_never_retries_bad_request() -> None:
    bad_adapter = FakeAdapter(outcomes=[AdapterBadRequest("bad"), AdapterBadRequest("unused")])
    persisted: list[CaseExecutionResult] = []
    executor_bad = RunExecutor(
        adapter=bad_adapter,
        params=GenerationParams(),
        concurrency=1,
        timeout_s=5.0,
        price_input_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0"),
        sleep_fn=_noop_sleep,
    )
    bad_res = await executor_bad.execute_cases(
        (_case("c_bad"),), on_result=lambda r: _append(persisted, r)
    )
    assert bad_res[0].status == RunResultStatus.ERROR
    assert bad_res[0].attempts == 1
    assert bad_res[0].error_type == "AdapterBadRequest"

    timeout_adapter = FakeAdapter(outcomes=[AdapterTimeout("t")] * 5)
    executor_to = RunExecutor(
        adapter=timeout_adapter,
        params=GenerationParams(),
        concurrency=1,
        timeout_s=1.0,
        price_input_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0"),
        sleep_fn=_noop_sleep,
    )
    to_res = await executor_to.execute_cases(
        (_case("c_to"),), on_result=lambda r: _append(persisted, r)
    )
    assert to_res[0].status == RunResultStatus.TIMEOUT
    assert to_res[0].attempts == 4
    assert len(timeout_adapter.calls) == 4


async def _append(target: list[CaseExecutionResult], item: CaseExecutionResult) -> None:
    target.append(item)


def test_select_resumable_cases_filters_completed() -> None:
    c1, c2, c3, c4 = _case("c1"), _case("c2"), _case("c3"), _case("c4")
    pending = select_resumable_cases(
        (c1, c2, c3, c4),
        {
            c1.id: RunResultStatus.OK,
            c2.id: RunResultStatus.ERROR,
            c3.id: RunResultStatus.TIMEOUT,
        },
    )
    assert [c.case_key for c in pending] == ["c2", "c3", "c4"]
