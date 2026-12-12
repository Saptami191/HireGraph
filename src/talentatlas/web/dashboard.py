"""Read-only report views backed by MarketBrief and RunManifest."""

from collections import Counter
from datetime import timedelta
from html import escape
from tempfile import TemporaryDirectory
from uuid import UUID

import plotly.graph_objects as go
import streamlit as st

from .design import badge, data_table, heading, metric

TEAL = "#0F766E"
NAVY = "#102C36"
UNAVAILABLE = "—"
SOURCE = "https://www.adzuna.co.uk/"
WARNING_ACTIONS = {
    "intake_failed": "Check the configured Gemini model ID, API key, and model access before starting another run.",
    "tool_selection_failed": "Gemini could not produce a usable search action. Check model access and the request scope.",
    "title_variants_failed": "The scout continued with the available titles. Check Gemini model access if this repeats.",
    "adzuna_http": "Check the Adzuna application ID, key and endpoint access if the status is 401, 403 or 410.",
    "adzuna_rate_limit": "Wait for the provider limit to reset before starting another live run.",
    "adzuna_network": "Adzuna did not respond in time. Check connectivity before retrying.",
    "http_budget": "The configured Adzuna budget was reached. The brief uses the available sample.",
    "failed_analysis_batches": "Some groups could not be analyzed. Successful batches are included.",
    "posting_analysis_budget": "Some postings exceeded the model request budget and remain unclassified.",
}


def scope_label(brief):
    scope = brief.search_plan or brief.request
    geography = ", ".join(
        part for part in (scope.location, (scope.country or "").upper()) if part
    )
    seniority = "All levels" if scope.seniority == "any" else scope.seniority.title()
    return geography or "Location unavailable", seniority


def money(amount, currency):
    return (
        f"{currency} {amount:,.0f}" if amount is not None and currency else UNAVAILABLE
    )


def share(numerator, denominator):
    return f"{numerator / denominator:.0%}" if denominator else UNAVAILABLE


def research_header(brief, evidence):
    geography, seniority = scope_label(brief)
    timestamp = (
        evidence.as_of.strftime("%d %b %Y · %H:%M UTC")
        if evidence.as_of
        else "Timestamp unavailable"
    )
    heading(
        brief.request.role or "Market brief", f"{geography} · {seniority} · {timestamp}"
    )
    st.caption(f"Run {evidence.run_id}")
    if evidence.synthetic:
        badge("Offline demo · synthetic evidence", demo=True)
    else:
        st.caption(
            "Posting and salary data from [The Adzuna API](https://www.adzuna.co.uk/)."
        )


def bars(labels, values, *, horizontal=False, axis_title="Postings", tooltip=None):
    values = list(values)
    labels = [escape(str(label)) for label in labels]
    trace = go.Bar(
        x=values if horizontal else labels,
        y=labels if horizontal else values,
        orientation="h" if horizontal else "v",
        marker_color=TEAL,
        customdata=tooltip,
        text=tooltip if horizontal and tooltip else None,
        textposition="auto",
        hovertemplate=(
            "%{y}: %{customdata}<extra></extra>" if horizontal and tooltip else None
        ),
    )
    chart = go.Figure(trace)
    chart.update_layout(
        margin={"l": 10, "r": 12, "t": 12, "b": 8},
        height=max(230, len(labels) * 30) if horizontal else 240,
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font={"color": NAVY, "family": "Inter, Arial"},
        showlegend=False,
    )
    if horizontal:
        chart.update_yaxes(autorange="reversed")
        chart.update_xaxes(
            title_text=axis_title,
            rangemode="tozero",
            gridcolor="#E5ECEE",
            dtick=1 if max(values) < 8 else None,
        )
    else:
        chart.update_yaxes(
            title_text=axis_title, rangemode="tozero", gridcolor="#E5ECEE"
        )
    return chart


def show_chart(chart, key):
    st.plotly_chart(chart, width="stretch", config={"displayModeBar": False}, key=key)


def warning_list(brief):
    if not brief.warnings:
        return
    with st.expander(
        f"Validation and source warnings ({len(brief.warnings)})",
        expanded=not brief.relevant_count,
    ):
        for warning in brief.warnings:
            text = warning.message
            if warning.status:
                text = f"{text} Status {warning.status}."
            action = WARNING_ACTIONS.get(warning.code)
            st.warning(f"{text} {action}" if action else text)


