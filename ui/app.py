"""Streamlit entrypoint for the Multimodal Evaluation Workbench UI."""

from __future__ import annotations

import os

import streamlit as st


def main() -> None:
    """Render workbench landing page and navigation summary."""
    st.set_page_config(
        page_title="Crossframe — Multimodal Evaluation Workbench",
        layout="wide",
    )
    st.title("Crossframe")
    st.caption("Multimodal Evaluation & Regression Workbench")
    if os.environ.get("DEMO_READ_ONLY", "").lower() == "true":
        st.info("Read-only demo mode is active: mutating actions return HTTP 403.")
    st.markdown(
        "Use the sidebar pages to inspect human review items (`Review Queue`), explore runs "
        "(`Run Explorer`), compare baseline vs candidate runs (`Compare`), and monitor "
        "inter-rater agreement (`Agreement`)."
    )


if __name__ == "__main__":
    main()
