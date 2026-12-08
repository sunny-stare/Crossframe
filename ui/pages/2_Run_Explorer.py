"""Streamlit Run Explorer page with metrics, pass-rate breakdown, drill-down, and exports."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st
from ui.api_client import WorkbenchApiClient

from evalbench.schemas.export import ExportFormat, ExportResultRow, RunExportPayload

if TYPE_CHECKING:
    from evalbench.schemas.benchmark import TestCaseDTO
    from evalbench.schemas.run import RunDTO


def _render_top_metrics(run: RunDTO, export: RunExportPayload) -> None:
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Cases", export.summary.cases)
    c2.metric("Errors", export.summary.errors)
    p50 = f"{export.summary.latency_ms.p50:.1f} ms" if export.summary.latency_ms.p50 else "n/a"
    p95 = f"{export.summary.latency_ms.p95:.1f} ms" if export.summary.latency_ms.p95 else "n/a"
    c3.metric("p50 Latency", p50)
    c4.metric("p95 Latency", p95)
    c5.metric("Cost (USD)", f"${export.summary.cost_usd}")
    st.caption(
        f"Run `{run.id}` · Status: `{run.status.value}` · "
        f"Benchmark: `{export.run.benchmark.slug}@{export.run.benchmark.version}` · "
        f"Model: `{export.run.model.provider}/{export.run.model.model_id}`"
    )


def _render_pass_rates(export: RunExportPayload) -> None:
    st.subheader("Per-Dimension Pass Rates")
    rows: list[dict[str, object]] = []
    chart_rows: list[dict[str, object]] = []
    for dim_key, item in sorted(export.summary.pass_rate_by_dimension.items()):
        rows.append(
            {
                "dimension": dim_key,
                "rule": item.rule,
                "llm_judge": item.llm_judge,
                "human": item.human,
                "n": item.n,
            }
        )
        for ev_type, val in (
            ("rule", item.rule),
            ("llm_judge", item.llm_judge),
            ("human", item.human),
        ):
            if val is not None:
                chart_rows.append(
                    {"dimension": dim_key, "evaluator_type": ev_type, "pass_rate": val}
                )
    if not rows:
        st.info("No evaluations recorded for this run yet. Score the run first.")
        return
    st.dataframe(pd.DataFrame(rows), use_container_width=True)
    if chart_rows:
        fig = px.bar(
            pd.DataFrame(chart_rows),
            x="dimension",
            y="pass_rate",
            color="evaluator_type",
            barmode="group",
            range_y=[0, 1.05],
        )
        st.plotly_chart(fig, use_container_width=True)


def _render_case_drilldown(
    client: WorkbenchApiClient,
    export: RunExportPayload,
    cases_by_key: dict[str, TestCaseDTO],
) -> None:
    st.subheader("Case Drill-Down")
    statuses = sorted({row.status for row in export.results})
    chosen_status = st.selectbox("Filter by status", ["all", *statuses])
    filtered = [row for row in export.results if chosen_status in ("all", row.status)]
    if not filtered:
        st.info("No cases match the selected filter.")
        return

    overview = [
        {
            "case_key": r.case_key,
            "status": r.status,
            "scores": len(r.scores),
            "reviews": len(r.reviews),
        }
        for r in filtered
    ]
    st.dataframe(pd.DataFrame(overview), use_container_width=True)
    row_map: dict[str, ExportResultRow] = {r.case_key: r for r in filtered}
    selected_key = st.selectbox("Inspect Case", list(row_map.keys()))
    detail = row_map[selected_key]

    left, right = st.columns([1, 1])
    with left:
        st.markdown("**Prompt**")
        st.write(detail.prompt)
        case_dto = cases_by_key.get(detail.case_key)
        if case_dto is not None:
            for asset in case_dto.assets:
                img_bytes = client.fetch_asset_bytes(asset.uri)
                st.image(img_bytes, caption=asset.alt_description, use_container_width=True)
    with right:
        st.markdown("**Model Response**")
        st.code(detail.response or "(empty)", language="text")
        if detail.scores:
            st.markdown("**Scores**")
            st.dataframe(
                pd.DataFrame([s.model_dump() for s in detail.scores]),
                use_container_width=True,
            )
        if detail.reviews:
            st.markdown("**Human Reviews**")
            st.dataframe(
                pd.DataFrame([rev.model_dump() for rev in detail.reviews]),
                use_container_width=True,
            )


def main() -> None:
    """Render the Streamlit Run Explorer dashboard."""
    st.set_page_config(page_title="Run Explorer", layout="wide")
    st.title("Run Explorer")
    client = WorkbenchApiClient()

    try:
        runs = client.list_runs(limit=50).items
        if not runs:
            st.info("No runs executed yet.")
            return
        configs = {c.id: c for c in client.list_model_configs()}
        run_labels = {
            (
                f"{configs[r.model_config_id].name if r.model_config_id in configs else r.model_config_id}"  # noqa: E501
                f" [{r.status.value}] ({str(r.id)[:8]})"
            ): r
            for r in runs
        }
        selected = st.sidebar.selectbox("Select Run", list(run_labels.keys()))
        run = run_labels[selected]
        export = client.export_run_json(run.id)
        cases = client.list_benchmark_cases(run.benchmark_version_id, limit=200).items
        cases_by_key = {c.case_key: c for c in cases}

        _render_top_metrics(run, export)
        d1, d2 = st.columns(2)
        d1.download_button(
            "Download Run JSON",
            data=client.export_run_raw(run.id, ExportFormat.JSON),
            file_name=f"run-{run.id}.json",
            mime="application/json",
        )
        d2.download_button(
            "Download Run CSV",
            data=client.export_run_raw(run.id, ExportFormat.CSV),
            file_name=f"run-{run.id}.csv",
            mime="text/csv",
        )

        _render_pass_rates(export)
        _render_case_drilldown(client, export, cases_by_key)
    except httpx.HTTPError as exc:
        st.error(f"API request failed: {exc}")


if __name__ == "__main__":
    main()