def skills_panel(brief, evidence):
    st.subheader("Requested skills")
    denominator = brief.relevant_count
    if brief.skills:
        labels, values = zip(*brief.skills.items(), strict=True)
        tooltips = [f"{count} · {share(count, denominator)}" for count in values]
        show_chart(
            bars(labels, values, horizontal=True, tooltip=tooltips), "skills_chart"
        )
        st.caption(
            f"Percentages use {denominator:,} retained direct postings as the denominator. "
            "Each posting contributes at most once per skill."
        )
        skill = st.selectbox(
            "Supporting postings by skill", labels, key="skill_reference"
        )
        refs = [
            d["provider_id"]
            for d in evidence.relevance_decisions
            if d["provider_id"] in evidence.retained_ids
            and any(
                item["skill"].casefold() == skill.casefold() for item in d["skills"]
            )
        ]
        if refs:
            st.caption("Posting IDs · " + ", ".join(refs))
    else:
        st.info("No supported skill terms were available in the retained sample.")


def compensation_panel(brief, evidence):
    st.subheader("Annual compensation")
    decisions = evidence.salary_decisions
    eligible = [
        d.annual_midpoint
        for d in decisions
        if d.reason == "eligible" and d.annual_midpoint is not None
    ]
    predicted = sum(d.predicted is True for d in decisions)
    st.caption(
        f"{len(eligible):,} eligible · {predicted:,} predicted · {len(decisions) - len(eligible):,} excluded from the eligible group"
    )
    pay = brief.compensation
    if pay is None or not eligible:
        st.info(
            "The sample does not support annual compensation statistics. At least three eligible annual observations are required."
        )
    else:
        figure = go.Figure(
            go.Histogram(
                x=eligible,
                marker_color=TEAL,
                hovertemplate="%{x:,.0f}: %{y} postings<extra></extra>",
            )
        )
        if pay.q1 is not None and pay.q3 is not None:
            figure.add_vrect(
                x0=pay.q1, x1=pay.q3, fillcolor="#D0EAE5", opacity=0.38, line_width=0
            )
        figure.add_vline(x=pay.median_midpoint, line_color=NAVY, line_dash="dash")
        figure.update_layout(
            height=240,
            margin={"l": 10, "r": 12, "t": 12, "b": 8},
            showlegend=False,
            paper_bgcolor="white",
            plot_bgcolor="white",
            xaxis_title=f"Annual midpoint ({pay.currency})",
            yaxis_title="Eligible postings",
            font={"color": NAVY},
        )
        show_chart(figure, "salary_chart")
        st.caption(
            f"Median {money(pay.median_midpoint, pay.currency)} · "
            f"Q1–Q3 {money(pay.q1, pay.currency)} to {money(pay.q3, pay.currency)}"
        )
    with st.expander("Eligibility and compensation methodology"):
        st.write(evidence.methodology.get("salary", "Methodology unavailable."))
        if brief.salary_exclusions:
            for reason, count in brief.salary_exclusions.items():
                st.text(f"{reason.replace('_', ' ').capitalize()} · {count}")


def demand_panel(brief, evidence):
    st.subheader("Observed posting activity")
    st.caption(
        f"{brief.retrieved_count:,} retrieved rows · {brief.relevant_count:,} retained unique postings"
    )
    st.caption(
        "Counts describe the observed sample. Total market demand and candidate supply are unobserved."
    )
    first, second = st.columns(2)
    with first:
        st.markdown("**Posting recency**")
        if evidence.as_of and brief.evidence:
            labels = ("Last 7 days", "8–14 days", "15–30 days", "Older")
            counts = Counter(
                next(
                    (
                        label
                        for label, days in zip(labels[:3], (7, 14, 30), strict=True)
                        if post.created >= evidence.as_of - timedelta(days=days)
                    ),
                    labels[-1],
                )
                for post in brief.evidence
            )
            show_chart(
                bars(labels, [counts[label] for label in labels]), "recency_chart"
            )
        else:
            st.info("No retained posting dates are available.")
    with second:
        st.markdown("**Top employers in the sample**")
        if brief.top_employers:
            show_chart(
                bars(
                    brief.top_employers.keys(),
                    brief.top_employers.values(),
                    horizontal=True,
                ),
                "employers_chart",
            )
        else:
            st.info("No supported employer counts are available.")


