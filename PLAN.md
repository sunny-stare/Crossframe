# PLAN.md — Multimodal Evaluation Workbench

Seven small, sequential milestones. Each is sized to fit in one focused agent session (**≤ ~15 files,
≤ ~400 changed lines per PR**) and ends in something runnable and tested. Do them **in order**; do not
read ahead or build ahead.

**How to use with an agent (auto-verified workflow):** start with
> "Read AGENTS.md, ARCHITECTURE.md and PLAN.md. Implement milestone **M<n>**. Restate acceptance
> criteria first, list files you'll touch, then implement. Run all local checks automatically (`make check`,
> `make test-int` when Docker is available, `make audit`), auto-tick `PLAN.md` (no manual tick gate),
> display the sign-off notice, and continue straight to the next milestone."

Status legend: ⬜ not started · 🟨 in progress · ✅ done

| # | Milestone / Phase | Status | Depends on |
|---|---|---|---|
| M1 | Foundation: scaffold, DB, CI, health | ✅ | — |
| M2 | Benchmark registry: schema, import, freeze | ✅ | M1 |
| M3 | Model adapters & run engine | ✅ | M2 |
| M4 | Automated scoring & aggregate metrics | ✅ | M3 |
| M5 | Human review workflow & agreement | ✅ | M4 |
| Phase A | Crossframe branding, GitHub remote & CI baseline | ✅ | M5 |
| Phase B | Comparison, regression, dashboard, export | ✅ | Phase A |
| Phase C | Evidence release & 12/12 production checklist | ⬜ | Phase B (case authoring runs in parallel) |

---

## Before M1 — decisions to make (≈1 hour, no code)

- [x] Pick the **narrow domain** for the benchmark (e.g., *chart & table reading*, *UI-screenshot QA*,
      *document-image grounding*). Write 1 page in `docs/test-set-design.md`: scope, inclusion/exclusion
      criteria, difficulty levels, categories, authoring protocol, license of assets.
- [x] Define success metrics you will report (see §Evidence in M7) and the 6 rubric dimensions with 0–4 scoring guides.
- [x] Draft the error taxonomy (`docs/error-taxonomy.md`, ~10–15 tags, e.g. `hallucinated_object`,
      `ocr_misread`, `ignored_constraint`, `unsafe_compliance`, `over_refusal`, `inconsistent_with_image`).
- [x] **Repo & GitHub setup** — follow `DEVELOPMENT.md` §2–§3 (`sunny-stare/Crossframe`, CI green across `quality`, `integration`, `security`, `docker`).
- [ ] Choose the exact two models for ADR-005 (decided: hosted frontier VLM + open-weight VLM, one OpenAI-compatible adapter). Verify current model IDs/prices that day; record estimated total API cost.

---

## M1 — Foundation

**Goal:** a running, tested, containerized skeleton. Nothing domain-specific yet.

**Scope**
- `pyproject.toml` (uv), `Makefile`, `ruff` + `mypy --strict` + `pytest` config, pre-commit, `.env.example`
- `src/evalbench/{config,logging,errors}.py`, `db/{base,session}.py`, async engine/session factory
- Alembic initialised with an empty baseline migration
- FastAPI app factory, `GET /api/v1/health/live` and `/ready` (DB ping), problem+json error handler
- `Dockerfile` (multi-stage), `docker-compose.yml` (db + api), GitHub Actions workflow (lint → types → unit → integration)
- `import-linter` contract for the layering in ARCHITECTURE §4

**Pre-generated scaffold:** tooling/CI/Docker/IDE files already exist (see ARCHITECTURE §15). M1 = **verify, wire and implement the app skeleton**: run `make check` on a fresh clone, create `src/<pkg>/api/app.py` (`create_app` factory), config, logging, DB session, Alembic baseline, health endpoints; get all four CI jobs green on the first PR; then enable branch protection (`DEVELOPMENT.md` §3.3) and confirm Dependabot + secret scanning are active.

