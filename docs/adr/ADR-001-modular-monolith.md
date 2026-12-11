# ADR-001 — Modular Monolith Without Broker in v1

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Crossframe needs to execute async model evaluation runs, persist per-case results immediately, and support crash-safe resume without operational overhead in v1.

## Decision

Deploy a single FastAPI modular monolith (`api -> services -> repositories -> db` enforced by `import-linter`) with runs executed via bounded `asyncio` semaphore inside the API process, persisting each `run_results` row immediately.

## Consequences

- **Pros:** Zero broker/worker infrastructure for local dev and single-VPS demo; deterministic in-process testing; clean `resume` via `UNIQUE(run_id, test_case_id)`.
- **Cons:** Long-running large-scale sweeps share API process resources; deferred Arq/Celery extraction until v1 is evidenced (`ARCHITECTURE.md` §12).
