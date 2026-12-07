"""Shared API and domain DTO schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Liveness and readiness status payload."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"]
    service: str = "evalbench"
    version: str
    database: Literal["ok", "not_checked"]


class ProblemFieldError(BaseModel):
    """Single validation issue entry inside an RFC 9457 problem payload."""

    model_config = ConfigDict(frozen=True)

    field: str
    message: str
    type: str


class ProblemDetail(BaseModel):
    """RFC 9457 problem+json response contract."""

    model_config = ConfigDict(frozen=True)

    type: str
    title: str
    status: int
    detail: str
    instance: str
    errors: tuple[ProblemFieldError, ...] | None = None
