# Crossframe

[![CI](https://github.com/sunny-stare/Crossframe/actions/workflows/ci.yml/badge.svg)](https://github.com/sunny-stare/Crossframe/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Crossframe compares two multimodal model runs on the same frozen set of prompts and images. Inspect the cases where a candidate improved or regressed, collect blind human reviews, and export the evidence behind a release decision.

[Example evaluation report](docs/results/report.md) · [Benchmark design](docs/test-set-design.md) · [Architecture](ARCHITECTURE.md)

**Stack**  Python · FastAPI · PostgreSQL · Streamlit · Docker

## Example comparison

One [benchmark case](benchmarks/chart-table-qa/1.0.0/cases/case_07.yaml) asks how much incident counts rose from 52 to 55. The [chart](benchmarks/chart-table-qa/1.0.0/assets/bar_truncated_incidents.png) starts its vertical axis at 50, so a small numerical change looks large. The reference answer gives a 5.77% increase.

The bundled chart and table benchmark pairs 35 baseline answers with 35 candidate answers. On the rule for task correctness, the candidate passed three additional cases, and no previously passing case failed.

| Rule-based outcome | Baseline | Candidate |
| --- | ---: | ---: |
| Cases passing task correctness | 28 of 35 | 31 of 35 |
| Pass rate | 80.0% | 88.6% |
| Execution errors | 0 | 0 |

These figures come from the deterministic `FakeAdapter` fixture for `chart-table-qa@1.0.0`. The [generated report](docs/results/report.md) includes the run IDs, scoring dimensions, and paired findings. Its timing, costs, and reviewer scores are simulated. To reproduce the example after installing the development dependencies, run `uv run python -m scripts.generate_evidence`.

## Run locally

Install Docker with Compose, then run the following from a terminal.

```sh
git clone https://github.com/sunny-stare/Crossframe.git
cd Crossframe
cp .env.example .env
docker compose up --build
```

Once the API finishes its database migrations, open the [Streamlit workbench](http://localhost:8501) or [interactive API reference](http://localhost:8000/docs). To populate a fresh database, run the following in a second terminal from the repository root.

```sh
docker compose exec api python scripts/seed_demo.py
```

The seed script imports a small demo benchmark, executes and scores two runs, and prints their IDs and the comparison ID. It runs without model provider credentials. Use the **Compare** page to inspect the paired results.

## Evaluation workflow

1. **Freeze a benchmark.** Crossframe records a version and SHA-256 content hash for the benchmark so later runs can reference the same inputs.
2. **Run a model.** Choose the deterministic adapter or an OpenAI-compatible endpoint. The engine persists each case with its payload, latency, and cost and supports resuming interrupted runs.
3. **Score and review.** Inspect rule scores, collect blind reviews, and measure inter-rater agreement with Cohen’s kappa and Krippendorff’s alpha.
4. **Compare runs.** Pair baseline and candidate outputs by case, inspect regressions by scoring dimension, and export the results.

![Illustrated overview of the Crossframe dashboard](docs/images/dashboard_overview.png)

## Architecture and development

The Streamlit UI calls the FastAPI service over HTTP. The service layer coordinates evaluation and review, and repositories persist the results in PostgreSQL.

![Crossframe architecture showing the UI, API, service and storage layers](docs/diagrams/architecture.png)

With Python 3.12, uv, and Make installed, run `make setup` to install development dependencies and Git hooks. Run `make check` for linting, formatting, import contracts, type checking, and tests with coverage. Run `make test-int` with Docker available for PostgreSQL integration tests.

| Design area | Decision records |
| --- | --- |
| Application | [Modular monolith](docs/adr/ADR-001-modular-monolith.md) · [Streamlit UI](docs/adr/ADR-004-streamlit-ui.md) |
| Evaluation | [Human review](docs/adr/ADR-002-human-ground-truth.md) · [Immutable benchmarks](docs/adr/ADR-003-immutable-benchmarks.md) · [Model configuration](docs/adr/ADR-005-model-configs.md) |
| Deployment | [Demo hosting](docs/adr/ADR-006-demo-hosting.md) · [Read-only mode](docs/adr/ADR-007-read-only-demo.md) |

[Known limitations and failure cases](docs/failure-cases.md) · [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [MIT license](LICENSE)
