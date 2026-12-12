"""Streamlit navigation and session-local ScoutService integration."""

import os
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv
from langgraph.store.memory import InMemoryStore
from streamlit.errors import StreamlitSecretNotFoundError

from ..cli import make_model
from ..config import Settings
from ..service import ScoutService
from ..tools import Adzuna
from . import dashboard, design
from .demo import DEFAULT_SETTINGS, SCENARIOS, make_demo_service

DEMO = "Offline demo"
LIVE = "Live research"
PAGES = (
    "Research",
    "Market overview",
    "Agent activity",
    "Evidence explorer",
    "Reports",
    "Preferences",
)
EXAMPLES = (
    "Data Analyst, London, UK.",
    "Engineer, Texas.",
    "Senior Python Developer, Bangalore, India.",
)
EVENTS = {
    "started": "Research started",
    "intake": "Hiring request reviewed",
    "clarification_received": "Clarification received",
    "clarification_conflict": "Conflicting answer flagged",
    "plan_ready": "Search plan prepared",
    "plan_approved": "Search plan approved",
    "invalid_plan_action": "Search plan edit rejected",
    "search_round_completed": "Jobs search round completed",
    "assessments_merged": "Parallel posting assessments merged",
    "search_broadened": "Search broadened",
    "completed": "Market brief completed",
    "cancelled": "Research cancelled",
}


@dataclass
class LocalRun:
    service: ScoutService
    request: str
    mode: str
    budget: int
    target: int


def configuration():
    load_dotenv()
    try:
        secrets = st.secrets.to_dict()
    except (FileNotFoundError, StreamlitSecretNotFoundError):
        secrets = {}
    configured = secrets.get(
        "TALENTATLAS_WEB_LIVE_ENABLED",
        os.getenv("TALENTATLAS_WEB_LIVE_ENABLED", "true"),
    )
    if str(configured).lower() in {"0", "false", "no", "off"}:
        return (
            None,
            "Live research is disabled on this deployment. Use the offline demo.",
        )
    try:
        return Settings.from_env(secrets), None
    except ValueError:
        return None, (
            "Live research needs valid server-side Gemini and Adzuna configuration. "
            "Check .env or Streamlit deployment secrets, or use the offline demo."
        )


def session():
    state = st.session_state
    if "runs" not in state:
        state.runs = {}
        state.preference_store = InMemoryStore()
        state.browser_id = str(uuid4())
        state.busy = False
        state.mode = DEMO
        state.request = ""
    if page := state.pop("next_page", None):
        state.page = page
    if selected := state.pop("next_run", None):
        state.selected_run = selected
    return state


def preference_service(state):
    if "preference_service" not in state:
        state.preference_service = make_demo_service(
            225, 1, SCENARIOS[0], state.preference_store
        )
    return state.preference_service


def sidebar(state, config_error):
    with st.sidebar:
        design.brand()
        st.radio(
            "Workspace navigation", PAGES, key="page", label_visibility="collapsed"
        )
        st.divider()
        st.radio("Research mode", [DEMO, LIVE], key="mode")
        if state.mode == DEMO:
            st.selectbox("Demo scenario", SCENARIOS, key="demo_scenario")
        st.caption(
            "Synthetic fixtures · no provider quota"
            if state.mode == DEMO
            else "Gemini analysis · Adzuna postings"
        )
        if config_error and state.mode == LIVE:
            st.caption("Live configuration unavailable")
        if state.runs:
            st.divider()
            labels = {
                run_id: f"{run.request[:36]} · {'Demo' if run.mode == DEMO else 'Live'} · {run_id[:6]}"
                for run_id, run in state.runs.items()
            }
            st.selectbox(
                "Session runs",
                list(reversed(labels)),
                key="selected_run",
                format_func=labels.__getitem__,
            )
        st.caption("Runs and preferences are available for this browser session.")


