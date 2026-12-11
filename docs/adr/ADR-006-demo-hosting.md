# ADR-006 — Demo Hosting on Single VPS With Docker Compose & Caddy

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Public portfolio/demo deployment needs automatic HTTPS, low monthly cost, and reproducible deployment from GitHub Actions.

## Decision

Package the API and UI into a multi-stage `Dockerfile` published to GHCR on `v*.*.*` tags (`release.yml`), and deploy via `docker-compose.prod.yml` + `Caddyfile` (auto-HTTPS) on a single VPS using manual `workflow_dispatch` (`deploy.yml`).

## Consequences

- **Pros:** Simple, auditable, low-cost deployment; identical container image tested in CI (`docker` job).
- **Cons:** Single-node deployment without horizontal autoscaling in v1.