**Acceptance criteria**
- `make up` starts db+api; `curl /api/v1/health/ready` → 200
- CI badge green on `main`; branch protection requires `quality, integration, security, docker`
- `make check` and `make test-int` green locally and in CI
- Unit test for config loading (missing env → clear error) and for the problem+json handler

**Out of scope:** any table other than Alembic's version table; UI.

---

## M2 — Benchmark registry

**Goal:** author a benchmark in files, import it, freeze it, query it.

**Scope**
- ORM models + migration: `benchmarks`, `benchmark_versions`, `test_cases`, `test_case_assets`, `rubric_dimensions`
- Pydantic schemas for `benchmark.yaml` and `cases/*.yaml` (strict, `extra="forbid"`)
- `AssetStore` Protocol + local FS implementation (sha256 content-addressed, path-traversal safe)
- `BenchmarkService`: import (validate → hash → persist as draft), freeze (compute `content_hash`, lock), list/get
- DB trigger or service guard making frozen versions immutable
- Endpoints: `POST /benchmarks/import`, `GET /benchmarks`, `GET /benchmark-versions/{id}`, `/cases`, `/rubric`, `POST …/freeze`
- CLI: `evalbench import <path>`
- Seed `benchmarks/demo/0.1.0/` with **10 cases** (text + image) and the 6 rubric dimensions

**Acceptance criteria**
- Importing the same directory twice is idempotent (no duplicates, same `content_hash`)
- Importing a case with a missing `alt_description`, unknown dimension, or `../` asset path fails with a clear validation error
- Freezing then attempting to modify cases/rubric → 409 and DB-level rejection
- Unit tests for schema validation, hashing, path safety; integration test for import→freeze→read

**Out of scope:** running models; UI.

---

## M3 — Model adapters & run engine

**Goal:** execute a frozen benchmark version against a model and persist every result.

**Scope**
- `ModelAdapter` Protocol + `ModelRequest/Response` schemas (ARCHITECTURE §6.2); typed adapter errors
- `FakeAdapter` (deterministic; configurable latency/failures) and **one real adapter** (OpenAI-compatible
  chat endpoint with image parts as base64 data URLs). Both ADR-005 models (hosted VLM + open-weight VLM) run through it by changing `base_url`/`model_id` only
- Tables + migration: `model_configs`, `runs`, `run_results`
- Engine: bounded concurrency, per-call timeout, tenacity retry policy, cost calculation, rate-limit guard
- Persist each `run_results` row as soon as it completes; `resume` re-runs only missing/failed cases
- Endpoints: `POST/GET /model-configs`, `POST /runs`, `GET /runs`, `/runs/{id}`, `/runs/{id}/results`, `cancel`, `resume`
- `Idempotency-Key` support on `POST /runs`
- CLI: `evalbench run --config configs/<name>.yaml`
- Request/response logging with key redaction

**Acceptance criteria**
- E2E with `FakeAdapter`: 10-case run completes; results stored with latency, tokens, cost, attempts, `config_snapshot`, git SHA
- Injected failures: 429/5xx retried up to 3×; `BadRequest` not retried; timeout recorded as `timeout`
- Kill-and-resume test: interrupt mid-run, resume → exactly one result row per case
- Unit tests for retry policy, cost math, redaction; `respx` tests for the real adapter incl. image payload shape
- **No secrets** in DB, logs or fixtures (test asserts it)

**Out of scope:** scoring.

---

## M4 — Automated scoring & aggregate metrics

**Goal:** score results per rubric dimension with deterministic evaluators and compute aggregates.

**Scope**
- Table + migration: `evaluations`
- Evaluator Protocol + registry; implement: `exact_match/regex`, `json_schema`, `refusal_check` (for safety cases),
  `required_phrases` (completeness) — all rule-based and unit-tested