def new_run(state, settings, target, budget, require_approval):
    if state.busy:
        return
    request = state.request.strip()
    if not request:
        st.error("Enter a role and hiring location to begin.")
        return
    state.busy = True
    try:
        with st.spinner(
            "The scout is processing your request. Recorded stages will appear in Agent activity."
        ):
            if state.mode == DEMO:
                service = make_demo_service(
                    target, budget, state.demo_scenario, state.preference_store
                )
            else:
                options = replace(settings, target=target, http_budget=budget)
                service = ScoutService(
                    make_model(options),
                    Adzuna(options),
                    options,
                    store=state.preference_store,
                )
            run_id = service.start(
                request,
                require_plan_approval=require_approval,
                user_id=state.browser_id,
            )
            status = service.get_status(run_id)
        state.runs[run_id] = LocalRun(service, request, state.mode, budget, target)
        state.next_run = run_id
        state.next_page = "Market overview" if status == "completed" else "Research"
    except Exception:  # noqa: BLE001 - Never show provider or configuration exception details.
        st.error(
            "Research could not start. Check the model and provider configuration, or try the offline demo."
        )
        return
    finally:
        state.busy = False
    st.rerun()


def resume(state, run, run_id, response, *, cancel=False):
    if state.busy:
        return
    state.busy = True
    try:
        with st.spinner(
            "Cancelling this run…"
            if cancel
            else "The scout is processing your response."
        ):
            status = (
                run.service.cancel(run_id)
                if cancel
                else run.service.resume(run_id, response)
            )
        state.next_page = {
            "completed": "Market overview",
            "cancelled": "Agent activity",
            "failed": "Agent activity",
        }.get(status, "Research")
    except Exception:  # noqa: BLE001 - Provider exceptions may contain credentials.
        st.error(
            "The scout could not continue. Check Agent activity for the run state before retrying."
        )
        return
    finally:
        state.busy = False
    st.rerun()


def pending_run(state, run, run_id):
    interrupts = run.service.get_interrupts(run_id)
    if not interrupts:
        st.warning(
            "The run paused without an actionable question. Check Agent activity."
        )
        return
    active = interrupts[0]
    revision = len(run.service.get_events(run_id))
    key = f"{run_id}_{revision}"
    design.heading(
        "Review search plan"
        if active["type"] == "search_plan"
        else "Clarify the request",
        "The scout is paused on this run. Your response will continue the same research thread.",
    )
    if run.mode == DEMO:
        design.badge("Offline demo · synthetic inputs", demo=True)
    st.caption("Original request")
    st.text(run.request)
    if active["type"] == "search_plan":
        review_plan(state, run, run_id, active, key)
    else:
        st.write(
            "Answer the questions below so the scout can search within the intended hiring scope."
        )
        with st.form(f"clarify_{key}"):
            questions = active["questions"]
            answers = [
                st.text_input(question["question"], key=f"answer_{key}_{index}")
                for index, question in enumerate(questions)
            ]
            submit = st.form_submit_button(
                "Continue research", type="primary", disabled=state.busy
            )
        if submit:
            if not all(answer.strip() for answer in answers):
                st.error("Answer each question to continue.")
            else:
                response = "\n".join(
                    f"{q['field']}: {answer.strip()}"
                    for q, answer in zip(questions, answers, strict=True)
                )
                resume(state, run, run_id, response)
        if any(
            item["stage"] == "clarification_conflict"
            for item in run.service.get_events(run_id)
        ):
            st.warning(
                "The previous answer conflicted with the established scope. Review your next answer."
            )
    if st.button("Cancel run", key=f"cancel_{key}", disabled=state.busy):
        resume(state, run, run_id, {}, cancel=True)


