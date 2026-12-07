"""Streamlit page for blind/prioritized human review submission."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import httpx
import streamlit as st
from ui.api_client import WorkbenchApiClient

from evalbench.schemas.review import (
    ReviewDimensionScoreInput,
    ReviewerDTO,
    ReviewQueueItemDTO,
    ReviewSeverity,
    ReviewSubmitRequest,
)

if TYPE_CHECKING:
    from uuid import UUID


def _select_reviewer(client: WorkbenchApiClient) -> ReviewerDTO | None:
    reviewers = client.list_reviewers()
    if not reviewers:
        st.info("No reviewers registered yet. Create one below to start reviewing.")
        with st.form("create_reviewer_form"):
            name = st.text_input("Display name")
            email = st.text_input("Email")
            if st.form_submit_button("Register Reviewer") and name.strip() and email.strip():
                created = client.create_reviewer(display_name=name.strip(), email=email.strip())
                st.success(f"Registered {created.display_name}")
                st.rerun()
        return None
    labels = {f"{r.display_name} ({r.email})": r for r in reviewers}
    chosen_label = st.sidebar.selectbox("Reviewer", list(labels.keys()))
    return labels[chosen_label]


def _render_review_form(
    client: WorkbenchApiClient,
    item: ReviewQueueItemDTO,
    reviewer_id: UUID,
    timer_key: str,
) -> None:
    tags = client.list_error_tags()
    tag_keys = [t.key for t in tags]
    with st.form(f"review_form_{item.run_result_id}"):
        scores: list[ReviewDimensionScoreInput] = []
        for dim in item.rubric:
            guide_text = " | ".join(f"{k}: {v}" for k, v in sorted(dim.scoring_guide.items()))
            st.caption(f"**{dim.name}** ({dim.key}) — {guide_text}")
            val = st.slider(
                dim.name,
                min_value=dim.scale_min,
                max_value=dim.scale_max,
                value=dim.pass_threshold,
                key=f"score_{item.run_result_id}_{dim.key}",
            )
            scores.append(ReviewDimensionScoreInput(dimension_key=dim.key, score=val))

        severity = st.selectbox("Severity", [s.value for s in ReviewSeverity], index=0)
        selected_tags = st.multiselect("Error Tags", tag_keys)
        rationale = st.text_area("Rationale (required)")

        if st.form_submit_button("Submit Review"):
            elapsed = max(1, int(time.monotonic() - float(st.session_state[timer_key])))
            req = ReviewSubmitRequest(
                run_result_id=item.run_result_id,
                reviewer_id=reviewer_id,
                blind=item.blind,
                scores=tuple(scores),
                severity=ReviewSeverity(severity),
                error_tags=tuple(selected_tags),
                rationale=rationale,
                time_spent_seconds=elapsed,
            )
            client.submit_review(req)
            st.session_state.pop(timer_key, None)
            st.success(f"Review saved ({elapsed}s).")
            st.rerun()


def _render_item(client: WorkbenchApiClient, item: ReviewQueueItemDTO, reviewer_id: UUID) -> None:
    timer_key = f"review_start_{item.run_result_id}"
    if timer_key not in st.session_state:
        st.session_state[timer_key] = time.monotonic()

    st.subheader(f"{item.case_key} — {item.title}")
    st.caption(
        f"Category: `{item.category}` · Priority: `{item.priority_reason}` · "
        f"Existing reviews: {item.existing_review_count} · Blind: {item.blind}"
    )
    if not item.blind and item.model_name:
        st.info(f"Model: `{item.model_name}` (`{item.provider}`)")

    col_left, col_right = st.columns([1, 1])
    with col_left:
        st.markdown("**Prompt**")
        st.write(item.prompt_text)
        for asset in item.assets:
            img_bytes = client.fetch_asset_bytes(asset.uri)
            st.image(img_bytes, caption=asset.alt_description, use_container_width=True)
        st.markdown("**Expected Behavior**")
        st.write(item.expected_behavior)

    with col_right:
        st.markdown("**Model Output**")
        st.code(item.response_text or "(empty)", language="text")
        _render_review_form(client, item, reviewer_id, timer_key)


def main() -> None:
    """Render the Streamlit Human Review Queue page."""
    st.set_page_config(page_title="Review Queue", layout="wide")
    st.title("Human Review Queue")
    client = WorkbenchApiClient()

    try:
        reviewer = _select_reviewer(client)
        if reviewer is None:
            return
        blind = st.sidebar.checkbox("Blind mode (hide model identity)", value=True)
        queue = client.get_review_queue(reviewer_id=reviewer.id, blind=blind, limit=20)
        if not queue:
            st.success("Queue empty — all available items have been reviewed.")
            return
        _render_item(client, queue[0], reviewer.id)
    except httpx.HTTPError as exc:
        st.error(f"API request failed: {exc}")


if __name__ == "__main__":
    main()