- Optional `llm_judge` evaluator behind a flag, stored as `evaluator_type='llm_judge'`; prompts in versioned files
- `ScoringService`, `POST /runs/{id}/score` (idempotent)
- `metrics/`: `pass_rate`, `percentile`, `cost_summary`, `failure_frequency` — pure functions
- `GET /runs/{id}/summary` returning per-dimension pass rate (by evaluator type), p50/p95 latency, cost, error counts

**Acceptance criteria**
- Scoring the same run twice yields identical rows (idempotent, no duplicates)
- Every evaluator has tests for pass, fail, and malformed-output cases
- Metrics tests compare against hand-verified fixture values
- Summary endpoint matches a SQL cross-check in an integration test

**Out of scope:** human review; comparison.

---

## M5 — Human review workflow & agreement

**Goal:** reviewers score outputs through a UI; agreement is measured.

**Scope**
- Tables + migration: `reviewers`, `reviews`, `error_tags`, `review_error_tags` (+ seed the taxonomy from `docs/error-taxonomy.md`)
- `ReviewService`: queue selection (needs-2nd-rater → rule/human disagreement → random), blind mode, validated submit
- Endpoints: `GET /review-queue`, `POST /reviews`, `GET /agreement`
- `metrics/agreement.py`: Cohen's κ (binary), Krippendorff's α (ordinal) with subset size reported
- Streamlit page `1_Review_Queue.py`: shows prompt, image(s), model output, rubric scoring guide, tag picker, severity, rationale; records `time_spent_seconds`
- Streamlit page `4_Agreement.py`

**Acceptance criteria**
- Submitting a review writes `reviews` + human `evaluations` + tags atomically; duplicate → 409
- Blind mode: response contains no model/provider identifiers (test)
- κ/α match reference values from an independent computation on fixture data
- Manual smoke: reviewer completes 5 reviews end-to-end in the UI (screenshot saved to `docs/images/`)

**Out of scope:** auth beyond static token; reviewer assignment UI.

---

## Phase A — Crossframe Branding, GitHub Sync & CI Baseline

**Goal:** sync verified M1–M5 work to `https://github.com/sunny-stare/Crossframe` and verify CI gates on `main`.

**Scope**
- Rebrand display title/URLs to `Crossframe` in `README.md` and `ui/app.py` (keep `evalbench` Python package slug unchanged)
- Host steps (human): `gh auth login`, `git remote add origin https://github.com/sunny-stare/Crossframe.git`, push `main` + `feat/m5-human-review`, open PR, confirm CI (`quality`, `integration`, `security`, `docker`), enable branch protection on `main`
- Run `make test-int` + `make up` once Docker Desktop is available on host

**Acceptance criteria**
- `make check`, `make e2e`, `make audit` green locally
- Remote CI jobs (`quality`, `integration`, `security`, `docker`) green on GitHub
- `main` protected against direct pushes

---

## Phase B — Comparison, regression, dashboard, export

**Goal:** compare runs with traceable evidence and export reports. (Start in a dedicated session on branch `feat/phase-b-comparison-export`; note initial WIP migration `0006` draft is stashed on `stash@{0}` if needed.)

**Scope**
- Tables + migration (`0006`): `comparisons`, `comparison_findings`, `audit_log`
- `ComparisonService`: paired join on `test_case_id`, per-dimension deltas, regressed/improved labels, McNemar / Wilcoxon with `n` shown, human-vs-auto disagreement analysis, failure clusters (tag-based; TF-IDF+KMeans on rationales as secondary)
- Endpoints: `POST /comparisons`, `GET /comparisons/{id}`, `/findings`
- `ExportService` + endpoints: JSON and CSV for runs and comparisons (shapes in `ARCHITECTURE.md` §6.1), streamed
- Contract tests: `tests/contract/test_openapi_snapshot.py` + export JSON schema validation
- Streamlit pages `2_Run_Explorer.py`, `3_Compare.py` (drill-down from a metric to the underlying case, prompt, output, review)
- Regression suite: CLI command comparing candidate run to baseline and exiting non-zero if configured thresholds are breached

