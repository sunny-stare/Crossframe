"""Unit tests for ReviewService queue prioritization, blind mode, atomic submit, and APIs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.api.deps import get_asset_store, get_review_service
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.errors import ConflictError, NotFoundError, ValidationDomainError
from evalbench.repositories.review_repo import HumanScoreRecord, QueueCandidateRecord
from evalbench.schemas.benchmark import RubricAppliesTo, RubricDimensionDTO
from evalbench.schemas.review import (
    ErrorTagDTO,
    ReviewDTO,
    ReviewerCreate,
    ReviewerDTO,
    ReviewerRole,
    ReviewSubmitRequest,
)
from evalbench.services.review_service import ReviewService
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from pathlib import Path


class _Clock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _MemReviewRepo:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
        self.bv_id = uuid4()
        self.run_id = uuid4()
        self.r1_id = uuid4()
        self.r2_id = uuid4()
        self.r3_id = uuid4()
        self.reviewers: dict[UUID, ReviewerDTO] = {}
        self.tags: dict[str, ErrorTagDTO] = {
            "ocr_misread": ErrorTagDTO(
                id=uuid4(),
                taxonomy_version="1.0.0",
                key="ocr_misread",
                name="OCR Misread",
                description="Bad digits",
            ),
            "numeric_error": ErrorTagDTO(
                id=uuid4(),
                taxonomy_version="1.0.0",
                key="numeric_error",
                name="Numeric Error",
                description="Bad math",
            ),
        }
        guide = {"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"}
        self.rubric = (
            RubricDimensionDTO(
                id=uuid4(),
                key="task_correctness",
                name="Task Correctness",
                description="Accuracy",
                scale_min=0,
                scale_max=4,
                pass_threshold=3,
                scoring_guide=guide,
                applies_to=RubricAppliesTo.ALL,
            ),
        )
        self.other_reviewer = uuid4()
        self.candidates: list[QueueCandidateRecord] = [
            QueueCandidateRecord(
                run_result_id=self.r1_id,
                run_id=self.run_id,
                benchmark_version_id=self.bv_id,
                test_case_id=uuid4(),
                case_key="demo-001",
                title="Unreviewed",
                category="bar_chart_qa",
                prompt_text="Q1",
                expected_behavior="A1",
                response_text="A1",
                assets=(),
                rubric=self.rubric,
                reviewer_ids=frozenset(),
                has_rule_human_disagreement=False,
                model_name="secret-frontier-model",
                provider="secret-provider",
            ),
            QueueCandidateRecord(
                run_result_id=self.r2_id,
                run_id=self.run_id,
                benchmark_version_id=self.bv_id,
                test_case_id=uuid4(),
                case_key="demo-002",
                title="Needs 2nd Rater",
                category="bar_chart_qa",
                prompt_text="Q2",
                expected_behavior="A2",
                response_text="A2",
                assets=(),
                rubric=self.rubric,
                reviewer_ids=frozenset({self.other_reviewer}),
                has_rule_human_disagreement=False,
                model_name="secret-frontier-model",
                provider="secret-provider",
            ),
            QueueCandidateRecord(
                run_result_id=self.r3_id,
                run_id=self.run_id,
                benchmark_version_id=self.bv_id,
                test_case_id=uuid4(),
                case_key="demo-003",
                title="Rule Human Disagreement",
                category="line_trend_qa",
                prompt_text="Q3",
                expected_behavior="A3",
                response_text="A3",
                assets=(),
                rubric=self.rubric,
                reviewer_ids=frozenset(),
                has_rule_human_disagreement=True,
                model_name="secret-frontier-model",
                provider="secret-provider",
            ),
        ]
        self.reviews: dict[tuple[UUID, UUID], ReviewDTO] = {}
        self.human_scores: list[HumanScoreRecord] = []

    async def create_reviewer(self, payload: ReviewerCreate) -> ReviewerDTO:
        dto = ReviewerDTO(
            id=uuid4(),
            display_name=payload.display_name,
            email=payload.email,
            role=ReviewerRole.REVIEWER,
            created_at=self.now,
        )
        self.reviewers[dto.id] = dto
        return dto

    async def list_reviewers(self) -> tuple[ReviewerDTO, ...]:
        return tuple(self.reviewers.values())

    async def ensure_reviewer_exists(self, reviewer_id: UUID) -> ReviewerDTO:
        if reviewer_id not in self.reviewers:
            raise NotFoundError("Missing reviewer")
        return self.reviewers[reviewer_id]

    async def list_error_tags(self) -> tuple[ErrorTagDTO, ...]:
        return tuple(self.tags.values())

    async def get_rubric_for_result(self, _run_result_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        return self.rubric

    async def load_queue_candidates(
        self,
        *,
        benchmark_version_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[QueueCandidateRecord, ...]:
        _ = (benchmark_version_id, run_id)
        return tuple(self.candidates)

    async def submit_review_atomic(
        self,
        req: ReviewSubmitRequest,
        *,
        dimension_passed: dict[str, bool],
        submitted_at: datetime,
    ) -> ReviewDTO:
        if (req.run_result_id, req.reviewer_id) in self.reviews:
            raise ConflictError("Duplicate review")
        unknown = set(req.error_tags) - set(self.tags.keys())
        if unknown:
            raise ValidationDomainError(f"Unknown error tag: {sorted(unknown)}")
        dto = ReviewDTO(
            id=uuid4(),
            run_result_id=req.run_result_id,
            reviewer_id=req.reviewer_id,
            severity=req.severity,
            rationale=req.rationale,
            time_spent_seconds=req.time_spent_seconds,
            blind=req.blind,
            submitted_at=submitted_at,
            error_tags=req.error_tags,
            scores=req.scores,
        )
        self.reviews[(req.run_result_id, req.reviewer_id)] = dto
        for s in req.scores:
            self.human_scores.append(
                HumanScoreRecord(
                    dimension_key=s.dimension_key,
                    run_result_id=req.run_result_id,
                    reviewer_id=str(req.reviewer_id),
                    score=s.score,
                    passed=dimension_passed[s.dimension_key],
                )
            )
        return dto

    async def load_human_scores_for_version(
        self, _benchmark_version_id: UUID, *, dimension: str | None = None
    ) -> tuple[HumanScoreRecord, ...]:
        return tuple(
            s for s in self.human_scores if dimension is None or s.dimension_key == dimension
        )


async def test_review_queue_priority_blind_mode_atomic_submit_and_agreement(tmp_path: Path) -> None:
    repo = _MemReviewRepo()
    svc = ReviewService(repo=repo, clock=_Clock(repo.now))
    store = LocalAssetStore(tmp_path / "assets")
    stored = store.put_bytes(b"\x89PNG\r\n\x1a\nimg", extension=".png", mime_type="image/png")

    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_review_service] = lambda: svc
    app.dependency_overrides[get_asset_store] = lambda: store

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        rev1 = (
            await c.post(
                "/api/v1/reviewers", json={"display_name": "Alice", "email": "alice@example.com"}
            )
        ).json()
        rev2 = (
            await c.post(
                "/api/v1/reviewers", json={"display_name": "Bob", "email": "bob@example.com"}
            )
        ).json()
        assert len((await c.get("/api/v1/reviewers")).json()) == 2
        assert len((await c.get("/api/v1/error-tags")).json()) == 2

        # Blind mode strips model/provider identifiers completely
        q_blind = await c.get(f"/api/v1/review-queue?reviewer_id={rev1['id']}&blind=true")
        assert q_blind.status_code == 200
        q_items = q_blind.json()
        assert [item["priority_reason"] for item in q_items] == [
            "needs_second_rater",
            "rule_human_disagreement",
            "unreviewed",
        ]
        serialized = json.dumps(q_items)
        assert "secret-frontier-model" not in serialized
        assert "secret-provider" not in serialized
        assert q_items[0]["model_name"] is None
        assert q_items[0]["provider"] is None

        # Non-blind mode exposes model_name + provider
        q_open = (await c.get(f"/api/v1/review-queue?reviewer_id={rev1['id']}&blind=false")).json()
        assert q_open[0]["model_name"] == "secret-frontier-model"

        # Invalid dimension / score -> 422
        bad_dim = await c.post(
            "/api/v1/reviews",
            json={
                "run_result_id": str(repo.r1_id),
                "reviewer_id": rev1["id"],
                "blind": True,
                "scores": [{"dimension_key": "unknown_dim", "score": 3}],
                "severity": "minor",
                "error_tags": ["ocr_misread"],
                "rationale": "Wrong dim",
                "time_spent_seconds": 15,
            },
        )
        assert bad_dim.status_code == 422

        # Seed 2 doubly-reviewed results for agreement calculation
        for rr_id, s1, s2 in [(repo.r1_id, 4, 4), (repo.r2_id, 1, 2)]:
            for rid, score_val in [(rev1["id"], s1), (rev2["id"], s2)]:
                ok = await c.post(
                    "/api/v1/reviews",
                    json={
                        "run_result_id": str(rr_id),
                        "reviewer_id": rid,
                        "blind": True,
                        "scores": [{"dimension_key": "task_correctness", "score": score_val}],
                        "severity": "none" if score_val >= 3 else "major",
                        "error_tags": [] if score_val >= 3 else ["ocr_misread"],
                        "rationale": "Checked image",
                        "time_spent_seconds": 40,
                    },
                )
                assert ok.status_code == 201

        # Duplicate review -> 409 problem+json
        dup = await c.post(
            "/api/v1/reviews",
            json={
                "run_result_id": str(repo.r1_id),
                "reviewer_id": rev1["id"],
                "blind": True,
                "scores": [{"dimension_key": "task_correctness", "score": 4}],
                "severity": "none",
                "error_tags": [],
                "rationale": "Duplicate",
                "time_spent_seconds": 10,
            },
        )
        assert dup.status_code == 409
        assert dup.headers["content-type"] == PROBLEM_MEDIA_TYPE

        agree = (await c.get(f"/api/v1/agreement?benchmark_version_id={repo.bv_id}")).json()
        assert agree["dimensions"][0]["doubly_reviewed_n"] == 2
        assert agree["dimensions"][0]["cohens_kappa"] == 1.0

        # Asset serving endpoint
        asset_resp = await c.get(f"/api/v1/assets/{stored.uri}")
        assert asset_resp.status_code == 200
        assert asset_resp.content == b"\x89PNG\r\n\x1a\nimg"
