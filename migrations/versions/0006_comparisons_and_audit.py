"""Comparisons, comparison_findings, and audit_log tables.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07 00:05:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create comparisons, comparison_findings, and audit_log tables."""
    kind_enum = postgresql.ENUM("regressed", "improved", "unchanged", name="finding_kind")
    basis_enum = postgresql.ENUM("rule", "human", "combined", name="evaluator_basis")

    op.create_table(
        "comparisons",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("baseline_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"],
            ["runs.id"],
            name="fk_comparisons_baseline_run_id_runs",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_run_id"],
            ["runs.id"],
            name="fk_comparisons_candidate_run_id_runs",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_comparisons"),
        sa.UniqueConstraint(
            "baseline_run_id", "candidate_run_id", name="uq_comparisons_baseline_candidate"
        ),
    )

    op.create_table(
        "comparison_findings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("comparison_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("test_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dimension_key", sa.Text(), nullable=False),
        sa.Column("baseline_score", sa.Integer(), nullable=False),
        sa.Column("candidate_score", sa.Integer(), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("kind", kind_enum, nullable=False),
        sa.Column("evaluator_basis", basis_enum, nullable=False),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["comparisons.id"],
            name="fk_comparison_findings_comparison_id_comparisons",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["test_case_id"],
            ["test_cases.id"],
            name="fk_comparison_findings_test_case_id_test_cases",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_comparison_findings"),
    )
    op.create_index(
        "ix_comparison_findings_comparison_id", "comparison_findings", ["comparison_id"]
    )
    op.create_index(
        "ix_comparison_findings_comparison_kind",
        "comparison_findings",
        ["comparison_id", "kind"],
    )

    op.create_table(
        "audit_log",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_audit_log"),
    )
    op.create_index("ix_audit_log_entity", "audit_log", ["entity", "entity_id"])


def downgrade() -> None:
    """Drop audit_log, comparison_findings, comparisons, and enum types."""
    op.drop_index("ix_audit_log_entity", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("ix_comparison_findings_comparison_kind", table_name="comparison_findings")
    op.drop_index("ix_comparison_findings_comparison_id", table_name="comparison_findings")
    op.drop_table("comparison_findings")
    op.drop_table("comparisons")

    for enum_name in ("evaluator_basis", "finding_kind"):
        postgresql.ENUM(name=enum_name).drop(op.get_bind(), checkfirst=True)