**Acceptance criteria**
- Comparing runs from different benchmark versions → 422
- Exports validate against committed JSON schemas; CSV round-trips in a test
- Every dashboard number links to (or can be reproduced from) the rows behind it
- Unit tests for paired statistics and delta labelling on fixtures with known answers
- `make check` green (and `make test-int` when Docker available)

**Out of scope:** new evaluators; deployment.

---

## Phase C — Evidence release & 12/12 production checklist

**Goal:** credible, reproducible v1 (`Crossframe`) achieving 12/12 on the repository quality checklist. (Start in a dedicated session on branch `feat/phase-c-evidence-release`.)

**Scope**
- Test set ≥ **100 carefully authored cases** meeting `docs/test-set-design.md` inclusion criteria; frozen as `1.0.0`
- Register the second `model_config` (ADR-005; no new adapter code needed); run the **same frozen benchmark** on ≥ 2 model versions/providers
- Human-review a defined subset (target ≥ 30 results) **doubly-reviewed** to compute agreement
- `scripts/build_report.py` generates `docs/results/` (all cases included, errors counted, no cherry-picking)
- Publish: `docs/diagrams/architecture.png`, OpenAPI docs, reproducible run instructions, `docs/images/*.png` screenshots + 2-min demo GIF/video, `docs/failure-cases.md` limitations section, sample exports
- Implement `DEMO_READ_ONLY` (mutating endpoints → 403, with tests) and seed the demo DB from committed exports
- Deploy the demo per `DEVELOPMENT.md` §7 (VPS + Caddy + GitHub Actions); tag `v1.0.0`; record exact steps in `README.md`
- Complete the **12-item Repository Quality Checklist**:
  1. Professional `README.md` with clear problem statement
  2. Architecture diagram (`docs/diagrams/architecture.png`)
  3. Reproducible installation instructions
  4. Sample dataset & evaluation methodology
  5. Actual experiment results & raw outputs (`docs/results/`)
  6. Screenshots or demonstration GIF (`docs/images/`)
  7. Automated unit & integration tests
  8. GitHub Actions CI pipeline
  9. Limitations & known failure modes (`docs/failure-cases.md`)
  10. `.env.example` & proper secret handling
  11. Meaningful commit history
  12. License & dataset attribution

**Acceptance criteria**
- Fresh clone → `make up` → import → run (fake adapter) works by following `README.md` only
- Live demo URL reachable over HTTPS; write endpoints refuse (`403`) in `DEMO_READ_ONLY` mode (test + manual check)
- Report includes: per-dimension pass rate, κ/α with subset size, evaluator disagreement, p50/p95 latency, token/API cost, failure-category frequency, and two-model comparison
- Every number in `README.md`/report is traceable to a script + run IDs
- Limitations section names: test-set size/bias, judge limits, rater count, non-determinism
- All 12/12 Repository Quality Checklist items verified

---

## Multi-Session Handoff Prompts

- **Start Phase B session:**
  > `Read AGENTS.md, ARCHITECTURE.md, and PLAN.md. Implement Phase B (Comparison, regression, dashboard, export) on a fresh branch from main (or check stash@{0} for initial schema/migration 0006 draft). Follow AGENTS.md rules, run make check + make e2e + make audit, auto-tick PLAN.md, and report verified vs external-pending checks.`
- **Start Phase C session:**
  > `Read AGENTS.md, ARCHITECTURE.md, and PLAN.md. Implement Phase C (Evidence release & 12/12 production checklist) on a fresh branch from Phase B. Follow AGENTS.md rules, run make check + make e2e + make audit, auto-tick PLAN.md, and report checklist status.`

---

## Parking lot (ideas not in scope — do not build)

- Audio/video modalities · embedding-based clustering · React UI · job queue/worker pool · multi-tenant auth ·
  prompt-optimization loops · leaderboard export

## Session log (agents: append one line per session)

