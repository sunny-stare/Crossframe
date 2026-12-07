"""ORM models for model_configs, runs, and run_results."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evalbench.db.base import Base
from evalbench.schemas.run import RunResultStatus, RunStatus


class ModelConfig(Base):
    """Registered model endpoint + reproducible generation parameter set."""

    __tablename__ = "model_configs"
    __table_args__ = (
        UniqueConstraint(
            "provider", "model_id", "params_hash", name="uq_model_configs_provider_model_hash"
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, nullable=False)
    params_hash: Mapped[str] = mapped_column(Text, nullable=False)
    adapter_version: Mapped[str] = mapped_column(Text, nullable=False)
    price_input_per_mtok: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    price_output_per_mtok: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Run(Base):
    """Execution of a frozen benchmark version against a registered ModelConfig."""

    __tablename__ = "runs"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    benchmark_version_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("benchmark_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    model_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("model_configs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[RunStatus] = mapped_column(
        Enum(
            RunStatus,
            name="run_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=RunStatus.QUEUED,
    )
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True, nullable=True)
    config_snapshot: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, nullable=False)
    git_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    package_versions: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False, default=dict)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 8), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    results: Mapped[list["RunResult"]] = relationship(back_populates="run")


class RunResult(Base):
    """Persisted model output, latency, tokens, cost, and errors for one test case."""

    __tablename__ = "run_results"
    __table_args__ = (
        UniqueConstraint("run_id", "test_case_id", name="uq_run_results_run_case"),
        Index("ix_run_results_run_id", "run_id"),
        Index("ix_run_results_test_case_id", "test_case_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    test_case_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[RunResultStatus] = mapped_column(
        Enum(
            RunResultStatus,
            name="run_result_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    request_payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, nullable=False)
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_response: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 8), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    run: Mapped["Run"] = relationship(back_populates="results")
