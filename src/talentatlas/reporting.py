import re
from pathlib import Path

from .schemas import MarketBrief


def escape(value):
    return re.sub(r"([\\`*_{}\[\]()<>#+.!|~\-])", r"\\\1", " ".join(str(value).split()))


def markdown(brief: MarketBrief) -> str:
    lines = [
        "# Talent market brief · Offline demo"
        if brief.synthetic
        else "# Talent market brief",
        "",
        brief.summary,
        "",
        "## Hiring outlook",
        "",
        f"**{brief.outlook}**",
        "",
        brief.outlook_basis,
        "",
        "## Search sample",
        "",
        f"- Retrieved ad rows: {brief.retrieved_count}",
        f"- Unique relevant postings: {brief.relevant_count}",
        f"- Postings from the last 30 days: {brief.recent_count_30_days}",
    ]
    if brief.oldest_posting and brief.newest_posting:
        lines.append(
            f"- Posting dates: {brief.oldest_posting.date()} to {brief.newest_posting.date()}"
        )
    if plan := brief.search_plan:
        geography = (
            f"{plan.location}, {plan.country.upper()}"
            if plan.location
            else plan.country.upper()
        )
        lines.extend(
            [
                f"- Geography: {escape(geography)}",
                f"- Seniority: {escape(plan.seniority)}",
                f"- Maximum posting age: {plan.max_days_old} days",
                f"- Target: {plan.target} relevant postings",
                "- Titles searched: " + ", ".join(map(escape, plan.title_variants)),
            ]
        )
    for title, counts in (
        ("Listed employers", brief.top_employers),
        ("Skills observed", brief.skills),
    ):
        lines.extend(["", f"## {title}", ""])
        lines.extend(
            [f"- {escape(name)} ({count})" for name, count in counts.items()]
            or ["No observations."]
        )

    lines.extend(["", "## Compensation", ""])
    if pay := brief.compensation:
        lines.extend(
            [
                f"- Complete non-predicted ranges: {pay.sample_size}",
                f"- Median midpoint: {pay.currency} {pay.median_midpoint:,.2f}",
                *(
                    [
                        f"- Observed annual middle 50% (Q1–Q3): {pay.currency} {pay.q1:,.2f} to {pay.q3:,.2f}"
                    ]
                    if pay.q1 is not None and pay.q3 is not None
                    else [
                        f"- Median lower and upper bounds: {pay.currency} {pay.median_minimum:,.2f} to {pay.median_maximum:,.2f}"
                    ]
                    if pay.median_minimum is not None and pay.median_maximum is not None
                    else []
                ),
            ]
        )
    else:
        lines.append("Insufficient eligible annual salary observations.")
    if brief.salary_exclusions:
        lines.extend(
            ["", "Salary observations excluded from the primary statistics", ""]
        )
        lines.extend(
            f"- {escape(reason.replace('_', ' '))}: {count}"
            for reason, count in brief.salary_exclusions.items()
        )

    lines.extend(["", "## Insights", ""])
    lines.extend(
        f"- **{insight.confidence}** ({insight.evidence_count} ads). {escape(insight.statement)}"
        for insight in brief.insights
    )
    lines.extend(
        [
            "",
            "## Hiring suggestions",
            "",
            f"- Title: {escape(brief.suggested_title or 'Unavailable')}",
            "- Skills: "
            + (", ".join(map(escape, brief.suggested_skills)) or "Unavailable"),
        ]
    )
    if brief.suggested_salary_band and brief.compensation:
        low, high = brief.suggested_salary_band
        lines.append(
            f"- Salary band: {brief.compensation.currency} {low:,.2f} to {high:,.2f}"
        )
    else:
        lines.append("- Salary band: Unavailable")

    if brief.salary_recommendation_reason:
        lines.append(
            f"- Salary recommendation basis: {escape(brief.salary_recommendation_reason)}"
        )

    lines.extend(["", "## Run details", ""])
    lines.extend(f"- {escape(note)}" for note in brief.notes)
    lines.extend(
        f"- Assumption: {escape(assumption)}" for assumption in brief.assumptions
    )
    lines.extend(
        f"- Warning ({escape(w.code)}): {escape(w.message)}" for w in brief.warnings
    )
    if brief.clarification_history:
        lines.extend(["", "## Clarification history", ""])
        for turn in brief.clarification_history:
            lines.extend(
                f"- {escape(question.question)}" for question in turn.questions
            )
            lines.append(f"- Answer: {escape(turn.answer or 'No answer')}")
    if brief.evidence:
        lines.extend(["", "## Source postings", ""])
        for posting in brief.evidence:
            lines.append(
                f"- [{escape(posting.title)}](<{posting.url}>) · "
                f"{escape(posting.employer or 'Employer unavailable')} · "
                f"{escape(posting.location or 'Location unavailable')} · "
                f"{posting.created.date()} · ID {escape(posting.provider_id)}"
            )
    return "\n".join(lines) + "\n"


def save_reports(brief: MarketBrief, output: Path, manifest=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    contents = {
        "market-brief.json": brief.model_dump_json(indent=2) + "\n",
        "market-brief.md": markdown(brief),
    }
    if manifest is not None:
        contents["run-evidence.json"] = manifest.model_dump_json(indent=2) + "\n"
    paths = tuple(output / name for name in contents)
    if any(path.exists() for path in paths):
        raise FileExistsError(
            "Output already contains a market report or evidence manifest."
        )
    for path, content in zip(paths, contents.values(), strict=True):
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
    return paths