`YYYY-MM-DD · M<n> · what changed · verification command + result · open questions`
- `2026-12-07 · M1 · implemented config, logging, RFC9457 errors, DB session/Alembic baseline, health endpoints, unit+int tests on feat/m1-foundation · ruff/lint-imports/mypy/pytest passed (16/16 unit, 92%+ cov); alembic --sql verified; docker/CI pending · Docker + GitHub repo setup + Before-M1 domain choice`
- `2026-12-07 · M1 (auto sign-off override) · Pre-M1 docs + auto-milestone workflow committed · make check (16/16 unit, 96.10% cov) + make audit passed; Docker Desktop winget exit 4294967291 & gh auth pending external host elevation/login · advancing to M2 on feat/m2-benchmark-registry`
- `2026-12-07 · M2 (auto sign-off override) · ORM models, migration 0002 + DB triggers, AssetStore, BenchmarkService/Repo, 7 API routes, CLI import, demo 0.1.0 (10 cases, 8 PNGs, 6 rubric dims) · make check (40 unit passed, 91.59% cov) + make audit + alembic --sql passed; make test-int external-pending (Docker) · advancing to M3 on feat/m3-adapters-engine`
- `2026-12-07 · M3 (auto sign-off override) · FakeAdapter + OpenAICompatibleAdapter, ADR-005, tenacity/cost/rate-limit/redact/resume engine, migration 0003, RunService/Repo, /model-configs + /runs API, CLI run, configs/fake_demo.yaml · make check (57 passed, 87.76%+ cov) + make e2e (1 passed) + make audit + alembic --sql passed; make test-int external-pending (Docker) · advancing to M4 on feat/m4-scoring-metrics`
- `2026-12-07 · M4 (auto sign-off override) · migration 0004 (evaluations), rule+llm_judge evaluators + prompts/judge_v1.txt, pure metrics (100% cov), ScoringService/EvaluationRepo, /score + /summary API, reference fixtures · make check (66 passed, 87.53% cov) + make e2e (1 passed) + make audit + alembic --sql (0001..0004) passed; make test-int external-pending (Docker) · advancing to M5 on feat/m5-human-review`
- `2026-12-07 · M5 (auto sign-off override) · migration 0005 (reviewers/reviews/error_tags + 12 seeded tags), kappa/alpha metrics, ReviewService/Repo, /review-queue + /reviews + /agreement + /assets API, Streamlit pages 1 & 4 · make check (71 passed, 88.08% cov) + make e2e (1 passed) + make audit + alembic --sql (0001..0005) passed; make test-int & UI smoke screenshot external-pending · advancing to M6 on feat/m6-comparison-export`
- `2026-12-08 · Phase A · Crossframe branding, multi-session phases in PLAN.md, AGENTS.md §11 update, fixed Alembic async loop in migrations/env.py + multi-stmt DDL in 0002 + integration assertions (PR #7) · CI run 48120808974: quality (24s), security (18s), integration/make test-int (45s), docker (1m25s) ALL PASSED + local make check (71 passed, 88.08% cov) · ready for Phase B`
- `2026-12-09 · Phase B · migration 0006 (comparisons/comparison_findings/audit_log), pure paired stats (McNemar/Wilcoxon/disagreement) + tag/TF-IDF-KMeans clustering, ComparisonService/Repo, ExportService/Repo (streamed JSON/CSV), /comparisons + /export API, CLI export + regression-check, Streamlit pages 2 & 3, contract/unit/e2e/int tests on feat/phase-b-comparison-export · make check (82 passed, 87.74% cov) + make e2e (2 passed) + make audit + alembic --sql passed; make test-int external-pending (no Docker on host, covered by CI) · ready for Phase C`
- `2026-12-09 · Phase C (Slice 1) · DEMO_READ_ONLY 403 guard, X-Request-ID structlog middleware, scripts/{run_benchmark,build_report,seed_demo}.py, UI read-only banner, and unit tests on feat/phase-c-evidence-release · pending >=100-case 1.0.0 dataset, 2 ADR-005 model runs, >=30 double human reviews, visuals, and demo deploy`
