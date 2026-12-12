import json
from contextlib import nullcontext
from datetime import UTC, datetime
from threading import BoundedSemaphore
from typing import get_args
from uuid import uuid4

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt
from pydantic import Field, ValidationError

from .analysis import MIN_USEFUL, analyze
from .config import Settings
from .manifest import RunManifest, build_manifest
from .prompts import INTAKE, TOOL_SELECTION, VARIANTS
from .relevance import normalize, screen_postings
from .schemas import (
    CHECKPOINT_SCHEMA_TYPES,
    ClarificationQuestion,
    ClarificationResult,
    Country,
    HiringRequest,
    MarketBrief,
    RunWarning,
    Schema,
    SearchArgs,
    SearchPlan,
    Text,
)
from .semantic import BatchAssessment, PostingAssessment, assess_batch, make_batches
from .state import ScoutState
from .tools import Adzuna, Budget

QUESTIONS = {
    "role": "What specific job title or role should the search target?",
    "geography": "Which city or region and country should I search? You can also specify one whole country.",
}
MAX_CLARIFICATIONS = 2
WINDOWS = (30, 60, 90)


class TitleVariants(Schema):
    titles: list[Text] = Field(max_length=7)


def messages(prompt, payload):
    return [SystemMessage(content=prompt), HumanMessage(content=json.dumps(payload))]


def invoke_twice(operation):
    for attempt in range(2):
        try:
            return operation()
        except Exception:
            if attempt:
                raise
    raise AssertionError("Unreachable")


def event(state, stage, **details):
    return {"sequence": len(state.get("events", [])) + 1, "stage": stage, **details}


def warning(code, message):
    return RunWarning(code=code, message=message)


