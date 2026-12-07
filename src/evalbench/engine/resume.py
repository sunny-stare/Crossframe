"""Resume selection logic for interrupted or partially failed evaluation runs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from evalbench.schemas.run import RunResultStatus

if TYPE_CHECKING:
    from uuid import UUID

    from evalbench.schemas.benchmark import TestCaseDTO

_RETRYABLE_RESULT_STATUSES: frozenset[RunResultStatus] = frozenset(
    {RunResultStatus.ERROR, RunResultStatus.TIMEOUT}
)


def select_resumable_cases(
    all_cases: tuple[TestCaseDTO, ...],
    existing_statuses: dict[UUID, RunResultStatus],
) -> tuple[TestCaseDTO, ...]:
    """Return cases with no persisted result or with error/timeout status."""
    return tuple(
        case
        for case in all_cases
        if case.id not in existing_statuses
        or existing_statuses[case.id] in _RETRYABLE_RESULT_STATUSES
    )