def report_summary(brief, evidence):
    st.subheader("Executive summary")
    st.write(brief.summary)
    with st.container(border=True):
        st.markdown(f"**Hiring outlook · {brief.outlook}**")
        st.write(brief.outlook_basis)
        recency = brief.insights[0] if brief.insights else None
        st.caption(
            f"Evidence confidence from the sample-size heuristic · {recency.confidence if recency else UNAVAILABLE}"
        )
    st.subheader("Hiring recommendations")
    st.write("Suggested title", brief.suggested_title or UNAVAILABLE)
    st.write("Skills to lead with", ", ".join(brief.suggested_skills) or UNAVAILABLE)
    if brief.suggested_salary_band and brief.compensation:
        low, high = brief.suggested_salary_band
        st.write(
            f"Market-aligned salary starting range · {money(low, brief.compensation.currency)} to {money(high, brief.compensation.currency)}"
        )
    else:
        st.write("Suggested salary band · Unavailable")
    if brief.salary_recommendation_reason:
        st.caption(brief.salary_recommendation_reason)
    st.subheader("Evidence-backed insights")
    for index, insight in enumerate(brief.insights):
        with st.expander(
            f"{insight.confidence} confidence · {insight.evidence_count:,} supporting sample",
            expanded=True,
        ):
            st.write(insight.statement)
            if index == 0 and evidence.as_of:
                references = [
                    p.provider_id
                    for p in brief.evidence
                    if p.created >= evidence.as_of - timedelta(days=30)
                ]
            else:
                references = [
                    row["provider_id"]
                    for row in evidence.relevance_decisions
                    if row["provider_id"] in evidence.retained_ids
                    and any(
                        insight.statement.startswith(item["skill"] + " ")
                        for item in row["skills"]
                    )
                ]
            if references:
                st.caption("Evidence IDs · " + ", ".join(references))
    with st.expander("Assumptions, limitations and run notes"):
        for note in (*brief.assumptions, *brief.notes):
            st.text(note)
        st.write(evidence.methodology.get("retention", ""))
    warning_list(brief)


def overview(brief, evidence):
    research_header(brief, evidence)
    if not brief.relevant_count or any(
        w.code in WARNING_ACTIONS for w in brief.warnings
    ):
        warning_list(brief)
    total = brief.relevant_count
    annual = brief.compensation
    disclosure = sum(
        p.salary.predicted is False
        and (p.salary.minimum is not None or p.salary.maximum is not None)
        for p in brief.evidence
    )
    coverage = evidence.analysis_coverage
    scoped = coverage.get("scoped_unique_postings", 0)
    classified = coverage.get("classified_current", 0)
    cards = (
        ("Relevant postings", f"{total:,}", "Unique direct-role ads"),
        ("Recent postings", f"{brief.recent_count_30_days:,}", "Past 30 days"),
        (
            "Annual median",
            money(annual.median_midpoint, annual.currency) if annual else UNAVAILABLE,
            "Eligible normalized pay",
        ),
        (
            "Salary disclosure",
            share(disclosure, total),
            f"{disclosure:,} with a non-predicted bound",
        ),
        (
            "Analysis coverage",
            share(classified, scoped),
            f"{classified:,} / {scoped:,} scoped unique ads",
        ),
        ("Hiring outlook", brief.outlook, "Directional sample signal"),
    )
    for start in (0, 3):
        for column, card in zip(st.columns(3), cards[start : start + 3], strict=True):
            with column:
                metric(*card)
    skills, compensation, demand, brief_tab = st.tabs(
        ["Skills", "Compensation", "Demand", "Client brief"]
    )
    with skills:
        skills_panel(brief, evidence)
    with compensation:
        compensation_panel(brief, evidence)
    with demand:
        demand_panel(brief, evidence)
    with brief_tab:
        report_summary(brief, evidence)


def evidence_rows(evidence):
    assessment = {row["provider_id"]: row for row in evidence.relevance_decisions}
    salary = {row.provider_id: row for row in evidence.salary_decisions}
    exclusions = {}
    for provider_id, reason in evidence.scope_exclusions:
        if not reason.startswith("duplicate"):
            exclusions.setdefault(provider_id, reason)
    rows = []
    for posting in evidence.postings:
        identifier = posting.provider_id
        decision = assessment.get(identifier, {})
        pay = salary.get(identifier)
        rows.append(
            {
                "Posting ID": identifier,
                "Title": posting.title,
                "Employer": posting.employer or UNAVAILABLE,
                "Location": posting.location or UNAVAILABLE,
                "Date": posting.created.date().isoformat(),
                "Relevance": decision.get("category", "scope excluded").capitalize(),
                "Reason": decision.get(
                    "reason", exclusions.get(identifier, "Unclassified")
                ).replace("_", " "),
                "Salary eligibility": pay.reason.replace("_", " ")
                if pay
                else "outside primary sample",
                "Matched skills": ", ".join(
                    item["skill"] for item in decision.get("skills", [])
                ),
                "Source": posting.url if not evidence.synthetic else None,
                "_posting": posting,
                "_decision": decision,
                "_pay": pay,
            }
        )
    return rows


