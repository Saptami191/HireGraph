"""Salary eligibility and annualization for Adzuna search records."""

import math
import re
from collections import Counter
from statistics import median, quantiles

from .schemas import Compensation, SalaryDecision, SalaryInformation

CURRENCIES = dict(
    zip(
        [
            "gb",
            "us",
            "at",
            "au",
            "be",
            "br",
            "ca",
            "ch",
            "de",
            "es",
            "fr",
            "in",
            "it",
            "mx",
            "nl",
            "nz",
            "pl",
            "sg",
            "za",
        ],
        [
            "GBP",
            "USD",
            "EUR",
            "AUD",
            "EUR",
            "BRL",
            "CAD",
            "CHF",
            "EUR",
            "EUR",
            "EUR",
            "INR",
            "EUR",
            "MXN",
            "EUR",
            "NZD",
            "PLN",
            "SGD",
            "ZAR",
        ],
        strict=True,
    )
)
FACTORS = {"annual": 1, "monthly": 12, "weekly": 52, "daily": 260, "hourly": 2080}
PERIODS = {
    "year": "annual",
    "annum": "annual",
    "annual": "annual",
    "annually": "annual",
    "yearly": "annual",
    "month": "monthly",
    "monthly": "monthly",
    "week": "weekly",
    "weekly": "weekly",
    "day": "daily",
    "daily": "daily",
    "hour": "hourly",
    "hourly": "hourly",
}
AMOUNT = r"(\d[\d,]*(?:\.\d+)?\s*[kK]?)"
PAY = re.compile(
    r"(?<!\w)(£|\$|€|[A-Z]{3}\s+)"
    + AMOUNT
    + r"(?:\s*(?:-|–|to)\s*(£|\$|€|[A-Z]{3}\s+)?"
    + AMOUNT
    + r")?"
    + r"\s*(?:per\s+|/\s*)(year|annum|month|week|day|hour)\b",
    re.IGNORECASE,
)


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def raw_value(value):
    if value is None:
        return None
    return (
        str(value)[:120]
        if isinstance(value, (str, int, float, bool))
        else "<invalid type>"
    )


def text_amount(value):
    value = value.strip().lower().replace(",", "")
    return float(value.removesuffix("k")) * (1000 if value.endswith("k") else 1)


def salary_from_ad(raw, text):
    low, high = raw.get("salary_min"), raw.get("salary_max")
    minimum, maximum = number(low), number(high)
    flag = raw.get("salary_is_predicted")
    predicted = {"0": False, "1": True, "false": False, "true": True}.get(
        str(flag).lower()
    )
    currency = raw.get("salary_currency", raw.get("currency"))
    currency = str(currency).strip().upper() if currency is not None else None
    declared = {
        key: str(raw[key])[:80]
        for key in ("salary_period", "salary_frequency", "salary_unit")
        if raw.get(key) is not None
    }
    units = {PERIODS.get(value.strip().lower()) for value in declared.values()}
    matches = [
        (prefix, end_prefix, unit)
        for prefix, a, end_prefix, b, unit in PAY.findall(text)
        if (text_amount(a), text_amount(b or a)) == (minimum, maximum)
    ]
    text_units = {PERIODS[unit.lower()] for _, _, unit in matches}
    symbols = {"£": "GBP", "€": "EUR", "$": "DOLLAR"}
    text_currencies = {
        symbols.get(token.strip(), token.strip().upper())
        for first, second, _ in matches
        for token in (first, second)
        if token
    }
    inferred_currency = (
        next(iter(text_currencies))
        if len(text_currencies) == 1
        else "CONFLICT"
        if text_currencies
        else None
    )
    period = None
    source = "unknown"
    if declared and (len(units) != 1 or None in units):
        source = "conflicting" if len(units) > 1 else "unsupported"
    elif len(text_units) > 1 or (units and text_units and units != text_units):
        source = "conflicting"
    elif units or text_units:
        period = next(iter(units or text_units))
        source = "provider" if units else "matched_ad_text"
    return SalaryInformation(
        minimum=minimum,
        maximum=maximum,
        predicted=predicted,
        raw_minimum=raw_value(low),
        raw_maximum=raw_value(high),
        raw_prediction=raw_value(flag),
        currency=currency,
        inferred_currency=inferred_currency,
        period=period,
        period_source=source,
        period_metadata=declared,
    )


def assess_salary(posting, market_currency):
    salary = posting.salary
    inferred = salary.inferred_currency
    dollar_markets = {"USD", "CAD", "AUD", "NZD", "SGD", "MXN"}
    text_currency = (
        market_currency
        if inferred == "DOLLAR" and market_currency in dollar_markets
        else inferred
    )
    currency = salary.currency or text_currency or market_currency
    currency_source = (
        "provider"
        if salary.currency
        else (
            "matched_ad_text"
            if text_currency and inferred != "DOLLAR"
            else "country_feed"
        )
    )
    employment = posting.contract_type or "unknown"
    decision = SalaryDecision(
        provider_id=posting.provider_id,
        currency=currency,
        currency_source=currency_source,
        employment=employment,
        predicted=salary.predicted,
        period=salary.period,
        period_source=salary.period_source,
        reason="eligible",
    )
    low, high = salary.minimum, salary.maximum
    if (low is None and salary.raw_minimum is not None) or (
        high is None and salary.raw_maximum is not None
    ):
        decision.reason = "invalid_value"
    elif low is None or high is None:
        decision.reason = "missing_bound"
    elif low <= 0 or high <= 0 or low > high:
        decision.reason = "invalid_range"
    elif salary.predicted is None:
        decision.reason = "unknown_prediction_flag"
    elif text_currency == "CONFLICT" or (
        salary.currency and text_currency and salary.currency != text_currency
    ):
        decision.reason = "conflicting_currency"
    elif currency != market_currency:
        decision.reason = "different_currency"
    elif salary.period is None:
        decision.reason = {
            "conflicting": "conflicting_period",
            "unsupported": "unsupported_period",
        }.get(
            salary.period_source,
            "ambiguous_period",
        )
    elif salary.period != "annual" and posting.contract_time == "part_time":
        decision.reason = "part_time_hours_unknown"
    else:
        factor = FACTORS[salary.period]
        annual = (low * factor, high * factor)
        midpoint = annual[0] / 2 + annual[1] / 2
        if not all(math.isfinite(value) for value in (*annual, midpoint)):
            decision.reason = "invalid_value"
        else:
            decision.annual_midpoint = midpoint
            decision.factor = factor
            if salary.predicted:
                decision.reason = "predicted_separate"
            elif employment == "contract":
                decision.reason = "contract_separate"
    return decision


def summarize_salary(postings, currency):
    decisions = [assess_salary(posting, currency) for posting in postings]
    exclusions = dict(
        sorted(Counter(d.reason for d in decisions if d.reason != "eligible").items())
    )
    values = [d.annual_midpoint for d in decisions if d.reason == "eligible"]
    if len(values) < 3:
        return None, decisions, exclusions
    q1, _, q3 = quantiles(values, n=4, method="inclusive")
    stats = Compensation(
        currency=currency,
        sample_size=len(values),
        median_midpoint=round(median(values), 2),
        q1=round(q1, 2),
        q3=round(q3, 2),
    )
    return stats, decisions, exclusions
