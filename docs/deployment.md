# Demo Deployment Guide (Single VPS + Docker Compose + Caddy)

Crossframe's public demo runs in read-only mode (`DEMO_READ_ONLY=true`, ADR-007) on a single VPS using [docker-compose.prod.yml](../docker-compose.prod.yml), [Caddyfile](../Caddyfile), and [.github/workflows/deploy.yml](../.github/workflows/deploy.yml).

## 1. VPS Prerequisites

1. Ubuntu/Debian VPS with Docker Engine + Docker Compose plugin installed and ports `80`/`443` open.
2. DNS `A` record pointing `DOMAIN` to the VPS public IP.
3. Create `/opt/app` and copy `docker-compose.prod.yml`, `Caddyfile`, and `.env.prod` (from `.env.prod.example`):
   ```bash
   sudo mkdir -p /opt/app && cd /opt/app
   cp .env.prod.example .env.prod   # set DOMAIN, POSTGRES_PASSWORD, DATABASE_URL, EVALBENCH_API_KEY
   ```

## 2. GitHub Environment & Secrets

In GitHub **Settings -> Environments**, create environment `demo` (with required reviewers) and set secrets:
- `DEPLOY_HOST`: VPS IP or hostname
- `DEPLOY_USER`: SSH user with Docker permissions
- `DEPLOY_SSH_KEY`: Private SSH key for `DEPLOY_USER`

## 3. Trigger Deploy

1. Tag a release (`v*.*.*`) so `.github/workflows/release.yml` publishes `ghcr.io/<owner>/<repo>:<version>`.
2. Run **Actions -> Deploy demo -> Run workflow** with `version` (e.g. `1.0.0`).
3. The workflow pulls the image, starts `db`, `api`, `ui`, and `caddy`, runs `alembic upgrade head`, seeds `chart-table-qa/1.0.0` idempotently via `scripts/seed_demo.py`, and verifies `/api/v1/health/ready`.
