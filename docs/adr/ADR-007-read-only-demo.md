# ADR-007 — Public Demo Is Read-Only (`DEMO_READ_ONLY`)

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Exposing a public evaluation workbench without multi-tenant auth risks unauthorized paid model calls and database mutation.

## Decision

Support `DEMO_READ_ONLY=true` in `Settings` so all mutating API endpoints (`POST`/`PUT`/`PATCH`/`DELETE`) return HTTP `403`, serving pre-computed runs seeded deterministically via `scripts/seed_demo.py`.

## Consequences

- **Pros:** Safe public demo with zero live model spend and zero risk of unauthenticated data tampering.
- **Cons:** Interactive review submission and new run execution are disabled in public demo mode.
