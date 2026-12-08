# AGENTS.md — Multimodal Evaluation Workbench

Instructions for AI coding agents (Codex, Google Antigravity, Claude Code, Cursor, etc.) and human
contributors. These rules are **mandatory**. If a rule blocks you, stop and ask; do not work around it.

> Claude Code reads `CLAUDE.md`; keep it as a one-line file containing `@AGENTS.md`.

## 0. Read first, in this order

1. `PLAN.md` — find the **current milestone** (first one not marked ✅). Work **only** on it.
2. `ARCHITECTURE.md` — schema, API contracts, folder layout. It is authoritative.
3. This file.

If a task needs something not in the current milestone, **do not build it**. Add a note under
"Parking lot" in `PLAN.md` and continue.

## 1. Stack (do not substitute)

Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2.0 async + Alembic · PostgreSQL 16 · httpx ·
tenacity · Streamlit · pytest · ruff · mypy · uv · Docker. Adding a dependency requires a
one-paragraph ADR in `docs/adr/` explaining why the stdlib/existing deps are insufficient.

## 2. Commands (run before saying "done")

```bash
make setup        # uv sync + pre-commit install
make lint         # ruff check . && ruff format --check .
make typecheck    # mypy --strict src tests
make test         # pytest -m "not e2e" --cov
make test-int     # integration tests (Docker required)
make e2e          # end-to-end with FakeAdapter
make check        # lint + typecheck + test  (must be green to finish a task)
make up           # docker compose up --build
```

A task is **not done** until `make check` passes and, if you touched DB or API, `make test-int` passes.
Paste the relevant command output summary in your final message. Never claim tests pass without running them.

## 3. Typing rules (strict)

- `mypy --strict` must pass with zero errors. No new `# type: ignore` unless followed by a specific
  error code and a reason comment (`# type: ignore[arg-type]  # httpx stub gap, issue #123`).
- **Never use `Any`** (explicit or implicit via untyped defs). Use `JsonValue`, `TypedDict`,
  `Protocol`, generics, or a Pydantic model. `object` + narrowing is acceptable at true boundaries.
- Every function and method has full parameter and return annotations. Public attributes are typed.
- All data crossing a boundary (HTTP, DB JSONB, provider response, YAML, CSV) is **parsed into a
  Pydantic model** immediately. No passing raw `dict` through the code.
- Use `Literal`/`StrEnum` for closed sets (status, modality, severity). No magic strings.
- Prefer immutability: `frozen=True` on DTOs, `tuple`/`frozenset` over `list`/`set` where possible.
- No `print`. Use `structlog` via `evalbench.logging`.

## 4. Architecture rules

- Respect the layering in `ARCHITECTURE.md §4`: `api → services → repositories → db`. Violations
  fail `import-linter` in CI.
- **Routes are thin**: parse → call one service method → map to response. No SQL, no business rules.
- **Services** hold business logic and take dependencies via constructor injection (repos, adapters,
  clock). No module-level singletons, no global state, no `datetime.now()` inline (inject a `Clock`).
- **Repositories** are the only code that imports SQLAlchemy sessions/models.
- **Only `config.py` reads environment variables.**
- Metrics functions in `evalbench/metrics/` are **pure** (no I/O) and have reference-value tests.
- Schema changes: write an Alembic migration. Never edit a migration that has been merged. Never
  `create_all()` outside tests.
- Frozen benchmark versions are immutable. Any code path that mutates one is a bug.
- Async everywhere on the I/O path; never call blocking I/O inside `async def` (use `anyio.to_thread`).
- Every outbound model call has an explicit timeout and goes through the engine's retry policy.

## 5. Testing rules

- **Every service, evaluator, adapter and metric function has unit tests** — happy path, edge cases,
  and at least one failure path. A new service file without a test file is rejected.
- Bug fix ⇒ add a failing test first, then the fix.
- **Unit tests never touch the network or a real DB.** Use `FakeAdapter`, `respx`, in-memory fakes.
- Integration tests use real Postgres (testcontainers) and are marked `integration`.
- **CI must never call a paid provider API.** Live-provider smoke tests are marked `live`, skipped
  by default, and run only manually.
- Tests are deterministic: fixed seeds, injected clock, no `sleep` (use fake timers).
- Statistical code (κ, α, percentiles, McNemar) is verified against independently computed
  reference values committed in `tests/fixtures/`.
- Coverage gate ≥ 85% for `services/`, `engine/`, `metrics/`, `evaluators/`. Don't game it with assertion-free tests.

## 6. Error handling & security

- Define domain exceptions in `evalbench/errors.py`; map them to RFC 9457 problem responses in
  `api/errors.py`. Never leak stack traces or provider payloads to clients.
