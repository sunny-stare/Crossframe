"""ORM models for comparisons, comparison_findings, and audit_log."""

from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evalbench.db.base import Base
from evalbench.schemas.comparison import EvaluatorBasis, FindingKind


class Comparison(Base):
    """Baseline vs candidate run comparison header and summary JSONB."""

    __tablename__ = "comparisons"
    __table_args__ = (
        UniqueConstraint(
            "baseline_run_id",
            "candidate_run_id",
            name="uq_comparisons_baseline_candidate",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    baseline_run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    candidate_run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    summary: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, nullable=False)

    findings: Mapped[list["ComparisonFinding"]] = relationship(
        back_populates="comparison",
        order_by="ComparisonFinding.dimension_key",
    )


class ComparisonFinding(Base):
    """Per-(test_case, dimension) paired comparison delta row."""

    __tablename__ = "comparison_findings"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    comparison_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("comparisons.id", ondelete="RESTRICT"),
        nullable=False,
    )
    test_case_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    dimension_key: Mapped[str] = mapped_column(Text, nullable=False)
    baseline_score: Mapped[int] = mapped_column(Integer, nullable=False)
    candidate_score: Mapped[int] = mapped_column(Integer, nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[FindingKind] = mapped_column(
        Enum(
            FindingKind,
            name="finding_kind",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    evaluator_basis: Mapped[EvaluatorBasis] = mapped_column(
        Enum(
            EvaluatorBasis,
            name="evaluator_basis",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )

    comparison: Mapped["Comparison"] = relationship(back_populates="findings")


class AuditLog(Base):
    """Append-only audit trail for mutating domain actions."""

    __tablename__ = "audit_log"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    entity: Mapped[str] = mapped_column(Text, nullable=False)
    entity_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
