"""ORM models for reviewers, human reviews, error_tags, and review_error_tags."""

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evalbench.db.base import Base
from evalbench.schemas.review import ReviewerRole, ReviewSeverity


class Reviewer(Base):
    """Registered human reviewer."""

    __tablename__ = "reviewers"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    role: Mapped[ReviewerRole] = mapped_column(
        Enum(
            ReviewerRole,
            name="reviewer_role",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=ReviewerRole.REVIEWER,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ErrorTag(Base):
    """Versioned failure taxonomy tag."""

    __tablename__ = "error_tags"
    __table_args__ = (
        UniqueConstraint("taxonomy_version", "key", name="uq_error_tags_version_key"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    taxonomy_version: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)


class Review(Base):
    """Atomic human review header attached to a single run_result and reviewer."""

    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("run_result_id", "reviewer_id", name="uq_reviews_result_reviewer"),
        Index("ix_reviews_reviewer_id", "reviewer_id"),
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
    reviewer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("reviewers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    severity: Mapped[ReviewSeverity] = mapped_column(
        Enum(
            ReviewSeverity,
            name="review_severity",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    time_spent_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    blind: Mapped[bool] = mapped_column(Boolean, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    tag_links: Mapped[list["ReviewErrorTag"]] = relationship(back_populates="review")


class ReviewErrorTag(Base):
    """Association row linking a review to an error taxonomy tag."""

    __tablename__ = "review_error_tags"

    review_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("reviews.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    error_tag_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("error_tags.id", ondelete="RESTRICT"),
        primary_key=True,
    )

    review: Mapped["Review"] = relationship(back_populates="tag_links")