def review_plan(state, run, run_id, active, key):
    plan = active["plan"]
    if active.get("error"):
        st.error(
            "The edit was rejected. Keep the primary role first, use 1–365 days, and preserve the approved scope."
        )
    left, right = st.columns(2)
    with left:
        st.caption("ROLE AND MARKET")
        st.text(plan["title_variants"][0])
        st.text(f"{plan['location'] or 'Nationwide'} · {plan['country'].upper()}")
        st.text(
            f"Seniority · {plan['seniority'] if plan['seniority'] != 'any' else 'All levels'}"
        )
    with right:
        st.caption("SEARCH LIMITS")
        today = datetime.now(UTC).date()
        start = today - timedelta(days=plan["max_days_old"])
        st.text(f"{start:%d %b %Y} – {today:%d %b %Y} UTC")
        st.caption(f"Rolling {plan['max_days_old']}-day search window")
        st.text(f"Target · {plan['target']} relevant postings")
        st.text(f"Adzuna budget · {run.budget} attempts for the run")
    st.caption("Title variants")
    st.text(", ".join(plan["title_variants"]))
    if st.button(
        "Approve search plan", type="primary", key=f"approve_{key}", disabled=state.busy
    ):
        resume(state, run, run_id, {"action": "approve"})
    with st.expander("Edit search plan"):
        with st.form(f"edit_{key}"):
            titles = st.text_area(
                "Title variants, one per line",
                "\n".join(plan["title_variants"]),
                key=f"titles_{key}",
            )
            days = st.number_input(
                "Maximum posting age in days",
                1,
                365,
                plan["max_days_old"],
                key=f"days_{key}",
            )
            target = st.number_input(
                "Relevant posting target",
                200,
                250,
                plan["target"],
                key=f"edit_target_{key}",
            )
            submit = st.form_submit_button(
                "Apply edits and approve", disabled=state.busy
            )
        if submit:
            resume(
                state,
                run,
                run_id,
                {
                    "action": "edit",
                    "changes": {
                        "title_variants": [
                            title.strip()
                            for title in titles.splitlines()
                            if title.strip()
                        ],
                        "max_days_old": days,
                        "target": target,
                    },
                },
            )


def research(state, settings, config_error, run, run_id, status):
    if status == "paused":
        pending_run(state, run, run_id)
        return
    design.hero()
    if state.mode == LIVE and config_error:
        st.warning(config_error)
    main_col, aside = st.columns([1.8, 1.0], gap="large")
    with main_col, st.container(border=True, key="research_panel"):
        st.subheader("Start research")
        st.caption("Describe the role, location and any seniority requirements.")
        st.text_area(
            "Hiring request",
            key="request",
            max_chars=4000,
            height=120,
            placeholder="e.g. Data Analyst, London, UK.",
            label_visibility="collapsed",
        )
        st.caption("Try an example")
        for i, (column, example) in enumerate(
            zip(st.columns(3), EXAMPLES, strict=True)
        ):
            with column:
                st.button(
                    example,
                    key=f"example_{i}",
                    width="stretch",
                    on_click=lambda value=example: setattr(state, "request", value),
                )
        with st.expander("Search settings", expanded=True):
            defaults = settings if state.mode == LIVE and settings else DEFAULT_SETTINGS
            target_column, budget_column = st.columns(2)
            with target_column:
                target = st.number_input(
                    "Relevant posting target", 200, 250, defaults.target, step=5
                )
            with budget_column:
                budget = st.number_input(
                    "Adzuna request budget",
                    1,
                    60,
                    defaults.http_budget if state.mode == LIVE else 5,
                    help="Total HTTP attempts, including pagination and retries.",
                )
            preference = preference_service(state).get_preferences(state.browser_id)
            approve = st.toggle(
                "Review search plan before retrieval",
                value=preference.get("require_plan_approval", False),
                key="research_approval",
            )
        if st.button(
            "Start market research",
            type="primary",
            width="stretch",
            key="start_research",
            disabled=state.busy or (state.mode == LIVE and settings is None),
        ):
            new_run(state, settings, target, budget, approve)
    with aside, st.container(border=True, key="guidance_panel"):
        st.subheader("How it works")
        design.steps()
        st.divider()
        if state.mode == DEMO:
            design.badge("Offline demonstration", demo=True)
            st.caption(
                "Synthetic postings and salary data. The demo makes no external provider requests."
            )
        else:
            design.badge("Adzuna Jobs API")
            st.caption(
                "Gemini plans and analyzes the search. Adzuna supplies the posting sample."
            )
    if status == "completed" and st.button(
        "View selected market brief", key="view_brief"
    ):
        state.next_page = "Market overview"
        st.rerun()


