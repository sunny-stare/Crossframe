"""RFC 9457 application/problem+json exception handlers for FastAPI."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from evalbench.errors import EvalBenchError
from evalbench.logging import get_logger
from evalbench.schemas.common import ProblemDetail, ProblemFieldError

if TYPE_CHECKING:
    from fastapi import FastAPI, Request

PROBLEM_MEDIA_TYPE: Final[str] = "application/problem+json"
_PROBLEM_BASE_URI: Final[str] = "https://evalbench.local/errors"
_logger = get_logger(__name__)


def _problem_response(problem: ProblemDetail) -> JSONResponse:
    return JSONResponse(
        status_code=problem.status,
        content=problem.model_dump(exclude_none=True),
        media_type=PROBLEM_MEDIA_TYPE,
    )


async def _handle_domain_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, EvalBenchError):
        return await _handle_unexpected_error(request, exc)
    _logger.warning(
        "domain_error",
        code=exc.code,
        status_code=exc.status_code,
        path=request.url.path,
    )
    problem = ProblemDetail(
        type=f"{_PROBLEM_BASE_URI}/{exc.code}",
        title=exc.title,
        status=exc.status_code,
        detail=exc.message,
        instance=request.url.path,
    )
    return _problem_response(problem)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return await _handle_unexpected_error(request, exc)
    field_errors = tuple(
        ProblemFieldError(
            field=".".join(str(part) for part in err.get("loc", ())),
            message=str(err.get("msg", "Invalid value")),
            type=str(err.get("type", "value_error")),
        )
        for err in exc.errors()
    )
    problem = ProblemDetail(
        type=f"{_PROBLEM_BASE_URI}/request_validation_error",
        title="Request validation failed",
        status=422,
        detail="One or more request parameters failed validation.",
        instance=request.url.path,
        errors=field_errors,
    )
    return _problem_response(problem)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return await _handle_unexpected_error(request, exc)
    detail = exc.detail if isinstance(exc.detail, str) else "HTTP error"
    problem = ProblemDetail(
        type=f"{_PROBLEM_BASE_URI}/http_{exc.status_code}",
        title="HTTP error",
        status=exc.status_code,
        detail=detail,
        instance=request.url.path,
    )
    return _problem_response(problem)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    _logger.exception("unhandled_exception", path=request.url.path, exc_info=exc)
    problem = ProblemDetail(
        type=f"{_PROBLEM_BASE_URI}/internal_error",
        title="Internal server error",
        status=500,
        detail="An unexpected internal error occurred.",
        instance=request.url.path,
    )
    return _problem_response(problem)


def register_exception_handlers(app: FastAPI) -> None:
    """Register RFC 9457 problem+json handlers on the FastAPI application."""
    app.add_exception_handler(EvalBenchError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected_error)
