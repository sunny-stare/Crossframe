"""Bounded-concurrency async run executor with retries, timeouts, and cost tracking."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from evalbench.adapters.base import (
    GenerationParams,
    ImagePart,
    Message,
    MessagePart,
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
)
from evalbench.adapters.errors import AdapterError, AdapterTimeout
from evalbench.engine.cost import compute_cost_usd
from evalbench.engine.redact import redact_json_dict
from evalbench.schemas.run import CaseExecutionResult, RunResultStatus

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from decimal import Decimal
    from uuid import UUID

    from pydantic import JsonValue

    from evalbench.engine.rate_limit import AsyncRateLimiter
    from evalbench.schemas.benchmark import TestCaseDTO

__all__ = ["CaseExecutionResult", "RunExecutor", "build_model_request"]


def build_model_request(case: TestCaseDTO, params: GenerationParams) -> ModelRequest:
    """Build a model-agnostic ModelRequest keeping images as asset references."""
    parts: list[MessagePart] = [TextPart(text=case.prompt_text)]
    for asset in case.assets:
        parts.append(ImagePart(asset_ref=asset.uri, mime_type=asset.mime_type))
    return ModelRequest(messages=(Message(role="user", parts=tuple(parts)),), params=params)


def _is_retryable_error(exc: BaseException) -> bool:
    return isinstance(exc, AdapterError) and exc.retryable


class _RetryOutcomeError(Exception):
    def __init__(self, cause: AdapterError, attempts: int) -> None:
        super().__init__(cause.message)
        self.cause = cause
        self.attempts = attempts


class RunExecutor:
    """Executes benchmark cases with bounded concurrency, retry policy, and immediate callbacks."""

    def __init__(
        self,
        *,
        adapter: ModelAdapter,
        params: GenerationParams,
        concurrency: int,
        timeout_s: float,
        price_input_per_mtok: Decimal,
        price_output_per_mtok: Decimal,
        max_retries: int = 3,
        rate_limiter: AsyncRateLimiter | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._adapter = adapter
        self._params = params
        self._concurrency = max(1, concurrency)
        self._timeout_s = timeout_s
        self._price_in = price_input_per_mtok
        self._price_out = price_output_per_mtok
        self._max_retries = max_retries
        self._rate_limiter = rate_limiter
        self._monotonic = monotonic_fn
        self._sleep = sleep_fn

    async def execute_cases(
        self,
        cases: tuple[TestCaseDTO, ...],
        *,
        on_result: Callable[[CaseExecutionResult], Awaitable[None]],
        cancel_event: asyncio.Event | None = None,
    ) -> list[CaseExecutionResult]:
        """Run all provided cases concurrently and persist each result as soon as it completes."""
        semaphore = asyncio.Semaphore(self._concurrency)
        results: list[CaseExecutionResult] = []
        results_lock = asyncio.Lock()

        async def _worker(case: TestCaseDTO) -> None:
            if cancel_event is not None and cancel_event.is_set():
                return
            async with semaphore:
                if cancel_event is not None and cancel_event.is_set():
                    return
                result = await self._execute_single(case)
                await on_result(result)
                async with results_lock:
                    results.append(result)

        async with asyncio.TaskGroup() as tg:
            for case in cases:
                tg.create_task(_worker(case))
        return results

    async def _execute_single(self, case: TestCaseDTO) -> CaseExecutionResult:
        request = build_model_request(case, self._params)
        req_payload = redact_json_dict(request.model_dump(mode="json")) or {}
        started = self._monotonic()
        try:
            response, attempts = await self._call_with_retry(request)
            elapsed_ms = max(0, round((self._monotonic() - started) * 1000))
            return self._success_result(case.id, req_payload, response, elapsed_ms, attempts)
        except _RetryOutcomeError as wrapped:
            elapsed_ms = max(0, round((self._monotonic() - started) * 1000))
            status = (
                RunResultStatus.TIMEOUT
                if isinstance(wrapped.cause, AdapterTimeout)
                else RunResultStatus.ERROR
            )
            return self._failure_result(
                case.id,
                req_payload,
                status=status,
                latency_ms=elapsed_ms,
                attempts=wrapped.attempts,
                exc=wrapped.cause,
            )

    async def _call_with_retry(self, request: ModelRequest) -> tuple[ModelResponse, int]:
        attempts = 0
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(1 + self._max_retries),
                wait=wait_exponential_jitter(multiplier=0.5, max=8.0),
                retry=retry_if_exception(_is_retryable_error),
                reraise=True,
                sleep=self._sleep,
            ):
                with attempt:
                    attempts = attempt.retry_state.attempt_number
                    if self._rate_limiter is not None:
                        await self._rate_limiter.acquire()
                    try:
                        response = await asyncio.wait_for(
                            self._adapter.generate(request, timeout_s=self._timeout_s),
                            timeout=self._timeout_s + 0.5,
                        )
                    except TimeoutError as exc:
                        raise AdapterTimeout(
                            f"Adapter exceeded timeout ({self._timeout_s}s)."
                        ) from exc
                    return response, attempts
        except AdapterError as exc:
            raise _RetryOutcomeError(exc, attempts) from exc
        raise AdapterError("Unreachable retry termination")  # pragma: no cover

    def _success_result(
        self,
        test_case_id: UUID,
        request_payload: dict[str, JsonValue],
        response: ModelResponse,
        latency_ms: int,
        attempts: int,
    ) -> CaseExecutionResult:
        status = (
            RunResultStatus.REFUSED_BY_PROVIDER
            if response.finish_reason == "content_filter"
            else RunResultStatus.OK
        )
        cost = compute_cost_usd(
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            price_input_per_mtok=self._price_in,
            price_output_per_mtok=self._price_out,
        )
        return CaseExecutionResult(
            test_case_id=test_case_id,
            status=status,
            request_payload=request_payload,
            response_text=response.text,
            raw_response=redact_json_dict(response.raw),
            latency_ms=latency_ms,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            cost_usd=cost,
            attempts=attempts,
            error_type=None,
            error_message=None,
        )

    def _failure_result(
        self,
        test_case_id: UUID,
        request_payload: dict[str, JsonValue],
        *,
        status: RunResultStatus,
        latency_ms: int,
        attempts: int,
        exc: AdapterError,
    ) -> CaseExecutionResult:
        return CaseExecutionResult(
            test_case_id=test_case_id,
            status=status,
            request_payload=request_payload,
            response_text=None,
            raw_response=None,
            latency_ms=latency_ms,
            input_tokens=None,
            output_tokens=None,
            cost_usd=None,
            attempts=attempts,
            error_type=type(exc).__name__,
            error_message=exc.message,
        )
