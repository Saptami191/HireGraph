from operator import add
from typing import Annotated, TypedDict

from .schemas import (
    ClarificationResult,
    HiringRequest,
    JobPosting,
    MarketAnalysis,
    MarketBrief,
    Requirement,
    RunWarning,
    SearchPlan,
)


class ScoutState(TypedDict, total=False):
    original_request: str
    parsed_request: HiringRequest
    missing: list[Requirement]
    clarification_history: Annotated[list[ClarificationResult], add]
    search_plan: SearchPlan
    retrieved: Annotated[list[JobPosting], add]
    relevant: list[JobPosting]
    search_retries: int
    http_remaining: int
    errors: Annotated[list[RunWarning], add]
    warnings: Annotated[list[RunWarning], add]
    analysis: MarketAnalysis
    final_brief: MarketBrief

    queried_pages: list[tuple[str, int, int]]
    search_blocked: bool
    run_id: str
    require_approval: bool
    synthetic: bool
    cancelled: bool
    approval_attempts: int
    approval_status: str
    approved: bool
    sample_as_of: str
    candidates: list[JobPosting]
    exclusions: list[tuple[str, str]]
    batches: Annotated[list[dict], add]
    decisions: list[dict]
    tool_calls: Annotated[list[dict], add]
    http_attempts: Annotated[list[dict], add]
    search_history: Annotated[list[dict], add]
    events: Annotated[list[dict], add]
    salary_decisions: list[dict]
    manifest: dict