- No bare `except:` and no swallowing exceptions. Catch the narrowest type, log with context, re-raise or convert.
- Secrets only via env vars. **Never commit** keys, `.env`, real model outputs containing keys, or
  private data. `.env.example` lists variable names only.
- Redact `Authorization`/API keys in logs and persisted raw responses (test for it).
- Validate all file paths against the benchmarks root; reject traversal and symlinks.
- SQL only through SQLAlchemy with bound parameters. No string-formatted SQL.

## 7. Evaluation integrity (project-specific, non-negotiable)

- **Never fabricate or hand-edit results, metrics, scores or reviews.** Anything in `docs/results/`
  or the README that is a number must be generated by a script in `scripts/` from DB rows, and the
  script path + run IDs must be cited next to it.
- No cherry-picking: reports include **all** cases of a run, including errors/timeouts, with counts.
- Human reviews are ground truth. LLM-judge scores are stored with `evaluator_type='llm_judge'`
  and always reported separately.
- Benchmark cases are authored/openly licensed with the license recorded. Don't scrape or paste
  copyrighted images or text.
- Do not tune prompts/rubrics against the benchmark and then report results on that same benchmark
  version without noting it in the limitations section.
- Placeholders like `[N]` stay placeholders until a script fills them.

## 8. Code style

- `ruff` rules: `E,F,I,UP,B,SIM,ASYNC,S,PL,RUF,C4,PT,TCH` (config in `pyproject.toml`). Line length 100.
- Names: modules `snake_case`, classes `PascalCase`, constants `UPPER_SNAKE`. Functions do one thing
  and are ≤ 40 lines; split otherwise.
- Docstrings (Google style) on every public class/function describing *why/contract*, not restating the code.
- No dead code, no commented-out code, no TODOs without an issue reference or `PLAN.md` parking-lot entry.
- Prompts and rubric text live in versioned files (`benchmarks/`, `src/evalbench/evaluators/prompts/`), never inline in logic.

## 9. Workflow & scope control

- One milestone → one or more small PRs. Aim for **≤ 400 changed lines** and **≤ 15 files** per PR.
- Before coding: restate the milestone's acceptance criteria and list the files you'll touch.
- Smallest vertical slice first; commit often with Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
- Do not refactor unrelated code. Do not rename public contracts without updating `ARCHITECTURE.md`.
- If `ARCHITECTURE.md` and the code disagree, update `ARCHITECTURE.md` in the same PR (or stop and ask).
- If requirements are ambiguous or a decision is marked **open** in the ADR index, choose the pro-market,
  production-SWE-aligned option, record the rationale and trade-offs, and keep moving.
- Post-milestone checks run automatically (`make check`, `make test-int` when Docker is available, `make audit`);
  auto-tick `PLAN.md` without waiting for manual tick confirmation, display a sign-off notice of verified vs.
  external-pending checks, and proceed immediately to the next milestone on a fresh branch.

## 10. Definition of Done (checklist for every PR)

- [ ] Acceptance criteria of the current milestone satisfied
- [ ] `make check` green (and `make test-int` if DB/API changed)
- [ ] New/changed behavior has tests; no `Any`; no unexplained `type: ignore`
- [ ] Migration added + reversible, if schema changed
- [ ] `ARCHITECTURE.md` / OpenAPI snapshot updated if contracts changed
- [ ] No secrets, no network in unit tests, no fabricated numbers
- [ ] README/docs updated for any user-visible change
- [ ] Final message lists: what changed, how verified, what is left

## 11. Git, CI and tooling rules for agents

- Work on a branch named `feat/m<n>-<slug>`; **never commit or push directly to `main`**, never force-push, never `--no-verify`.
- Use Conventional Commits and reference the milestone. Open PRs with the template; paste real `make check` output.
- **Do not modify** `.github/workflows/*`, branch protection, `Dockerfile`, `docker-compose.prod.yml`, `Caddyfile` or `LICENSE` unless the current milestone explicitly says to; if you must, explain why in the PR.
- Agents may configure git remotes, push branches, open/merge PRs, and run `gh` workflows when explicitly approved by the user after explaining the covered steps and future steps; never force-push or use `--no-verify`.
- Never read, print or commit `.env`, `.env.prod`, SSH keys or tokens. If you see a secret, stop and tell the human to rotate it.
- Do not run production deploys without explicit user approval after explaining covered and future steps.
- One agent per branch. Parallel agents must use separate git worktrees.
- Keep this file under ~20 KB (some tools truncate rule files at ~24 KB); put long material in `docs/` and link it.
- Setup, IDE notes and the showcase checklist live in `DEVELOPMENT.md` — consult it before changing tooling.
- Optional skills are listed in `DEVELOPMENT.md` §10; they never override this file.
