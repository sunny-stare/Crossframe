# Multimodal Evaluation Workbench

[![CI](https://github.com/<your-username>/multimodal-eval-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/<your-username>/multimodal-eval-workbench/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue) ![license](https://img.shields.io/badge/license-MIT-green)

> Versioned multimodal benchmarks, reproducible runs, human review and regression reports.

**Live demo:** _<url — add after first deploy>_ · **Demo video (2 min):** _<link>_ · **API docs:** `/docs`

## Why this exists
<!-- 3-4 sentences: the problem, who has it, what this does differently. -->

## Results (generated, not hand-typed)
<!-- Paste tables produced by scripts/build_report.py. Cite experiment/run ids + git SHA under every table. -->
| Metric | Value | Source |
|---|---|---|
| _TBD after first full evaluation_ | | |

## Architecture
<!-- docs/diagrams/architecture.png + 5-bullet explanation. Link ARCHITECTURE.md. -->

## Quickstart (5 commands)
```bash
git clone https://github.com/<your-username>/multimodal-eval-workbench.git && cd multimodal-eval-workbench
cp .env.example .env            # add keys only if you want live model calls
make setup                      # needs uv + Docker
make up                         # API on :8000 (docs at /docs)
make check                      # lint + types + tests
```

## Screenshots
<!-- docs/images/*.png -->

## Design decisions
Short list linking `docs/adr/`.

## Known limitations & failure cases
Be specific and honest. Link `docs/failure-cases.md` (if present).

## Project docs
`ARCHITECTURE.md` · `PLAN.md` · `AGENTS.md` · `DEVELOPMENT.md` · `CONTRIBUTING.md`

## License
MIT
