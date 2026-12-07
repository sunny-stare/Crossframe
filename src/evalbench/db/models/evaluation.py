"""ORM model for per-dimension evaluation scores."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from evalbench.db.base import Base
from evalbench.schemas.evaluation import EvaluatorType


class Evaluation(Base):
    """Score for a single (run_result, dimension, evaluator_type, evaluator_id)."""

    __tablename__ = "evaluations"
    __table_args__ = (
        UniqueConstraint(
            "run_result_id",
            "dimension_key",
            "evaluator_type",
            "evaluator_id",
            name="uq_evaluations_result_dim_eval",
        ),
        Index("ix_evaluations_run_result_id", "run_result_id"),
        Index("ix_evaluations_dimension_type", "dimension_key", "evaluator_type"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    run_result_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("run_results.id", ondelete="RESTRICT"),
        nullable=False,
    )
    dimension_key: Mapped[str] = mapped_column(Text, nullable=False)
    evaluator_type: Mapped[EvaluatorType] = mapped_column(
        Enum(
            EvaluatorType,
            name="evaluator_type",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    evaluator_id: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
