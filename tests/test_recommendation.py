from test_scout import NOW, ad

from talentatlas.analysis import analyze
from talentatlas.config import Settings
from talentatlas.schemas import SearchPlan
from talentatlas.tools import posting_from_ad


def salary_brief(eligible, missing=0, conflicting=0, **thresholds):
    rows = [
        ad(
            str(i),
            company=f"Employer {i}",
            salary_min=50000 + i * 1000,
            salary_max=60000 + i * 1000,
            salary_period="annual",
            salary_is_predicted=0,
        )
        for i in range(eligible)
    ]
    rows.extend(ad(f"missing-{i}") for i in range(missing))
    rows.extend(
        ad(
            f"mixed-{i}",
            salary_min=50000,
            salary_max=60000,
            salary_period="annual",
            salary_is_predicted=0,
            salary_currency="USD",
        )
        for i in range(conflicting)
    )
    return analyze(
        len(rows),
        [posting_from_ad(row) for row in rows],
        SearchPlan(
            title_variants=["Data Engineer"],
            country="gb",
            location="London",
            seniority="any",
            max_days_old=30,
            target=225,
        ),
        "Data Engineer",
        NOW,
        [],
        Settings("mock", "mock", "mock", **thresholds),
    )[0]


def test_market_aligned_salary_recommendation_uses_observed_quartiles():
    brief = salary_brief(15, missing=10)
    assert brief.suggested_salary_band == (58500, 65500)
    assert brief.suggested_salary_band == (brief.compensation.q1, brief.compensation.q3)
    assert "market-aligned starting range" in brief.salary_recommendation_reason


def test_salary_recommendation_requires_minimum_configured_evidence():
    brief = salary_brief(15, recommendation_min_sample=16)
    assert brief.compensation
    assert brief.suggested_salary_band is None
    assert "too few" in brief.salary_recommendation_reason


def test_salary_recommendation_requires_coverage_and_data_quality():
    low_coverage = salary_brief(15, missing=30)
    mixed_currency = salary_brief(15, conflicting=3)
    assert low_coverage.suggested_salary_band is None
    assert "coverage" in low_coverage.salary_recommendation_reason
    assert mixed_currency.suggested_salary_band is None
    assert "quality" in mixed_currency.salary_recommendation_reason
