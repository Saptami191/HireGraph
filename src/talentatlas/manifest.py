"""Derived run evidence suitable for local export under the provider agreement."""

from collections import Counter
from datetime import datetime
from uuid import uuid4

from .salary import FACTORS
from .schemas import (
    ClarificationResult,
    Evidence,
    RunWarning,
    SalaryDecision,
    Schema,
    SearchPlan,
)

METHODOLOGY = {
    "provider": "The Adzuna API",
    "source": "https://developer.adzuna.com/docs/search",
    "retrieved": "Validated normalized rows, including repeats across requests. HTTP provider_rows includes malformed rows.",
    "relevance": "Date, geography and seniority screening, then ID and normalized title/employer/location deduplication and structured role assessment. Only direct roles contribute to the primary sample.",
    "skills": "Model-selected terms checked against bounded titles/snippets, canonicalized, and counted once per direct posting. The evidence records only short matched terms.",
    "salary": "Within-market comparable annual midpoints from complete non-predicted, non-contract bounds with supported periods. Periods must be provider-declared or explicitly tied to matching bounds in the ad text. Inclusive linear-interpolated quartiles on posting midpoints. At least three eligible records. No currency or outlier adjustment.",
    "salary_annualization": FACTORS,
    "recent": "Direct postings at or after as_of minus 30 days. All timestamps are compared in UTC.",
    "employers": "Normalized listing employer names. Reports show the top eight, with ties ordered by display name.",
    "outlook": "Heuristic from recent posting volume. Candidate supply is unobserved.",
    "retention": "The manifest exports no full descriptions, raw responses, credential-bearing URLs or provider headers. Exact model decisions and text matching cannot be replayed without the original permitted input.",
}


class RunManifest(Schema):
    schema_version: int = 1
    synthetic: bool = False
    run_id: str
    original_request: str
    as_of: datetime | None
    status: str
    clarification_history: list[ClarificationResult]
    final_search_plan: SearchPlan | None
    search_history: list[dict]
    tool_calls: list[dict]
    http_attempts: list[dict]
    http_budget: int
    retrieved_count: int
    retained_count: int
    retrieved_by_id: dict[str, int]
    retained_ids: list[str]
    postings: list[Evidence]
    scope_exclusions: list[tuple[str, str]]
    relevance_decisions: list[dict]
    salary_decisions: list[SalaryDecision]
    analysis_coverage: dict
    methodology: dict
    warnings: list[RunWarning]


def build_manifest(state, settings, brief=None):
    retrieved = state.get("retrieved", [])
    sources = {}
    for posting in retrieved:
        sources.setdefault(posting.provider_id, posting)
    # Scope may choose a later copy of a provider record.
    for posting in [*state.get("candidates", []), *state.get("relevant", [])]:
        sources[posting.provider_id] = posting
    batches = state.get("batches", [])
    decisions = state.get("decisions", [])
    counts = Counter(d["category"] for d in decisions)
    coverage = {
        "scoped_unique_postings": len(state.get("candidates", [])),
        "classified_current": sum(
            d["reason"] not in {"batch_failed", "analysis_budget"} for d in decisions
        ),
        "current_decisions_by_category": dict(sorted(counts.items())),
        "successful_batches": sum(b["status"] == "ok" for b in batches),
        "failed_batches": sum(b["status"] == "failed" for b in batches),
        "analysis_requests": sum(b["requests"] for b in batches),
        "analysis_request_budget": settings.analysis_requests,
        "successful_batch_postings": sum(
            b["posting_count"] for b in batches if b["status"] == "ok"
        ),
        "unanalyzed_current": sum(
            d["reason"] in {"batch_failed", "analysis_budget"} for d in decisions
        ),
    }
    return RunManifest(
        run_id=state.get("run_id") or str(uuid4()),
        original_request=state["original_request"],
        synthetic=state.get("synthetic", False),
        as_of=state.get("sample_as_of"),
        status="cancelled" if state.get("cancelled") else "completed",
        clarification_history=state.get("clarification_history", []),
        final_search_plan=state.get("search_plan"),
        search_history=state.get("search_history", []),
        tool_calls=state.get("tool_calls", []),
        http_attempts=state.get("http_attempts", []),
        http_budget=settings.http_budget,
        retrieved_count=len(retrieved),
        retrieved_by_id=dict(sorted(Counter(p.provider_id for p in retrieved).items())),
        retained_count=len(state.get("relevant", [])),
        retained_ids=[p.provider_id for p in state.get("relevant", [])],
        postings=[
            Evidence.model_validate(p.model_dump(include=set(Evidence.model_fields)))
            for _, p in sorted(sources.items())
        ],
        scope_exclusions=state.get("exclusions", []),
        relevance_decisions=decisions,
        salary_decisions=state.get("salary_decisions", []),
        analysis_coverage=coverage,
        methodology={
            **METHODOLOGY,
            **(
                {"provider": "Synthetic demonstration fixtures", "source": None}
                if state.get("synthetic")
                else {}
            ),
            "salary_recommendation_thresholds": {
                "eligible_observations": settings.recommendation_min_sample,
                "eligible_share_of_direct_sample": settings.recommendation_min_coverage,
                "maximum_unresolved_quality_issue_share": settings.recommendation_max_quality_issues,
            },
        },
        warnings=brief.warnings if brief else [],
    )
