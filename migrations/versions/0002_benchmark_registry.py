"""Benchmark registry tables and frozen-version immutability triggers.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 00:01:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create benchmark registry tables, indexes, and frozen immutability triggers."""
    status_enum = postgresql.ENUM("draft", "frozen", name="benchmark_version_status")
    difficulty_enum = postgresql.ENUM("easy", "medium", "hard", name="case_difficulty")
    modality_enum = postgresql.ENUM("image", "text", "audio", "video", name="asset_modality")
    applies_enum = postgresql.ENUM(
        "all", "safety_only", "multimodal_only", name="rubric_applies_to"
    )

    op.create_table(
        "benchmarks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_benchmarks"),
        sa.UniqueConstraint("slug", name="uq_benchmarks_slug"),
    )

    op.create_table(
        "benchmark_versions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("benchmark_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("status", status_enum, nullable=False, server_default="draft"),
        sa.Column("inclusion_criteria", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["benchmark_id"],
            ["benchmarks.id"],
            name="fk_benchmark_versions_benchmark_id_benchmarks",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_benchmark_versions"),
        sa.UniqueConstraint("benchmark_id", "version", name="uq_benchmark_versions_benchmark_version"),
    )

    op.create_table(
        "test_cases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("benchmark_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("difficulty", difficulty_enum, nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=False),
        sa.Column("expected_behavior", sa.Text(), nullable=False),
        sa.Column("reference_answer", sa.Text(), nullable=True),
        sa.Column("safety_relevant", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("authored_by", sa.Text(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["benchmark_version_id"],
            ["benchmark_versions.id"],
            name="fk_test_cases_benchmark_version_id_benchmark_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_test_cases"),
        sa.UniqueConstraint(
            "benchmark_version_id", "case_key", name="uq_test_cases_version_case_key"
        ),
    )
    op.create_index(
        "ix_test_cases_version_category",
        "test_cases",
        ["benchmark_version_id", "category"],
    )

    op.create_table(
        "test_case_assets",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("test_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("modality", modality_enum, nullable=False),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("alt_description", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["test_case_id"],
            ["test_cases.id"],
            name="fk_test_case_assets_test_case_id_test_cases",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_test_case_assets"),
        sa.UniqueConstraint("test_case_id", "ordinal", name="uq_test_case_assets_case_ordinal"),
    )

    op.create_table(
        "rubric_dimensions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("benchmark_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("scale_min", sa.Integer(), server_default="0", nullable=False),
        sa.Column("scale_max", sa.Integer(), server_default="4", nullable=False),
        sa.Column("pass_threshold", sa.Integer(), nullable=False),
        sa.Column("scoring_guide", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("applies_to", applies_enum, server_default="all", nullable=False),
        sa.ForeignKeyConstraint(
            ["benchmark_version_id"],
            ["benchmark_versions.id"],
            name="fk_rubric_dimensions_benchmark_version_id_benchmark_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rubric_dimensions"),
        sa.UniqueConstraint(
            "benchmark_version_id", "key", name="uq_rubric_dimensions_version_key"
        ),
    )

    for statement in (
        """
        CREATE OR REPLACE FUNCTION prevent_frozen_benchmark_version_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.status = 'frozen' THEN
                RAISE EXCEPTION 'Frozen benchmark_version % is immutable', OLD.id
                    USING ERRCODE = 'check_violation';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """,
        """
        CREATE TRIGGER trg_benchmark_versions_immutable
        BEFORE UPDATE OR DELETE ON benchmark_versions
        FOR EACH ROW
        EXECUTE FUNCTION prevent_frozen_benchmark_version_mutation()
        """,
        """
        CREATE OR REPLACE FUNCTION prevent_frozen_version_child_mutation()
        RETURNS TRIGGER AS $$
        DECLARE
            target_version_id UUID;
            version_status benchmark_version_status;
        BEGIN
            IF TG_OP = 'DELETE' THEN
                target_version_id := OLD.benchmark_version_id;
            ELSE
                target_version_id := NEW.benchmark_version_id;
            END IF;
            SELECT status INTO version_status FROM benchmark_versions WHERE id = target_version_id;
            IF version_status = 'frozen' THEN
                RAISE EXCEPTION 'Cannot mutate items of frozen benchmark_version %', target_version_id
                    USING ERRCODE = 'check_violation';
            END IF;
            IF TG_OP = 'UPDATE' AND OLD.benchmark_version_id IS DISTINCT FROM NEW.benchmark_version_id THEN
                SELECT status INTO version_status FROM benchmark_versions WHERE id = OLD.benchmark_version_id;
                IF version_status = 'frozen' THEN
                    RAISE EXCEPTION 'Cannot detach items from frozen benchmark_version %', OLD.benchmark_version_id
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """,
        """
        CREATE TRIGGER trg_test_cases_frozen_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON test_cases
        FOR EACH ROW
        EXECUTE FUNCTION prevent_frozen_version_child_mutation()
        """,
        """
        CREATE TRIGGER trg_rubric_dimensions_frozen_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON rubric_dimensions
        FOR EACH ROW
        EXECUTE FUNCTION prevent_frozen_version_child_mutation()
        """,
        """
        CREATE OR REPLACE FUNCTION prevent_frozen_asset_mutation()
        RETURNS TRIGGER AS $$
        DECLARE
            target_case_id UUID;
            version_status benchmark_version_status;
        BEGIN
            IF TG_OP = 'DELETE' THEN
                target_case_id := OLD.test_case_id;
            ELSE
                target_case_id := NEW.test_case_id;
            END IF;
            SELECT bv.status INTO version_status
            FROM test_cases tc
            JOIN benchmark_versions bv ON bv.id = tc.benchmark_version_id
            WHERE tc.id = target_case_id;
            IF version_status = 'frozen' THEN
                RAISE EXCEPTION 'Cannot mutate assets of frozen test_case %', target_case_id
                    USING ERRCODE = 'check_violation';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """,
        """
        CREATE TRIGGER trg_test_case_assets_frozen_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON test_case_assets
        FOR EACH ROW
        EXECUTE FUNCTION prevent_frozen_asset_mutation()
        """,
    ):
        op.execute(statement)


def downgrade() -> None:
    """Drop triggers, functions, benchmark registry tables, and enum types."""
    for statement in (
        "DROP TRIGGER IF EXISTS trg_test_case_assets_frozen_immutable ON test_case_assets",
        "DROP FUNCTION IF EXISTS prevent_frozen_asset_mutation()",
        "DROP TRIGGER IF EXISTS trg_rubric_dimensions_frozen_immutable ON rubric_dimensions",
        "DROP TRIGGER IF EXISTS trg_test_cases_frozen_immutable ON test_cases",
        "DROP FUNCTION IF EXISTS prevent_frozen_version_child_mutation()",
        "DROP TRIGGER IF EXISTS trg_benchmark_versions_immutable ON benchmark_versions",
        "DROP FUNCTION IF EXISTS prevent_frozen_benchmark_version_mutation()",
    ):
        op.execute(statement)
    op.drop_table("rubric_dimensions")
    op.drop_table("test_case_assets")
    op.drop_index("ix_test_cases_version_category", table_name="test_cases")
    op.drop_table("test_cases")
    op.drop_table("benchmark_versions")
    op.drop_table("benchmarks")

    for enum_name in (
        "rubric_applies_to",
        "asset_modality",
        "case_difficulty",
        "benchmark_version_status",
    ):
        postgresql.ENUM(name=enum_name).drop(op.get_bind(), checkfirst=True)
