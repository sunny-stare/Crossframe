"""Streamlit entrypoint for the Multimodal Evaluation Workbench UI."""

from __future__ import annotations

import streamlit as st


def main() -> None:
    """Render workbench landing page and navigation summary."""
    st.set_page_config(
        page_title="Crossframe — Multimodal Evaluation Workbench",
        layout="wide",
    )
    st.title("Crossframe")
    st.caption("Multimodal Evaluation & Regression Workbench")
    st.markdown(
        "Use the sidebar pages to inspect prioritized human review items (`Review Queue`) "
        "and inter-rater agreement metrics (`Agreement`)."
    )


if __name__ == "__main__":
    main()
