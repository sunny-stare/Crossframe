# Crossframe

[![CI](https://github.com/sunny-stare/Crossframe/actions/workflows/ci.yml/badge.svg)](https://github.com/sunny-stare/Crossframe/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue) ![license](https://img.shields.io/badge/license-MIT-green)

> Versioned multimodal benchmarks, reproducible runs, blind human review, and regression reports.

**Live demo:** _<url — add after first deploy>_ · **Demo video (2 min):** _<link>_ · **API docs:** `/docs`

## Why this exists
Multimodal LLM evaluations break silently when prompts, image assets, or judge rubrics drift across runs. Crossframe locks benchmarks into immutable semver snapshots, executes reproducible runs with full payload/cost/latency capture, calibrates automated rules against blind human reviews ($\kappa$ / $\alpha$), and gates releases with paired regression comparisons.

## Results (generated, not hand-typed)
<!-- Paste tables produced by scripts/build_report.py. Cite experiment/run ids + git SHA under every table. -->
| Metric | Value | Source |
|---|---|---|
| _TBD after Phase C evidence release_ | | |

## Architecture
<!-- docs/diagrams/architecture.png + 5-bullet explanation. Link ARCHITECTURE.md. -->
Layered modular monolith: `api → services → repositories → db` with pure `metrics/`, pluggable `adapters/`, and Streamlit `ui/`. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Quickstart (5 commands)
```bash
git clone https://github.com/sunny-stare/Crossframe.git && cd Crossframe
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
