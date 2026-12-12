# Known Limitations & Failure Cases

## Architectural & Scope Limitations (v1)

1. **In-process run execution:** Runs execute via `asyncio` background tasks inside the FastAPI process (`ADR-001`). A process restart interrupts active runs, though persisted `run_results` rows allow crash-safe recovery via `POST /api/v1/runs/{id}/resume`.
2. **Single-token write auth:** Write endpoints use a static `X-API-Key` header (`EVALBENCH_API_KEY`) rather than multi-tenant RBAC/OAuth. Public deployments must set `DEMO_READ_ONLY=true` (`ADR-007`).
3. **Modalities:** v1 supports text + PNG/image inputs only (`chart-table-qa@1.0.0`). Audio and video are out of scope (`ARCHITECTURE.md` §1, §12).
4. **Provider non-determinism:** Even with `temperature=0.0` and a fixed `seed`, hosted VLM providers can produce non-identical outputs across runs.

## Failure Modes Tested (`chart-table-qa@1.0.0`)

- **Cross-modal text-bias traps (`ctq-conflict-*`):** These cases test whether a model accepts false monotonic or extrema premises stated in the prompt rather than checking the rendered chart/table.
- **Truncated y-axis exaggeration (`ctq-bar-07`):** Truncated axes (`y_min=50`) can encourage visual overestimation of small deltas (`52 -> 55`, `+5.77%`) unless values are read directly.
- **Strict JSON formatting slips (`ctq-table-07`):** Prose wrappers or missing keys trigger `JsonSchemaEvaluator` failures on `instruction_adherence` even when the underlying numeric value is correct.
- **Missing-data interpolation (`ctq-line-06`, `ctq-conflict-03`):** Models may hallucinate an interpolated value for `D4` instead of reporting the visible gap.
