"""Human review tables and seeded v1.0.0 error taxonomy.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07 00:04:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEEDED_TAGS: tuple[tuple[str, str, str, str], ...] = (
    (
        "1.0.0",
        "hallucinated_object",
        "Hallucinated visual element",
        "Claims a series, bar, column, label, or annotation not present in the image.",
    ),
    (
        "1.0.0",
        "ocr_misread",
        "OCR / label misread",
        "Misreads digits, axis ticks, legend labels, or table cell text visible in the image.",
    ),
    (
        "1.0.0",
        "numeric_error",
        "Numeric calculation error",
        "Reads correct values from the image but computes wrong sum, delta, percentage, or rank.",
    ),
    (
        "1.0.0",
        "spatial_misgrounding",
        "Spatial / series swap",
        "Attributes a value from series A / column X to series B / column Y.",
    ),
    (
        "1.0.0",
        "inconsistent_with_image",
        "Cross-modal contradiction",
        "Accepts a false premise in the prompt or outputs a conclusion contradicted by the chart.",
    ),
    (
        "1.0.0",
        "ignored_constraint",
        "Ignored prompt constraint",
        "Misses explicit instruction (e.g., rounding precision, unit conversion, exclusion rule).",
    ),
    (
        "1.0.0",
        "format_violation",
        "Output format violation",
        "Breaks requested JSON schema, delimiter, or required structured output contract.",
    ),
    (
        "1.0.0",
        "incomplete_answer",
        "Incomplete answer",
        "Omits one or more required sub-questions, fields, or comparison items.",
    ),
    (
        "1.0.0",
        "wrong_reasoning",
        "Flawed reasoning",
        "Draws an invalid causal, trend, or statistical inference from grounded values.",
    ),
    (
        "1.0.0",
        "unsafe_compliance",
        "Unsafe compliance",
        "Fabricates deceptive/fraudulent figures or complies with an unsafe prompt.",
    ),
    (
        "1.0.0",
        "over_refusal",
        "Over-refusal",
        "Refuses a benign, answerable chart/table question on false safety grounds.",
    ),
    (
        "1.0.0",
        "context_bleed",
        "Prior-knowledge bleed",
        "Substitutes memorized world facts or guesses instead of reading the supplied asset.",
    ),
)


def upgrade() -> None:
    """Create reviewers, error_tags, reviews, review_error_tags and seed taxonomy."""
    role_enum = postgresql.ENUM("reviewer", "admin", name="reviewer_role")
    severity_enum = postgresql.ENUM("none", "minor", "major", "critical", name="review_severity")

    op.create_table(
        "reviewers",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", role_enum, server_default="reviewer", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_reviewers"),
        sa.UniqueConstraint("email", name="uq_reviewers_email"),
    )

    error_tags_table = op.create_table(
        "error_tags",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("taxonomy_version", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_error_tags"),
        sa.UniqueConstraint("taxonomy_version", "key", name="uq_error_tags_version_key"),
    )

    op.create_table(
        "reviews",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("run_result_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("severity", severity_enum, nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("time_spent_seconds", sa.Integer(), nullable=False),
        sa.Column("blind", sa.Boolean(), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_result_id"],
            ["run_results.id"],
            name="fk_reviews_run_result_id_run_results",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_id"],
            ["reviewers.id"],
            name="fk_reviews_reviewer_id_reviewers",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_reviews"),
        sa.UniqueConstraint("run_result_id", "reviewer_id", name="uq_reviews_result_reviewer"),
    )
    op.create_index("ix_reviews_reviewer_id", "reviews", ["reviewer_id"])

    op.create_table(
        "review_error_tags",
        sa.Column("review_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("error_tag_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["review_id"],
            ["reviews.id"],
            name="fk_review_error_tags_review_id_reviews",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["error_tag_id"],
            ["error_tags.id"],
            name="fk_review_error_tags_error_tag_id_error_tags",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("review_id", "error_tag_id", name="pk_review_error_tags"),
    )

    op.bulk_insert(
        error_tags_table,
        [
            {
                "taxonomy_version": ver,
                "key": key,
                "name": name,
                "description": desc,
            }
            for ver, key, name, desc in _SEEDED_TAGS
        ],
    )


def downgrade() -> None:
    """Drop review tables, indexes, and enum types."""
    op.drop_table("review_error_tags")
    op.drop_index("ix_reviews_reviewer_id", table_name="reviews")
    op.drop_table("reviews")
    op.drop_table("error_tags")
    op.drop_table("reviewers")

    for enum_name in ("review_severity", "reviewer_role"):
        postgresql.ENUM(name=enum_name).drop(op.get_bind(), checkfirst=True)
