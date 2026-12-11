"""Verify ADR-001..007, failure-cases.md, and README links exist."""

from __future__ import annotations

from pathlib import Path


def test_adrs_and_failure_cases_exist_and_linked() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")
    expected_docs = [
        "docs/adr/ADR-001-modular-monolith.md",
        "docs/adr/ADR-002-human-ground-truth.md",
        "docs/adr/ADR-003-immutable-benchmarks.md",
        "docs/adr/ADR-004-streamlit-ui.md",
        "docs/adr/ADR-005-model-configs.md",
        "docs/adr/ADR-006-demo-hosting.md",
        "docs/adr/ADR-007-read-only-demo.md",
        "docs/failure-cases.md",
        "docs/diagrams/architecture.png",
        "docs/images/dashboard_overview.png",
    ]
    for rel in expected_docs:
        assert Path(rel).is_file(), f"Missing doc: {rel}"
        assert rel in readme, f"README.md missing link to {rel}"