def build_graph(
    model,
    jobs: Adzuna,
    settings: Settings,
    checkpointer=None,
    clock=lambda: datetime.now(UTC),
    store=None,
):
    intake_model = model.with_structured_output(HiringRequest)
    variant_model = model.with_structured_output(TitleVariants)
    posting_model = model.with_structured_output(BatchAssessment)
    worker_slots = BoundedSemaphore(settings.analysis_concurrency)

    def initialize(state: ScoutState):
        return {
            "run_id": state.get("run_id") or str(uuid4()),
            "events": [event(state, "started")],
        }

    def intake(state: ScoutState):
        history = state.get("clarification_history", [])
        try:
            parsed = invoke_twice(
                lambda: HiringRequest.model_validate(
                    intake_model.invoke(
                        messages(
                            INTAKE,
                            {
                                "request": state["original_request"],
                                "clarifications": [
                                    turn.model_dump() for turn in history
                                ],
                            },
                        )
                    )
                )
            )
        except Exception:  # noqa: BLE001 - Provider request metadata is private.
            return {
                "parsed_request": HiringRequest(),
                "missing": list(QUESTIONS),
                "errors": [
                    warning(
                        "intake_failed", "Gemini could not parse the hiring request."
                    )
                ],
            }
        if parsed.country:
            parsed.country = parsed.country.strip().lower()
        if history and (previous := state.get("parsed_request")):
            conflict = (
                previous.role
                and parsed.role
                and normalize(previous.role) != normalize(parsed.role)
            ) or (
                previous.seniority != "any"
                and parsed.seniority not in ("any", previous.seniority)
            )
            if "geography" not in state["missing"]:
                conflict = (
                    conflict
                    or (parsed.country and parsed.country != previous.country)
                    or (
                        parsed.location
                        and normalize(parsed.location)
                        != normalize(previous.location or "")
                    )
                )
                parsed.country, parsed.location, parsed.nationwide = (
                    previous.country,
                    previous.location,
                    previous.nationwide,
                )
            if conflict:
                return {
                    "warnings": [
                        warning(
                            "contradictory_clarification",
                            "The answer conflicted with the established hiring scope.",
                        )
                    ],
                    "events": [event(state, "clarification_conflict")],
                }
            parsed.role = previous.role or parsed.role
            if previous.seniority != "any":
                parsed.seniority = previous.seniority
            parsed.max_days_old = previous.max_days_old or parsed.max_days_old
        missing = []
        if not parsed.role:
            missing.append("role")
        if parsed.country not in get_args(Country) or parsed.nationwide == bool(
            parsed.location
        ):
            missing.append("geography")
        return {
            "parsed_request": parsed,
            "missing": missing,
            "events": [event(state, "intake", missing=missing)],
        }

    def after_intake(state: ScoutState):
        if not state["missing"]:
            return "plan"
        if len(
            state.get("clarification_history", [])
        ) < MAX_CLARIFICATIONS and not state.get("errors"):
            return "clarify"
        return "analyze"

    def clarify(state: ScoutState):
        questions = [
            ClarificationQuestion(field=key, question=QUESTIONS[key])
            for key in state["missing"]
        ]
        answer = interrupt(
            {"type": "clarification", "questions": [q.model_dump() for q in questions]}
        )
        if isinstance(answer, dict) and answer.get("action") == "cancel":
            return {"cancelled": True, "events": [event(state, "cancelled")]}
        return {
            "clarification_history": [
                ClarificationResult(
                    questions=questions,
                    answer=answer.strip() if isinstance(answer, str) else "",
                )
            ],
            "events": [event(state, "clarification_received")],
        }

    def plan(state: ScoutState):
        request = state["parsed_request"]
        retries = state.get("search_retries", 0)
        previous = state.get("search_plan")
        titles = list(previous.title_variants) if previous else [request.role]
        warnings = []
        if len(titles) < 8 and retries <= 1:
            try:
                variants = invoke_twice(
                    lambda: TitleVariants.model_validate(
                        variant_model.invoke(
                            messages(
                                VARIANTS,
                                {
                                    "role": request.role,
                                    "existing_titles": titles,
                                    "max_new": 4 if not retries else 3,
                                },
                            )
                        )
                    )
                )
                known = {normalize(title) for title in titles}
                for title in variants.titles[: 4 if not retries else 3]:
                    if (name := normalize(title)) and name not in known:
                        titles.append(title)
                        known.add(name)
            except Exception:  # noqa: BLE001 - Provider request metadata is private.
                warnings.append(
                    warning(
                        "title_variants_failed",
                        "Gemini could not generate title variants.",
                    )
                )
        search_plan = SearchPlan(
            title_variants=titles[:8],
            country=request.country,
            location=request.location,
            seniority=request.seniority,
            max_days_old=request.max_days_old or WINDOWS[retries],
            target=previous.target if previous else settings.target,
        )
        return {
            "search_plan": search_plan,
            "warnings": warnings,
            "approved": False,
            "approval_attempts": 0,
            "approval_status": "",
            "events": [event(state, "plan_ready", round=retries)],
        }

    def approve_plan(state: ScoutState):
        current = state["search_plan"]
        response = interrupt(
            {
                "type": "search_plan",
                "plan": current.model_dump(mode="json"),
                "error": state["approval_status"],
            }
        )
        action = response.get("action") if isinstance(response, dict) else response
        if action == "cancel":
            return {"cancelled": True, "events": [event(state, "cancelled")]}
        try:
            if action == "approve":
                updated = current
            elif (
                action == "edit"
                and isinstance(response, dict)
                and isinstance(response.get("changes"), dict)
            ):
                changes = response["changes"]
                if changes.keys() - {"title_variants", "max_days_old", "target"}:
                    raise ValueError
                updated = SearchPlan.model_validate({**current.model_dump(), **changes})
                explicit_age = state["parsed_request"].max_days_old
                if updated.title_variants[0] != current.title_variants[0] or (
                    explicit_age and updated.max_days_old > explicit_age
                ):
                    raise ValueError
            else:
                raise ValueError
        except ValueError:
            attempts = state["approval_attempts"] + 1
            return {
                "approval_attempts": attempts,
                "approval_status": "Invalid action or plan scope.",
                "cancelled": attempts >= 3,
                "events": [event(state, "invalid_plan_action")],
            }
        return {
            "search_plan": updated,
            "approved": True,
            "approval_status": "",
            "events": [event(state, "plan_approved", edited=action == "edit")],
        }

    def execute_jobs(state: ScoutState):
        search_plan = state["search_plan"]
        # MessagePack reconstructs nested tuples as lists after an interrupt.
        previous = {tuple(page) for page in state.get("queried_pages", [])}
        budget = Budget(state.get("http_remaining", settings.http_budget))
        postings, warnings, errors, traces = [], [], [], []
        blocked = False
        context = (
            nullcontext(jobs.transport)
            if jobs.transport is not None
            else httpx.HTTPTransport(retries=0)
        )
        with context as transport:
            tool = jobs.bindable_tool(search_plan, transport, budget, previous)

            def select():
                response = model.bind_tools([tool], tool_choice=tool.name).invoke(
                    messages(
                        TOOL_SELECTION,
                        {
                            "plan": search_plan.model_dump(),
                            "attempted_pages": sorted(previous),
                            "remaining_http_attempts": budget.remaining,
                            "relevant_so_far": len(state.get("relevant", [])),
                        },
                    )
                )
                calls = response.tool_calls
                for call in calls[:6]:
                    if call["name"] == tool.name:
                        try:
                            SearchArgs.model_validate(call["args"])
                        except ValidationError:
                            continue
                        return calls
                raise ValueError("No usable tool call.")

            try:
                calls = invoke_twice(select)
            except Exception:  # noqa: BLE001 - Provider request metadata is private.
                calls = []
                errors.append(
                    warning(
                        "tool_selection_failed",
                        "Gemini could not select an Adzuna tool call.",
                    )
                )
            if len(calls) > 6:
                warnings.append(
                    warning(
                        "tool_call_limit", "Used at most six tool calls in this round."
                    )
                )
            for call in calls[:6]:
                if call["name"] != tool.name:
                    warnings.append(
                        warning("unrecognized_tool", "Ignored an unknown tool call.")
                    )
                    continue
                try:
                    args = SearchArgs.model_validate(call["args"])
                except ValidationError:
                    warnings.append(
                        warning(
                            "invalid_tool_args",
                            "Ignored invalid Adzuna tool arguments.",
                        )
                    )
                    continue
                result = tool.invoke(args.model_dump())
                traces.append(
                    {
                        "name": tool.name,
                        "args": args.model_dump(mode="json"),
                        "round": state.get("search_retries", 0),
                        "outcomes": [w.code for w in result.warnings],
                    }
                )
                postings.extend(result.postings)
                for item in result.warnings:
                    (errors if item.code.startswith("adzuna_") else warnings).append(
                        item
                    )
                blocked = any(
                    w.code == "adzuna_rate_limit" or w.status in {401, 403, 410}
                    for w in result.warnings
                )
                if blocked or budget.remaining <= 0:
                    break
        if budget.remaining <= 0 and not any(w.code == "http_budget" for w in warnings):
            warnings.append(
                warning("http_budget", "The run reached its Adzuna HTTP request limit.")
            )
        return {
            "retrieved": postings,
            "warnings": warnings,
            "errors": errors,
            "tool_calls": traces,
            "http_remaining": budget.remaining,
            "queried_pages": sorted(previous),
            "search_blocked": blocked,
            "http_attempts": budget.attempts,
            "search_history": [
                {
                    "round": state.get("search_retries", 0),
                    "plan": search_plan.model_dump(mode="json"),
                    "retrieved_rows": len(postings),
                    "http_attempts": len(budget.attempts),
                }
            ],
            "events": [
                event(
                    state,
                    "search_round_completed",
                    rows=len(postings),
                    attempts=len(budget.attempts),
                )
            ],
        }

    def relevance(state: ScoutState):
        now = clock()
        candidates, exclusions = screen_postings(
            state["retrieved"], state["search_plan"], now
        )
        return {
            "candidates": candidates,
            "exclusions": exclusions,
            "sample_as_of": now.isoformat(),
        }

    def dispatch_batches(state: ScoutState):
        completed = {
            item["provider_id"]
            for b in state.get("batches", [])
            for item in b["decisions"]
        }
        pending = [p for p in state["candidates"] if p.provider_id not in completed]
        remaining = settings.analysis_requests - sum(
            b["requests"] for b in state.get("batches", [])
        )
        sends = []
        for batch in make_batches(
            pending,
            state["original_request"],
            state["search_plan"],
            settings.batch_size,
            settings.text_budget,
        ):
            if remaining <= 0:
                break
            reserved = min(2, remaining)
            sends.append(
                Send("assess_postings", {"payload": batch, "attempts": reserved})
            )
            remaining -= reserved
        return sends or "merge_assessments"

    def assess_postings(task: dict):
        with worker_slots:
            batch = assess_batch(posting_model, task["payload"], task["attempts"])
        return {"batches": [batch]}

    def merge_assessments(state: ScoutState):
        completed = {
            d["provider_id"]: d
            for b in state.get("batches", [])
            for d in b["decisions"]
        }
        decisions = [
            completed.get(
                p.provider_id,
                {
                    "provider_id": p.provider_id,
                    "category": "uncertain",
                    "reason": "analysis_budget",
                    "skills": [],
                },
            )
            for p in state["candidates"]
        ]
        relevant = [
            p
            for p, d in zip(state["candidates"], decisions, strict=True)
            if d["category"] == "direct"
        ]
        return {
            "decisions": decisions,
            "relevant": relevant,
            "events": [
                event(
                    state,
                    "assessments_merged",
                    scoped=len(decisions),
                    direct=len(relevant),
                )
            ],
        }

    def after_relevance(state: ScoutState):
        requests = sum(batch["requests"] for batch in state.get("batches", []))
        if requests < settings.analysis_requests and any(
            decision["reason"] == "analysis_budget" for decision in state["decisions"]
        ):
            return "relevance"
        if (
            len(state["relevant"]) < state["search_plan"].target
            and state.get("search_retries", 0) < len(WINDOWS) - 1
            and state["http_remaining"] > 0
            and not state["search_blocked"]
        ):
            return "broaden"
        return "analyze"

    def broaden(state: ScoutState):
        return {
            "search_retries": state.get("search_retries", 0) + 1,
            "events": [event(state, "search_broadened")],
        }

    def analysis_node(state: ScoutState):
        as_of = state.get("sample_as_of") or clock().isoformat()
        analysis, salaries = analyze(
            len(state.get("retrieved", [])),
            state.get("relevant", []),
            state.get("search_plan"),
            state["parsed_request"].role,
            datetime.fromisoformat(as_of),
            state.get("decisions", []),
            settings,
        )
        return {
            "analysis": analysis,
            "salary_decisions": salaries,
            "sample_as_of": as_of,
        }

    def cancel_run(state: ScoutState):
        return {"manifest": build_manifest(state, settings).model_dump(mode="json")}

    def report(state: ScoutState):
        analysis = state["analysis"]
        request = state["parsed_request"]
        search_plan = state.get("search_plan")
        warnings = [*state.get("warnings", []), *state.get("errors", [])]
        assumptions = []
        requests = sum(b["requests"] for b in state.get("batches", []))
        failed = sum(b["status"] == "failed" for b in state.get("batches", []))
        decisions = state.get("decisions", [])
        classified = sum(
            d["reason"] not in {"analysis_budget", "batch_failed"} for d in decisions
        )
        notes = [
            f"Search broadening rounds: {state.get('search_retries', 0)}.",
            f"Adzuna HTTP attempts: {len(state.get('http_attempts', []))} of {settings.http_budget}.",
            f"Posting-analysis requests: {requests} of {settings.analysis_requests}. Failed batches: {failed}.",
            f"Semantic coverage: {classified} of {len(decisions)} in-scope unique postings.",
            "Retrieved counts include repeat rows. Relevant counts describe the observed sample only.",
            "Employer names are as listed and may identify agencies.",
            (
                "Offline demonstration. All vacancy and compensation data are synthetic."
                if state.get("synthetic")
                else "Source of salary and vacancy data: The Adzuna API (https://www.adzuna.co.uk/)."
            ),
        ]
        if state["missing"]:
            warnings.append(
                warning(
                    "unresolved_requirements",
                    "Search skipped because requirements remain unresolved: "
                    + ", ".join(state["missing"]),
                )
            )
        if analysis.relevant_count < MIN_USEFUL:
            warnings.append(
                warning(
                    "small_sample",
                    "Fewer than 30 directly relevant ads were available.",
                )
            )
        if search_plan and analysis.relevant_count < search_plan.target:
            warnings.append(
                warning(
                    "below_target",
                    "The relevant sample fell below the configured target.",
                )
            )
        if failed:
            warnings.append(
                warning(
                    "failed_analysis_batches",
                    "Some posting batches could not be classified.",
                )
            )
        if any(d["reason"] == "analysis_budget" for d in state.get("decisions", [])):
            warnings.append(
                warning(
                    "posting_analysis_budget",
                    "Some postings exceeded the analysis request budget.",
                )
            )
        if analysis.compensation is None:
            warnings.append(
                warning(
                    "limited_compensation",
                    "Annual compensation requires at least three eligible non-predicted observations.",
                )
            )
        if search_plan and request.max_days_old is None:
            assumptions.append(
                f"The final search window was {search_plan.max_days_old} days."
            )
        brief = MarketBrief(
            **analysis.model_dump(),
            synthetic=state.get("synthetic", False),
            request=request,
            search_plan=search_plan,
            clarification_history=state.get("clarification_history", []),
            assumptions=assumptions,
            notes=notes,
            warnings=warnings,
        )
        return {
            "final_brief": brief,
            "manifest": build_manifest(state, settings, brief).model_dump(mode="json"),
            "events": [event(state, "completed", retained=brief.relevant_count)],
        }

    graph = StateGraph(ScoutState)
    for node in (
        initialize,
        intake,
        clarify,
        plan,
        approve_plan,
        execute_jobs,
        relevance,
        assess_postings,
        merge_assessments,
        broaden,
        analysis_node,
        report,
        cancel_run,
    ):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "intake")
    graph.add_conditional_edges(
        "intake",
        after_intake,
        {"plan": "plan", "clarify": "clarify", "analyze": "analysis_node"},
    )
    graph.add_conditional_edges(
        "clarify",
        lambda s: "cancel_run" if s.get("cancelled") else "intake",
        ["cancel_run", "intake"],
    )
    graph.add_conditional_edges(
        "plan",
        lambda s: "approve_plan" if s.get("require_approval") else "execute_jobs",
        ["approve_plan", "execute_jobs"],
    )
    graph.add_conditional_edges(
        "approve_plan",
        lambda s: (
            "cancel_run"
            if s.get("cancelled")
            else "execute_jobs"
            if s.get("approved")
            else "approve_plan"
        ),
        ["cancel_run", "execute_jobs", "approve_plan"],
    )
    graph.add_edge("execute_jobs", "relevance")
    graph.add_conditional_edges(
        "relevance", dispatch_batches, ["assess_postings", "merge_assessments"]
    )
    graph.add_edge("assess_postings", "merge_assessments")
    graph.add_conditional_edges(
        "merge_assessments",
        after_relevance,
        {"broaden": "broaden", "analyze": "analysis_node", "relevance": "relevance"},
    )
    graph.add_edge("broaden", "plan")
    graph.add_edge("analysis_node", "report")
    graph.add_edge("report", END)
    graph.add_edge("cancel_run", END)
    if checkpointer is None:
        checkpointer = InMemorySaver(
            serde=JsonPlusSerializer(
                allowed_msgpack_modules=(
                    *CHECKPOINT_SCHEMA_TYPES,
                    TitleVariants,
                    BatchAssessment,
                    PostingAssessment,
                    RunManifest,
                ),
            )
        )
    return graph.compile(checkpointer=checkpointer, store=store)
