"""Evaluations table and indexes for automated and human scoring.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07 00:03:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create evaluations table and required indexes."""
    evaluator_type_enum = postgresql.ENUM(
        "rule", "llm_judge", "human", name="evaluator_type"
    )

    op.create_table(
        "evaluations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("run_result_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dimension_key", sa.Text(), nullable=False),
        sa.Column("evaluator_type", evaluator_type_enum, nullable=False),
        sa.Column("evaluator_id", sa.Text(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_result_id"],
            ["run_results.id"],
            name="fk_evaluations_run_result_id_run_results",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_evaluations"),
        sa.UniqueConstraint(
            "run_result_id",
            "dimension_key",
            "evaluator_type",
            "evaluator_id",
            name="uq_evaluations_result_dim_eval",
        ),
    )
    op.create_index("ix_evaluations_run_result_id", "evaluations", ["run_result_id"])
    op.create_index(
        "ix_evaluations_dimension_type",
        "evaluations",
        ["dimension_key", "evaluator_type"],
    )


def downgrade() -> None:
    """Drop evaluations table, indexes, and enum type."""
    op.drop_index("ix_evaluations_dimension_type", table_name="evaluations")
    op.drop_index("ix_evaluations_run_result_id", table_name="evaluations")
    op.drop_table("evaluations")
    postgresql.ENUM(name="evaluator_type").drop(op.get_bind(), checkfirst=True)