def filter_evidence(rows, query, selections):
    keywords = query.casefold().split()
    return [
        row
        for row in rows
        if all(
            word
            in " ".join(
                str(row[k])
                for k in (
                    "Posting ID",
                    "Title",
                    "Employer",
                    "Location",
                    "Matched skills",
                )
            ).casefold()
            for word in keywords
        )
        and all(
            not selected
            or (
                selected in row[key].split(", ")
                if key == "Matched skills"
                else row[key] == selected
            )
            for key, selected in selections.items()
        )
    ]


def explorer(evidence):
    heading(
        "Evidence explorer",
        "Trace classifications, salary decisions and matched skills back to individual postings.",
    )
    if evidence.synthetic:
        badge("Offline demo · synthetic evidence", demo=True)
    rows = evidence_rows(evidence)
    if not rows:
        st.info("No posting evidence is available for this run.")
        return
    query = st.text_input(
        "Search evidence",
        placeholder="Find a posting ID, employer, title, location or skill",
    )
    keys = (
        "Employer",
        "Title",
        "Relevance",
        "Salary eligibility",
        "Matched skills",
        "Location",
    )
    selections = {}
    with st.expander("Filters", expanded=True):
        for column, pair in zip(
            st.columns(3), (keys[:2], keys[2:4], keys[4:]), strict=True
        ):
            with column:
                for key in pair:
                    options = sorted(
                        {
                            value
                            for row in rows
                            for value in (
                                row[key].split(", ")
                                if key == "Matched skills"
                                else [row[key]]
                            )
                            if value
                        },
                        key=str.casefold,
                    )
                    selections[key] = st.selectbox(
                        "Skill" if key == "Matched skills" else key,
                        [None, *options],
                        format_func=lambda x: x or "Any",
                        key=f"filter_{key}",
                    )
    matches = filter_evidence(rows, query, selections)
    st.caption(f"{len(matches):,} of {len(rows):,} postings")
    if not matches:
        st.info("No postings match these filters.")
        return
    page_size = 25
    pages = (len(matches) + page_size - 1) // page_size
    page = st.selectbox("Evidence page", list(range(1, pages + 1))) if pages > 1 else 1
    visible = matches[(page - 1) * page_size : page * page_size]
    data_table(
        [{k: v for k, v in row.items() if not k.startswith("_")} for row in visible],
        "Posting evidence",
    )
    index = {row["Posting ID"]: row for row in visible}
    identifier = st.selectbox(
        "Inspect posting",
        list(index),
        format_func=lambda key: f"{key} · {index[key]['Title']}",
    )
    row = index[identifier]
    posting = row["_posting"]
    with st.container(border=True):
        st.markdown("**Posting evidence**")
        st.text(
            f"{posting.title} · {posting.employer or UNAVAILABLE} · {posting.location or UNAVAILABLE}"
        )
        st.text(
            f"{row['Relevance']} · {row['Reason']} · Salary {row['Salary eligibility']}"
        )
        if posting.area:
            st.text("Location hierarchy · " + " › ".join(posting.area))
        if pay := row["_pay"]:
            st.text(
                f"Period {pay.period or 'unconfirmed'} ({pay.period_source.replace('_', ' ')}) · "
                f"Annual midpoint {money(pay.annual_midpoint, pay.currency)}"
            )
        for item in row["_decision"].get("skills", []):
            st.text(f"{item['skill']} · matched {item['term']} in {item['source']}")
        if row["Source"]:
            st.link_button("Open original posting on Adzuna", row["Source"])


def reports(service, run_id, brief, evidence):
    heading("Reports", "Download the validated brief and its supporting run evidence.")
    if evidence.synthetic:
        badge("Offline demo · synthetic evidence", demo=True)
    cache_key = f"downloads_{run_id}"
    if cache_key not in st.session_state:
        with TemporaryDirectory(prefix="talentatlas-") as directory:
            st.session_state[cache_key] = [
                path.read_bytes() for path in service.export(run_id, directory)
            ]
    identifier = UUID(run_id).hex[:12]
    prefix = "talentatlas-demo" if evidence.synthetic else "talentatlas"
    columns = st.columns(3)
    formats = (
        ("Market brief JSON", "brief.json", "application/json"),
        ("Market brief Markdown", "brief.md", "text/markdown"),
        ("Run evidence JSON", "evidence.json", "application/json"),
    )
    for column, data, (label, extension, mime) in zip(
        columns, st.session_state[cache_key], formats, strict=True
    ):
        with column:
            st.download_button(
                label,
                data,
                f"{prefix}-{identifier}-{extension}",
                mime=mime,
                on_click="ignore",
                width="stretch",
            )
    report_summary(brief, evidence)
