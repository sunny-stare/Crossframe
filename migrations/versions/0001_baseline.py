"""Empty baseline migration for M1 foundation.

Revision ID: 0001
Revises:
Create Date: 2026-12-07 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply baseline migration (no domain tables in M1)."""


def downgrade() -> None:
    """Revert baseline migration."""
