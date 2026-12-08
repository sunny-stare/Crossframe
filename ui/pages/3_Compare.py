"""Streamlit Compare page for paired regressions, significance tests, clusters, and drill-down."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st
from ui.api_client import WorkbenchApiClient

from evalbench.schemas.comparison import (
    ComparisonCreateRequest,
    ComparisonDTO,
    ComparisonFindingDTO,
    EvaluatorBasis,
    FindingKind,
)
from evalbench.schemas.export import ExportFormat

if TYPE_CHECKING:
    from uuid import UUID


def _render_dimension_summary(comp: ComparisonDTO) -> None:
    st.subheader("Paired Per-Dimension Deltas & Significance")
    st.caption(
        f"Comparison `{comp.id}` · Paired cases: {comp.summary.paired_cases} · "
        f"Basis: `{comp.summary.evaluator_basis.value}`"
    )
    if not comp.summary.dimensions:
        st.info("No paired evaluations found across baseline and candidate runs.")
        return

    df = pd.DataFrame([d.model_dump() for d in comp.summary.dimensions])
    st.dataframe(df, use_container_width=True)
    fig = px.bar(
        df,
        x="dimension_key",
        y="mean_delta",
        color="regressed_count",
        title="Mean Score Delta (Candidate - Baseline)",
    )
    st.plotly_chart(fig, use_container_width=True)


def _render_disagreement_and_clusters(comp: ComparisonDTO) -> None:
    if comp.summary.human_vs_auto_disagreement:
        st.subheader("Human vs Automated Evaluator Disagreement")
        st.dataframe(
            pd.DataFrame([d.model_dump() for d in comp.summary.human_vs_auto_disagreement]),
            use_container_width=True,
        )

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Failure Clusters (Taxonomy Tags)")
        if comp.summary.tag_clusters:
            st.dataframe(
                pd.DataFrame([t.model_dump() for t in comp.summary.tag_clusters]),
                use_container_width=True,
            )
        else:
            st.info("No taxonomy error tags recorded.")
    with c2:
        st.subheader("Failure Clusters (TF-IDF + KMeans Rationales)")
        if comp.summary.rationale_clusters:
            st.dataframe(
                pd.DataFrame([c.model_dump() for c in comp.summary.rationale_clusters]),
                use_container_width=True,
            )
        else:
            st.info("Need at least 2 review rationales for text clustering.")


def _render_findings_drilldown(
    client: WorkbenchApiClient,
    comp: ComparisonDTO,
) -> None:
    st.subheader("Findings Drill-Down")
    col_f1, col_f2 = st.columns(2)
    kind_choice = col_f1.selectbox(
        "Finding kind",
        [
            "all",
            FindingKind.REGRESSED.value,
            FindingKind.IMPROVED.value,
            FindingKind.UNCHANGED.value,
        ],
    )
    dim_options = ["all", *[d.dimension_key for d in comp.summary.dimensions]]
    dim_choice = col_f2.selectbox("Dimension", dim_options)

    findings = client.list_comparison_findings(
        comp.id,
        kind=None if kind_choice == "all" else FindingKind(kind_choice),
        dimension_key=None if dim_choice == "all" else dim_choice,
        limit=200,
    ).items
    if not findings:
        st.info("No findings match the selected filter.")
        return

    st.dataframe(
        pd.DataFrame(
            [
                {
                    "case_key": f.case_key,
                    "dimension": f.dimension_key,
                    "baseline_score": f.baseline_score,
                    "candidate_score": f.candidate_score,
                    "delta": f.delta,
                    "kind": f.kind.value,
                }
                for f in findings
            ]
        ),
        use_container_width=True,
    )

    finding_map: dict[str, ComparisonFindingDTO] = {
        f"{f.case_key} · {f.dimension_key} (delta {f.delta:+d}, {f.kind.value})": f
        for f in findings
    }
    chosen_label = st.selectbox("Inspect Paired Case Evidence", list(finding_map.keys()))
    chosen = finding_map[chosen_label]

    baseline_export = client.export_run_json(comp.baseline_run_id)
    candidate_export = client.export_run_json(comp.candidate_run_id)
    base_row = next((r for r in baseline_export.results if r.case_key == chosen.case_key), None)
    cand_row = next((r for r in candidate_export.results if r.case_key == chosen.case_key), None)

    if base_row is not None:
        st.markdown("**Prompt**")
        st.write(base_row.prompt)
    left, right = st.columns(2)
    with left:
        st.markdown(f"**Baseline Response (score: {chosen.baseline_score})**")
        st.code(base_row.response if base_row and base_row.response else "(empty)", language="text")
        if base_row and base_row.reviews:
            st.dataframe(pd.DataFrame([r.model_dump() for r in base_row.reviews]))
    with right:
        st.markdown(f"**Candidate Response (score: {chosen.candidate_score})**")
        st.code(cand_row.response if cand_row and cand_row.response else "(empty)", language="text")
        if cand_row and cand_row.reviews:
            st.dataframe(pd.DataFrame([r.model_dump() for r in cand_row.reviews]))


def _select_or_create_comparison(client: WorkbenchApiClient) -> ComparisonDTO | None:
    runs = client.list_runs(limit=50).items
    if len(runs) < 2:  # noqa: PLR2004
        st.info("Execute at least two runs on the same benchmark version to compare them.")
        return None
    configs = {c.id: c for c in client.list_model_configs()}
    run_labels: dict[str, UUID] = {
        f"{configs[r.model_config_id].name if r.model_config_id in configs else r.model_config_id} "
        f"[{r.status.value}] ({str(r.id)[:8]})": r.id
        for r in runs
    }
    with st.sidebar.form("create_comparison_form"):
        base_label = st.selectbox("Baseline Run", list(run_labels.keys()), index=1)
        cand_label = st.selectbox("Candidate Run", list(run_labels.keys()), index=0)
        basis = st.selectbox("Evaluator Basis", [b.value for b in EvaluatorBasis])
        if st.form_submit_button("Compare Runs"):
            created = client.create_comparison(
                ComparisonCreateRequest(
                    baseline_run_id=run_labels[base_label],
                    candidate_run_id=run_labels[cand_label],
                    evaluator_basis=EvaluatorBasis(basis),
                )
            )
            st.session_state["selected_comparison_id"] = str(created.id)
            st.rerun()

    existing = client.list_comparisons(limit=50).items
    if not existing:
        return None
    comp_map = {
        f"{str(c.id)[:8]} ({c.summary.evaluator_basis.value}, n={c.summary.paired_cases})": c
        for c in existing
    }
    chosen_comp = st.sidebar.selectbox("Saved Comparisons", list(comp_map.keys()))
    return comp_map[chosen_comp]


def main() -> None:
    """Render the Streamlit Run Comparison & Regression page."""
    st.set_page_config(page_title="Run Compare", layout="wide")
    st.title("Compare & Regression Analysis")
    client = WorkbenchApiClient()

    try:
        comp = _select_or_create_comparison(client)
        if comp is None:
            return
        d1, d2 = st.columns(2)
        d1.download_button(
            "Download Comparison JSON",
            data=client.export_comparison_raw(comp.id, ExportFormat.JSON),
            file_name=f"comparison-{comp.id}.json",
            mime="application/json",
        )
        d2.download_button(
            "Download Comparison CSV",
            data=client.export_comparison_raw(comp.id, ExportFormat.CSV),
            file_name=f"comparison-{comp.id}.csv",
            mime="text/csv",
        )
        _render_dimension_summary(comp)
        _render_disagreement_and_clusters(comp)
        _render_findings_drilldown(client, comp)
    except httpx.HTTPError as exc:
        st.error(f"API request failed: {exc}")


if __name__ == "__main__":
    main()
