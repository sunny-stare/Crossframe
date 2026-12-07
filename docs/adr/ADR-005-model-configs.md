# ADR-005 — Dual-Model Comparison via One OpenAI-Compatible Adapter

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** We need to evaluate a hosted frontier VLM and an open-weight VLM on identical frozen benchmarks (`ARCHITECTURE.md` §13) while keeping the adapter surface minimal, deterministic in CI (`FakeAdapter`), and easy to test with `respx`.

## Decision

Route both live models through a single **`OpenAICompatibleAdapter`** (`src/evalbench/adapters/openai_compat.py`) speaking `/chat/completions` with base64 `data:<mime>;base64,...` image parts. Switch models strictly via `model_configs` (`base_url`, `model_id`, `api_key_env` reference):

1. **Model A (Hosted frontier VLM):** `provider: openai_compat`, `model_id: gpt-4o-mini` (or current frontier vision tier), `base_url: https://api.openai.com/v1`, `api_key_env: MODEL_A_API_KEY`.
2. **Model B (Open-weight VLM):** `provider: openai_compat`, `model_id: Qwen/Qwen2.5-VL-72B-Instruct`, `base_url: https://router.huggingface.co/v1` (or local Ollama/vLLM OpenAI-compatible server), `api_key_env: MODEL_B_API_KEY`.

Exact unit token prices (`price_input_per_mtok`, `price_output_per_mtok`) must be verified against provider pricing pages on the day a live M7 evidence run executes.

## Consequences

- **Pros:** One HTTP payload serializer and error mapper to unit-test and maintain; supports local vLLM/Ollama with zero code changes.
- **Cons:** Provider-specific extensions outside OpenAI chat completions are out of scope for v1.
