# ADR-004 — Streamlit UI Over React for v1

- **Status:** Accepted
- **Date:** 2026-12-07
- **Context:** Crossframe needs a blind human review queue, run explorer, paired comparison view, and inter-rater agreement dashboard with minimal frontend maintenance overhead.

## Decision

Build `ui/` in Streamlit talking exclusively to the FastAPI HTTP API (`api_client.py`), importing no internal `evalbench` packages except shared Pydantic schemas.

## Consequences

- **Pros:** Pure Python stack; fast iteration on Plotly charts and review forms; strict API boundary preserved.
- **Cons:** Less custom client-side interactivity than a React SPA; revisit only if UI workflows outgrow Streamlit (`ARCHITECTURE.md` §12).
