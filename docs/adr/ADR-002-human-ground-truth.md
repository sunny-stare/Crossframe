# ADR-002 — Human Review Is Ground Truth; LLM Judge Is Auxiliary

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Automated LLM judges exhibit verbosity, position, and self-preference biases that can silently corrupt evaluation conclusions if merged with human judgments.

## Decision

Store automated rule scores (`evaluator_type='rule'`), LLM-judge scores (`evaluator_type='llm_judge'`), and blind human reviews (`reviews`) separately. Never merge LLM-judge scores into human metrics; calibrate automated evaluators against doubly-reviewed human ratings using Cohen's κ (binary) and Krippendorff's α (ordinal).

## Consequences

- **Pros:** Transparent provenance and honest calibration; paired comparisons explicitly declare `evaluator_basis`.
- **Cons:** Requires human review effort (`n >= 30` doubly-reviewed items) to establish inter-rater reliability.
