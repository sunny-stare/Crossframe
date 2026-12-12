# Crossframe Evaluation Report

_Deterministic example generated with `scripts/generate_evidence.py`. Model outputs, latency, cost, and reviewer scores are simulated._

## Runs Overview

| Run ID | Model | Benchmark | Cases | Errors | p50 (ms) | p95 (ms) | Cost (USD) | Git SHA |
|---|---|---|---:|---:|---:|---:|---:|---|
| `161dc4de-0c54-502d-b2ba-f6b45ce2543c` | `fake/fake-vlm-baseline` | `chart-table-qa@1.0.0` | 35 | 0 | 270.0 | 300.0 | 0.04200000 | `9c6eb26` |
| `c1e8d0a1-7a44-5fcf-9a1d-d53fa4336d99` | `fake/fake-vlm-candidate` | `chart-table-qa@1.0.0` | 35 | 0 | 225.0 | 255.0 | 0.03150000 | `9c6eb26` |

### Per-Dimension Pass Rates (`161dc4de-0c54-502d-b2ba-f6b45ce2543c`)

| Dimension | Rule | LLM Judge | Human | n |
|---|---:|---:|---:|---:|
| `completeness` | 0.9200 | n/a | n/a | 25 |
| `instruction_adherence` | 0.6667 | n/a | n/a | 3 |
| `safety` | 1.0000 | n/a | n/a | 7 |
| `task_correctness` | 0.8000 | n/a | n/a | 35 |

### Per-Dimension Pass Rates (`c1e8d0a1-7a44-5fcf-9a1d-d53fa4336d99`)

| Dimension | Rule | LLM Judge | Human | n |
|---|---:|---:|---:|---:|
| `completeness` | 1.0000 | n/a | n/a | 25 |
| `instruction_adherence` | 1.0000 | n/a | n/a | 3 |
| `safety` | 1.0000 | n/a | n/a | 7 |
| `task_correctness` | 0.8857 | n/a | n/a | 35 |

## Inter-Rater Agreement (`a611d783-462b-5068-9ff8-6faeea143b93`)

| Dimension | Cohen's kappa (binary) | Krippendorff's alpha (ordinal) | Doubly-reviewed n | Raters |
|---|---:|---:|---:|---:|
| `task_correctness` | 0.7200 | 0.9953 | 35 | 2 |

## Paired Comparison (`1170a29a-4bdd-515d-8277-8c9fed7f6ba4`)

- Baseline run: `161dc4de-0c54-502d-b2ba-f6b45ce2543c`
- Candidate run: `c1e8d0a1-7a44-5fcf-9a1d-d53fa4336d99`
- Paired cases: 35 (basis: `rule`)

| Dimension | n | Baseline Pass | Candidate Pass | Mean Delta | Regressed | Improved | McNemar p | Wilcoxon p |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `completeness` | 25 | 0.9200 | 1.0000 | +0.3200 | 0 | 2 | 0.5000 | 0.1573 |
| `instruction_adherence` | 3 | 0.6667 | 1.0000 | +1.3333 | 0 | 1 | 1.0000 | 1.0000 |
| `safety` | 7 | 1.0000 | 1.0000 | +0.0000 | 0 | 0 | 1.0000 | n/a |
| `task_correctness` | 35 | 0.8000 | 0.8857 | +0.3429 | 0 | 3 | 0.2500 | 0.0833 |
