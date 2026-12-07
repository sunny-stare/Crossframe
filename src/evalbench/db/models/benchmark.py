"""ORM models for benchmarks, versions, test cases, assets, and rubric dimensions."""

from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evalbench.db.base import Base
from evalbench.schemas.benchmark import (
    AssetModality,
    BenchmarkVersionStatus,
    CaseDifficulty,
    RubricAppliesTo,
)


class Benchmark(Base):
    """Top-level benchmark family identified by unique slug."""

    __tablename__ = "benchmarks"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    slug: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    versions: Mapped[list["BenchmarkVersion"]] = relationship(
        back_populates="benchmark",
        order_by="BenchmarkVersion.created_at",
    )


class BenchmarkVersion(Base):
    """Immutable-when-frozen semantic version of a benchmark."""

    __tablename__ = "benchmark_versions"
    __table_args__ = (
        UniqueConstraint("benchmark_id", "version", name="uq_benchmark_versions_benchmark_version"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    benchmark_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("benchmarks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[BenchmarkVersionStatus] = mapped_column(
        Enum(
            BenchmarkVersionStatus,
            name="benchmark_version_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=BenchmarkVersionStatus.DRAFT,
    )
    inclusion_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    benchmark: Mapped[Benchmark] = relationship(back_populates="versions")
    test_cases: Mapped[list["TestCase"]] = relationship(
        back_populates="benchmark_version",
        order_by="TestCase.case_key",
    )
    rubric_dimensions: Mapped[list["RubricDimension"]] = relationship(
        back_populates="benchmark_version",
        order_by="RubricDimension.key",
    )


class TestCase(Base):
    """Single evaluation prompt and ground-truth specification inside a benchmark version."""

    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint(
            "benchmark_version_id",
            "case_key",
            name="uq_test_cases_version_case_key",
        ),
        Index("ix_test_cases_version_category", "benchmark_version_id", "category"),
    )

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
    case_key: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty: Mapped[CaseDifficulty] = mapped_column(
        Enum(
            CaseDifficulty,
            name="case_difficulty",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    expected_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    reference_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    safety_relevant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    authored_by: Mapped[str] = mapped_column(Text, nullable=False)
    case_metadata: Mapped[dict[str, JsonValue]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
    )

    benchmark_version: Mapped[BenchmarkVersion] = relationship(back_populates="test_cases")
    assets: Mapped[list["TestCaseAsset"]] = relationship(
        back_populates="test_case",
        order_by="TestCaseAsset.ordinal",
    )


class TestCaseAsset(Base):
    """Media attachment referenced by a test case with required alt_description."""

    __tablename__ = "test_case_assets"
    __table_args__ = (
        UniqueConstraint("test_case_id", "ordinal", name="uq_test_case_assets_case_ordinal"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    test_case_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    modality: Mapped[AssetModality] = mapped_column(
        Enum(
            AssetModality,
            name="asset_modality",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    uri: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    alt_description: Mapped[str] = mapped_column(Text, nullable=False)

    test_case: Mapped[TestCase] = relationship(back_populates="assets")


class RubricDimension(Base):
    """Scoring rubric dimension defined for a benchmark version."""

    __tablename__ = "rubric_dimensions"
    __table_args__ = (
        UniqueConstraint("benchmark_version_id", "key", name="uq_rubric_dimensions_version_key"),
    )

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
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    scale_min: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scale_max: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    pass_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    scoring_guide: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    applies_to: Mapped[RubricAppliesTo] = mapped_column(
        Enum(
            RubricAppliesTo,
            name="rubric_applies_to",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=RubricAppliesTo.ALL,
    )

    benchmark_version: Mapped[BenchmarkVersion] = relationship(back_populates="rubric_dimensions")
