from collections import Counter
from datetime import datetime, timedelta

from .config import Settings
from .relevance import normalize
from .salary import CURRENCIES, summarize_salary
from .schemas import Evidence, MarketAnalysis, MarketInsight, SearchPlan

MIN_USEFUL = 30


def rank(counts: Counter, limit=8):
    return dict(
        sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))[:limit]
    )


def analyze(
    retrieved_count,
    postings,
    plan: SearchPlan | None,
    role,
    now: datetime,
    decisions,
    settings: Settings,
):
    employers = Counter()
    employer_names = {}
    skills = Counter()
    labels = {}
    evidence_by_id = {d["provider_id"]: d["skills"] for d in decisions}
    for posting in postings:
        if name := normalize(posting.employer):
            employer_names.setdefault(name, posting.employer.strip())
            employers[name] += 1
        per_posting = set()
        for item in evidence_by_id.get(posting.provider_id, []):
            label = item["skill"]
            name = normalize(label).replace(" ", "")
            labels.setdefault(name, label)
            per_posting.add(name)
        skills.update(per_posting)

    count = len(postings)
    recent = sum(posting.created >= now - timedelta(days=30) for posting in postings)
    top_employers = rank(Counter({employer_names[k]: v for k, v in employers.items()}))
    top_skills = rank(Counter({labels[k]: v for k, v in skills.items()}))
    compensation, salary_decisions, exclusions = summarize_salary(
        postings,
        CURRENCIES[plan.country] if plan else None,
    )
    recommendation = None
    recommendation_reason = "There are too few eligible annual salary observations."
    quality_reasons = {
        "invalid_value",
        "invalid_range",
        "conflicting_period",
        "conflicting_currency",
        "different_currency",
        "unsupported_period",
        "ambiguous_period",
        "unknown_prediction_flag",
    }
    quality_issues = sum(exclusions.get(reason, 0) for reason in quality_reasons)
    if compensation and compensation.sample_size >= settings.recommendation_min_sample:
        if compensation.sample_size / count < settings.recommendation_min_coverage:
            recommendation_reason = (
                "Eligible annual salary coverage is below the recommendation threshold."
            )
        elif quality_issues / count > settings.recommendation_max_quality_issues:
            recommendation_reason = (
                "Unresolved salary quality issues exceed the recommendation threshold."
            )
        else:
            recommendation = (compensation.q1, compensation.q3)
            recommendation_reason = (
                "The observed Q1–Q3 interval provides a market-aligned starting range for this sample. "
                "Offer design and market-wide benchmarking require additional evidence."
            )
    confidence = "High" if count >= 100 else "Medium" if count >= MIN_USEFUL else "Low"
    directional = "Hiring outlook is directional because job postings do not measure candidate supply."
    sample = f"The search retrieved {retrieved_count} ad rows and retained {count} unique directly relevant postings."
    if count:
        summary = f"{sample} Of those, {recent} were posted in the last 30 days. {directional}"
    else:
        summary = f"{sample} The available sample cannot support market estimates. {directional}"
    insights = [
        MarketInsight(
            statement=f"{recent} of {count} relevant postings were created in the last 30 days.",
            confidence=confidence,
            evidence_count=count,
        )
    ]
    if top_skills:
        skill, mentions = next(iter(top_skills.items()))
        insights.append(
            MarketInsight(
                statement=f"{skill} was the most frequently evidenced skill in directly relevant postings.",
                confidence="Low" if mentions < MIN_USEFUL else confidence,
                evidence_count=mentions,
            )
        )
    if recent >= 100:
        outlook = "Hard to fill"
        basis = "At least 100 recent sample ads suggest elevated employer competition."
    elif count >= MIN_USEFUL and recent < 15 and plan and plan.max_days_old >= 30:
        outlook = "Favourable"
        basis = "Fewer than 15 recent sample ads suggest lower observed employer competition."
    else:
        outlook = "Competitive"
        basis = (
            "Neutral placeholder because the relevant sample is below 30."
            if count < MIN_USEFUL
            else "Recent posting activity falls between the heuristic cutoffs."
        )
    suggested_title = next(
        iter(rank(Counter(post.title for post in postings), limit=1)), role
    )
    dates = [posting.created for posting in postings]
    return MarketAnalysis(
        summary=summary,
        retrieved_count=retrieved_count,
        relevant_count=count,
        oldest_posting=min(dates, default=None),
        newest_posting=max(dates, default=None),
        recent_count_30_days=recent,
        top_employers=top_employers,
        skills=top_skills,
        compensation=compensation,
        insights=insights,
        suggested_title=suggested_title,
        suggested_salary_band=recommendation,
        salary_recommendation_reason=recommendation_reason,
        suggested_skills=list(top_skills),
        outlook=outlook,
        outlook_basis=f"{basis} {directional}",
        evidence=[
            Evidence.model_validate(post.model_dump(include=set(Evidence.model_fields)))
            for post in postings
        ],
        salary_exclusions=exclusions,
    ), [decision.model_dump() for decision in salary_decisions]
