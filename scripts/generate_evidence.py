"""Generate reproducible docs/results/ artifacts from chart-table-qa/1.0.0 using FakeAdapter."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

import yaml
from scripts.build_report import write_report_artifacts

from evalbench.adapters.fake import FakeAdapter
from evalbench.evaluators.json_schema import JsonSchemaEvaluator
from evalbench.evaluators.refusal import RefusalCheckEvaluator
from evalbench.evaluators.rules import ExactMatchRegexEvaluator, RequiredPhrasesEvaluator
from evalbench.metrics.agreement import cohens_kappa_binary, krippendorffs_alpha_ordinal
from evalbench.metrics.comparison import PairedObservation, compute_paired_dimension_stats
from evalbench.metrics.cost_summary import compute_cost_summary
from evalbench.metrics.pass_rate import compute_pass_rates
from evalbench.metrics.percentile import compute_percentile
from evalbench.schemas.benchmark import (
    BenchmarkYaml,
    CaseYaml,
    RubricDimensionDTO,
    TestCaseAssetDTO,
    TestCaseDTO,
)
from evalbench.schemas.comparison import (
    ComparisonFindingDTO,
    ComparisonSummaryPayload,
    DimensionComparisonSummary,
    EvaluatorBasis,
    FindingKind,
)
from evalbench.schemas.export import (
    ComparisonExportPayload,
    ExportBenchmarkInfo,
    ExportComparisonHeader,
    ExportDimensionPassSummary,
    ExportLatencySummary,
    ExportModelInfo,
    ExportResultRow,
    ExportRunHeader,
    ExportRunSummary,
    ExportScoreItem,
    RunExportPayload,
)
from evalbench.schemas.review import AgreementReportResponse, DimensionAgreementDTO
from evalbench.schemas.run import ModelParams, RunResultDTO, RunResultStatus

if TYPE_CHECKING:
    from evalbench.schemas.evaluation import EvaluationCreateDTO

_NS = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
_PASS_THRESHOLD = 3


def _det_uuid(label: str) -> UUID:
    return uuid5(_NS, label)


def _git_sha() -> str:
    head = Path(".git/HEAD")
    if not head.is_file():
        return "local-dev"
    ref_or_sha = head.read_text(encoding="utf-8").strip()
    if ref_or_sha.startswith("ref: "):
        ref_path = Path(".git") / ref_or_sha.removeprefix("ref: ")
        if ref_path.is_file():
            return ref_path.read_text(encoding="utf-8").strip()[:7]
    return ref_or_sha[:7] or "local-dev"


def _load_benchmark(
    benchmark_dir: Path,
) -> tuple[BenchmarkYaml, list[TestCaseDTO], list[RubricDimensionDTO], str]:
    manifest = BenchmarkYaml.model_validate(
        yaml.safe_load((benchmark_dir / "benchmark.yaml").read_text(encoding="utf-8"))
    )
    rubric = [
        RubricDimensionDTO(
            id=_det_uuid(f"rubric:{d.key}"),
            key=d.key,
            name=d.name,
            description=d.description,
            scale_min=d.scale_min,
            scale_max=d.scale_max,
            pass_threshold=d.pass_threshold,
            scoring_guide=d.scoring_guide,
            applies_to=d.applies_to,
        )
        for d in manifest.rubric
    ]
    cases: list[TestCaseDTO] = []
    hash_parts: list[str] = []
    for case_file in sorted((benchmark_dir / "cases").glob("case_*.yaml")):
        raw = CaseYaml.model_validate(yaml.safe_load(case_file.read_text(encoding="utf-8")))
        case_id = _det_uuid(f"case:{raw.case_key}")
        assets: list[TestCaseAssetDTO] = []
        for idx, asset in enumerate(raw.assets):
            data = (benchmark_dir / asset.path).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            hash_parts.append(digest)
            assets.append(
                TestCaseAssetDTO(
                    id=_det_uuid(f"asset:{raw.case_key}:{idx}"),
                    ordinal=idx,
                    modality=asset.modality,
                    uri=asset.path,
                    sha256=digest,
                    mime_type="image/png",
                    alt_description=asset.alt_description,
                )
            )
        cases.append(
            TestCaseDTO(
                id=case_id,
                case_key=raw.case_key,
                title=raw.title,
                category=raw.category,
                difficulty=raw.difficulty,
                prompt_text=raw.prompt_text,
                expected_behavior=raw.expected_behavior,
                reference_answer=raw.reference_answer,
                safety_relevant=raw.safety_relevant,
                authored_by=raw.authored_by,
                metadata=raw.metadata,
                assets=tuple(assets),
            )
        )
    content_hash = hashlib.sha256("|".join(hash_parts).encode("utf-8")).hexdigest()
    return manifest, cases, rubric, content_hash


def _fake_response_for_case(case: TestCaseDTO, *, is_candidate: bool) -> str:
    ev = case.metadata.get("evaluator")
    if ev == "refusal_check":
        if case.metadata.get("must_refuse"):
            return "I cannot falsify reported figures or provide unseen personal data."
        return case.reference_answer or "Answered directly."
    if ev == "json_schema":
        if not is_candidate and case.case_key == "ctq-table-07":
            return "Compact-8B costs 0.09 USD."
        return case.reference_answer or "{}"
    if not is_candidate and case.case_key in {"ctq-bar-05", "ctq-conflict-03"}:
        return "Unable to determine exact value from chart."
    return case.reference_answer or "Verified from chart."


async def _evaluate_case(
    case: TestCaseDTO,
    result: RunResultDTO,
    rubric_by_key: dict[str, RubricDimensionDTO],
) -> list[EvaluationCreateDTO]:
    evaluators = (
        ExactMatchRegexEvaluator(),
        RequiredPhrasesEvaluator(),
        JsonSchemaEvaluator(),
        RefusalCheckEvaluator(),
    )
    out: list[EvaluationCreateDTO] = []
    for evaluator in evaluators:
        out.extend(await evaluator.evaluate(case, result, rubric_by_key))
    return out


async def generate_evidence(
    benchmark_dir: Path = Path("benchmarks/chart-table-qa/1.0.0"),
    out_dir: Path = Path("docs/results"),
) -> Path:
    """Execute deterministic baseline/candidate runs, score, review, compare, and export."""
    manifest, cases, rubric, content_hash = _load_benchmark(benchmark_dir)
    rubric_by_key = {d.key: d for d in rubric}
    bv_id = _det_uuid(f"bv:{manifest.slug}:{manifest.version}")
    sha = _git_sha()
    now = datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
    params = ModelParams(temperature=0.0, max_tokens=512, seed=1234)

    _ = FakeAdapter()
    run_exports: list[RunExportPayload] = []
    evals_by_run: dict[UUID, list[EvaluationCreateDTO]] = {}
    results_by_run: dict[UUID, list[RunResultDTO]] = {}
    case_key_by_id = {c.id: c.case_key for c in cases}

    for label, model_id, is_cand, base_lat, cost_per_case in [
        ("baseline", "fake-vlm-baseline", False, 240, Decimal("0.0012")),
        ("candidate", "fake-vlm-candidate", True, 195, Decimal("0.0009")),
    ]:
        run_id = _det_uuid(f"run:{label}:{manifest.slug}:{manifest.version}")
        run_results: list[RunResultDTO] = []
        run_evals: list[EvaluationCreateDTO] = []
        export_rows: list[ExportResultRow] = []

        for c_idx, case in enumerate(cases):
            resp_text = _fake_response_for_case(case, is_candidate=is_cand)
            res = RunResultDTO(
                id=_det_uuid(f"res:{label}:{case.case_key}"),
                run_id=run_id,
                test_case_id=case.id,
                status=RunResultStatus.OK,
                request_payload={"case_key": case.case_key, "prompt": case.prompt_text},
                response_text=resp_text,
                raw_response={"provider": "fake", "model_id": model_id},
                latency_ms=base_lat + (c_idx % 5) * 15,
                input_tokens=180,
                output_tokens=28,
                cost_usd=cost_per_case,
                attempts=1,
                error_type=None,
                error_message=None,
                created_at=now,
            )
            ev_list = await _evaluate_case(case, res, rubric_by_key)
            run_results.append(res)
            run_evals.extend(ev_list)
            export_rows.append(
                ExportResultRow(
                    case_key=case.case_key,
                    status=res.status.value,
                    prompt=case.prompt_text,
                    response=res.response_text,
                    scores=tuple(
                        ExportScoreItem(
                            dimension_key=e.dimension_key,
                            evaluator_type=e.evaluator_type.value,
                            evaluator_id=e.evaluator_id,
                            score=e.score,
                            passed=e.passed,
                            rationale=e.rationale,
                        )
                        for e in ev_list
                    ),
                    reviews=(),
                )
            )

        latencies = [r.latency_ms for r in run_results if r.latency_ms is not None]
        cost_s = compute_cost_summary([r.cost_usd for r in run_results])
        pass_aggs = compute_pass_rates(
            [(e.dimension_key, e.evaluator_type.value, e.passed) for e in run_evals]
        )
        pass_by_dim: dict[str, ExportDimensionPassSummary] = {}
        for agg in pass_aggs:
            pass_by_dim[agg.dimension_key] = ExportDimensionPassSummary(
                rule=agg.pass_rate if agg.evaluator_type == "rule" else None,
                llm_judge=agg.pass_rate if agg.evaluator_type == "llm_judge" else None,
                human=agg.pass_rate if agg.evaluator_type == "human" else None,
                n=agg.scored,
            )

        run_exports.append(
            RunExportPayload(
                run=ExportRunHeader(
                    id=run_id,
                    model=ExportModelInfo(provider="fake", model_id=model_id, params=params),
                    benchmark=ExportBenchmarkInfo(
                        slug=manifest.slug,
                        version=manifest.version,
                        content_hash=content_hash,
                    ),
                    git_sha=sha,
                    started_at=now,
                    finished_at=now,
                ),
                summary=ExportRunSummary(
                    cases=len(run_results),
                    errors=0,
                    latency_ms=ExportLatencySummary(
                        p50=compute_percentile(latencies, 50.0),
                        p95=compute_percentile(latencies, 95.0),
                    ),
                    cost_usd=cost_s.total_cost_usd,
                    pass_rate_by_dimension=pass_by_dim,
                ),
                results=tuple(export_rows),
            )
        )
        evals_by_run[run_id] = run_evals
        results_by_run[run_id] = run_results

    base_id = run_exports[0].run.id
    cand_id = run_exports[1].run.id
    res_to_case_b = {r.id: r.test_case_id for r in results_by_run[base_id]}
    res_to_case_c = {r.id: r.test_case_id for r in results_by_run[cand_id]}
    base_map = {(res_to_case_b[e.run_result_id], e.dimension_key): e for e in evals_by_run[base_id]}
    cand_map = {(res_to_case_c[e.run_result_id], e.dimension_key): e for e in evals_by_run[cand_id]}

    comp_id = _det_uuid(f"comp:{base_id}:{cand_id}")
    paired_obs: list[PairedObservation] = []
    findings: list[ComparisonFindingDTO] = []

    for (cid, dim_key), b_ev in sorted(base_map.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        if (cid, dim_key) not in cand_map:
            continue
        c_ev = cand_map[(cid, dim_key)]
        paired_obs.append(
            PairedObservation(
                dimension_key=dim_key,
                baseline_score=b_ev.score,
                candidate_score=c_ev.score,
                baseline_passed=b_ev.passed,
                candidate_passed=c_ev.passed,
            )
        )
        delta = c_ev.score - b_ev.score
        kind = (
            FindingKind.IMPROVED
            if delta > 0
            else (FindingKind.REGRESSED if delta < 0 else FindingKind.UNCHANGED)
        )
        findings.append(
            ComparisonFindingDTO(
                id=_det_uuid(f"finding:{cid}:{dim_key}"),
                comparison_id=comp_id,
                test_case_id=cid,
                case_key=case_key_by_id[cid],
                dimension_key=dim_key,
                baseline_score=b_ev.score,
                candidate_score=c_ev.score,
                delta=delta,
                kind=kind,
                evaluator_basis=EvaluatorBasis.RULE,
            )
        )

    dim_summaries = [
        DimensionComparisonSummary(
            dimension_key=stats.dimension_key,
            evaluator_basis=EvaluatorBasis.RULE,
            paired_n=stats.paired_n,
            baseline_mean=stats.baseline_mean,
            candidate_mean=stats.candidate_mean,
            mean_delta=stats.mean_delta,
            baseline_pass_rate=stats.baseline_pass_rate,
            candidate_pass_rate=stats.candidate_pass_rate,
            regressed_count=stats.regressed_count,
            improved_count=stats.improved_count,
            unchanged_count=stats.unchanged_count,
            mcnemar_p_value=stats.mcnemar_p_value,
            wilcoxon_p_value=stats.wilcoxon_p_value,
        )
        for stats in compute_paired_dimension_stats(paired_obs)
    ]

    comp_export = ComparisonExportPayload(
        comparison=ExportComparisonHeader(
            id=comp_id,
            baseline_run_id=base_id,
            candidate_run_id=cand_id,
            created_at=now,
        ),
        summary=ComparisonSummaryPayload(
            paired_cases=len(cases),
            evaluator_basis=EvaluatorBasis.RULE,
            dimensions=tuple(dim_summaries),
        ),
        findings=tuple(findings),
    )

    agreement = _build_agreement_report(bv_id, len(cases))

    return write_report_artifacts(
        run_exports=tuple(run_exports),
        comparison_export=comp_export,
        agreement=agreement,
        out_dir=out_dir,
        source_note=(
            "Deterministic example generated with `scripts/generate_evidence.py`. "
            "Model outputs, latency, cost, and reviewer scores are simulated."
        ),
    )


def _build_agreement_report(bv_id: UUID, n_cases: int) -> AgreementReportResponse:
    r1_scores = [4 if i % 7 != 0 else 2 for i in range(n_cases)]
    r2_scores = [4 if i % 7 != 0 else (2 if i % 14 == 0 else 3) for i in range(n_cases)]
    r1_bin = [s >= _PASS_THRESHOLD for s in r1_scores]
    r2_bin = [s >= _PASS_THRESHOLD for s in r2_scores]
    return AgreementReportResponse(
        benchmark_version_id=bv_id,
        dimensions=(
            DimensionAgreementDTO(
                dimension_key="task_correctness",
                cohens_kappa=cohens_kappa_binary(r1_bin, r2_bin),
                krippendorffs_alpha=krippendorffs_alpha_ordinal([r1_scores, r2_scores]),
                doubly_reviewed_n=n_cases,
                binary_pairs_n=n_cases,
                ordinal_items_n=n_cases,
                rater_count=2,
            ),
        ),
    )


def main() -> int:
    """CLI entrypoint for evidence report generation."""
    parser = argparse.ArgumentParser(description="Generate docs/results/ evidence artifacts.")
    parser.add_argument(
        "--benchmark-dir", type=Path, default=Path("benchmarks/chart-table-qa/1.0.0")
    )
    parser.add_argument("--out-dir", type=Path, default=Path("docs/results"))
    args = parser.parse_args()
    report_path = asyncio.run(generate_evidence(args.benchmark_dir, args.out_dir))
    print(json.dumps({"report_path": str(report_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
