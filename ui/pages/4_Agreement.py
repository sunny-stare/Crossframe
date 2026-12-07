"""Streamlit page displaying inter-rater Cohen's kappa and Krippendorff's alpha."""

from __future__ import annotations

import httpx
import pandas as pd
import streamlit as st
from ui.api_client import WorkbenchApiClient


def main() -> None:
    """Render inter-rater agreement report per benchmark version."""
    st.set_page_config(page_title="Inter-Rater Agreement", layout="wide")
    st.title("Inter-Rater Agreement (Kappa & Alpha)")
    client = WorkbenchApiClient()

    try:
        benchmarks = client.list_benchmarks()
        if not benchmarks:
            st.info("No benchmarks imported yet.")
            return
        slug = st.selectbox("Benchmark", [b.slug for b in benchmarks])
        versions = client.list_versions(slug)
        if not versions:
            st.info("No versions available for selected benchmark.")
            return
        ver_map = {f"{v.version} ({v.status.value})": v.id for v in versions}
        chosen = st.selectbox("Version", list(ver_map.keys()))
        report = client.get_agreement(ver_map[chosen])
        if not report.dimensions:
            st.warning("No human reviews submitted for this benchmark version yet.")
            return

        rows = [
            {
                "dimension": d.dimension_key,
                "cohens_kappa_binary": d.cohens_kappa,
                "krippendorffs_alpha_ordinal": d.krippendorffs_alpha,
                "doubly_reviewed_n": d.doubly_reviewed_n,
                "binary_pairs_n": d.binary_pairs_n,
                "raters": d.rater_count,
            }
            for d in report.dimensions
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
    except httpx.HTTPError as exc:
        st.error(f"API request failed: {exc}")


if __name__ == "__main__":
    main()