def activity(run, run_id, status, evidence, brief):
    design.heading("Agent activity", "Execution events recorded by the scout.")
    if run is None:
        st.info("Start a research run to see its recorded steps.")
        return
    st.caption(f"{run.mode} · Run {run_id}")
    events = run.service.get_events(run_id)
    pending = run.service.get_interrupts(run_id) if status == "paused" else []
    if pending:
        state_text = (
            "Waiting for search-plan approval"
            if pending[0]["type"] == "search_plan"
            else "Waiting for clarification"
        )
        st.info(state_text)
    elif status == "failed":
        st.error("The run stopped before completing. Review the last recorded stage.")
    elif status == "cancelled":
        st.info("This run was cancelled.")
    elif not brief:
        st.info("The run has no final brief yet.")
    else:
        st.success("Execution completed.")
    if events:
        last = events[-1]["stage"]
        st.caption(
            "Latest recorded stage · "
            + EVENTS.get(last, last.replace("_", " ").capitalize())
        )
        with st.container(border=True):
            st.subheader("Execution timeline")
            for item in events:
                details = []
                if item["stage"] == "search_round_completed":
                    details.append(
                        f"{item['attempts']} HTTP attempts · {item['rows']} retrieved rows"
                    )
                if item["stage"] == "assessments_merged":
                    details.append(
                        f"{item['direct']} direct · {item['scoped']} scoped unique"
                    )
                title = EVENTS.get(
                    item["stage"], item["stage"].replace("_", " ").capitalize()
                )
                st.text(
                    f"{item['sequence']:02}  {title}"
                    + (f"  ·  {details[0]}" if details else "")
                )
    if evidence:
        left, middle, right = st.columns(3)
        for column, label, value, hint in (
            (
                left,
                "Adzuna attempts",
                f"{len(evidence.http_attempts)} / {evidence.http_budget}",
                "Includes retries",
            ),
            (
                middle,
                "Retrieved / retained",
                f"{evidence.retrieved_count} / {evidence.retained_count}",
                "Observed sample",
            ),
            (
                right,
                "Parallel batches",
                evidence.analysis_coverage.get("successful_batches", 0),
                "Successful batches",
            ),
        ):
            with column:
                design.metric(label, value, hint)
        with st.expander("Search rounds, HTTP outcomes and analysis coverage"):
            if evidence.search_history:
                design.data_table(
                    [
                        {
                            "Round": item["round"] + 1,
                            "Retrieved": item["retrieved_rows"],
                            "Attempts": item["http_attempts"],
                        }
                        for item in evidence.search_history
                    ],
                    "Search rounds",
                )
            if evidence.http_attempts:
                design.data_table(
                    [
                        {
                            "Page": item["page"],
                            "Status": item["status"],
                            "Outcome": item["outcome"],
                        }
                        for item in evidence.http_attempts
                    ],
                    "Provider HTTP attempts",
                )
            st.write(
                "Scope exclusions and relevance",
                len(evidence.scope_exclusions),
                evidence.analysis_coverage.get("current_decisions_by_category", {}),
            )
            st.write(
                "Failed batches", evidence.analysis_coverage.get("failed_batches", 0)
            )
    if brief:
        dashboard.warning_list(brief)


def preferences(state):
    design.heading("Preferences", "Defaults for future runs in this browser session.")
    client = preference_service(state)
    existing = client.get_preferences(state.browser_id)
    with st.form("preferences"):
        approval = st.toggle(
            "Review generated search plans by default",
            value=existing.get("require_plan_approval", False),
        )
        if st.form_submit_button("Save preferences", type="primary"):
            client.set_preferences(state.browser_id, require_plan_approval=approval)
            state.research_approval = approval
            st.success("Preferences saved for this session.")
    st.info(
        "LangGraph checkpoints and preferences are process-local. A restart can clear them."
    )


def main():
    st.set_page_config(
        page_title="TalentAtlas AI", layout="wide", initial_sidebar_state="expanded"
    )
    st.html(design.STYLE)
    state = session()
    settings, error = configuration()
    sidebar(state, error)
    run_id = state.get("selected_run")
    run = state.runs.get(run_id)
    status = run.service.get_status(run_id) if run else None
    if state.page == "Research":
        research(state, settings, error, run, run_id, status)
        return
    if state.page == "Preferences":
        preferences(state)
        return
    brief = run.service.get_brief(run_id) if run else None
    evidence = run.service.get_evidence(run_id) if run else None
    if state.page == "Agent activity":
        activity(run, run_id, status, evidence, brief)
    elif not (brief and evidence):
        design.heading(state.page)
        st.info(
            "Complete a research run and select it in the sidebar to open this view."
        )
    elif state.page == "Market overview":
        dashboard.overview(brief, evidence)
    elif state.page == "Evidence explorer":
        dashboard.explorer(evidence)
    elif state.page == "Reports":
        dashboard.reports(run.service, run_id, brief, evidence)
