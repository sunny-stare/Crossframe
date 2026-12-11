# ADR-003 — Frozen Benchmark Versions Are Immutable

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Silent edits to prompts, image assets, or rubrics invalidate historical run comparisons and regression gates.

## Decision

Benchmark versions start as `draft` and transition once to `frozen` (`POST /api/v1/benchmark-versions/{id}/freeze`), computing a deterministic `content_hash` over all cases and SHA-256 asset digests. Frozen versions are immutable (enforced in both `BenchmarkService` and PostgreSQL triggers); any modification requires a new SemVer version.

## Consequences

- **Pros:** Reproducible comparisons and trustworthy regression gates across time.
- **Cons:** Fixing a typo in a frozen benchmark requires bumping the version (e.g., `1.0.0 -> 1.0.1`).
