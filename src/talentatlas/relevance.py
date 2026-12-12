import re
import unicodedata
from datetime import datetime, timedelta

from .schemas import JobPosting, SearchPlan

LEVELS = {
    "intern": ("intern", "internship", "placement"),
    "junior": ("junior", "jr", "graduate", "entry level", "associate"),
    "mid": ("mid", "mid level", "intermediate"),
    "senior": ("senior", "sr"),
    "lead": ("lead", "team lead"),
    "staff": ("staff",),
    "principal": ("principal",),
    "manager": ("manager", "head"),
    "director": ("director",),
    "executive": ("vp", "vice president", "chief", "cto", "ceo"),
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+[+#]*", text))


def contains(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def canonical_job_title(title: str, plan: SearchPlan) -> str:
    role = normalize(plan.title_variants[0])
    title = normalize(title)
    for variant in sorted(map(normalize, plan.title_variants), key=len, reverse=True):
        if contains(title, variant):
            return f" {title} ".replace(f" {variant} ", f" {role} ", 1).strip()
    return title


def screen_postings(postings: list[JobPosting], plan: SearchPlan, now: datetime):
    variants = [normalize(title) for title in plan.title_variants]
    locations = [
        normalize(part) for part in (plan.location or "").split(",") if normalize(part)
    ]
    cutoff = now - timedelta(days=plan.max_days_old)
    relevant = []
    exclusions = []
    ids = set()
    fingerprints = set()
    for posting in postings:
        title = normalize(posting.title)
        if not cutoff <= posting.created <= now:
            exclusions.append((posting.provider_id, "outside_date_window"))
            continue
        geography = normalize(" ".join([posting.location, *posting.area]))
        if not all(contains(geography, location) for location in locations):
            exclusions.append((posting.provider_id, "outside_geography"))
            continue
        # A senior developer is not equivalent to a senior developer manager.
        role_free_title = f" {title} "
        for variant in sorted(variants, key=len, reverse=True):
            role_free_title = role_free_title.replace(f" {variant} ", " ")
        levels = {
            level
            for level, words in LEVELS.items()
            if any(contains(role_free_title.strip(), word) for word in words)
        }
        if plan.seniority != "any" and levels != {plan.seniority}:
            exclusions.append((posting.provider_id, "seniority_mismatch_or_unverified"))
            continue
        employer = normalize(posting.employer)
        location = normalize(posting.location) or normalize(" ".join(posting.area))
        fingerprint = (canonical_job_title(posting.title, plan), employer, location)
        has_fingerprint = bool(employer and location)
        if posting.provider_id in ids or (
            has_fingerprint and fingerprint in fingerprints
        ):
            reason = (
                "duplicate_id"
                if posting.provider_id in ids
                else "duplicate_fingerprint"
            )
            exclusions.append((posting.provider_id, reason))
            continue
        ids.add(posting.provider_id)
        if has_fingerprint:
            fingerprints.add(fingerprint)
        relevant.append(posting)
    return relevant, exclusions


def filter_postings(postings: list[JobPosting], plan: SearchPlan, now: datetime):
    scoped, _ = screen_postings(postings, plan, now)
    variants = [normalize(title) for title in plan.title_variants]
    return [
        post
        for post in scoped
        if any(contains(normalize(post.title), title) for title in variants)
    ]
