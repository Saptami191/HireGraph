"""Deterministic, synthetic providers for exercising the actual ScoutService."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
from langchain_core.messages import AIMessage

from ..agent import TitleVariants
from ..config import Settings
from ..schemas import HiringRequest
from ..semantic import BatchAssessment
from ..service import ScoutService
from ..tools import Adzuna

SCENARIOS = ("Complete sample", "Missing salary", "Partial analysis", "No results")
DEFAULT_SETTINGS = Settings("demo-google", "demo-adzuna-id", "demo-adzuna-key")
SKILLS = (
    "SQL",
    "Python",
    "Power BI",
    "Tableau",
    "Excel",
    "DuckDB",
    "PostgreSQL",
    "dbt",
)
EMPLOYERS = (
    "Aster Analytics",
    "Harbour Systems",
    "Northline Labs",
    "Orchard Data",
    "Meridian Research",
    "Juniper Digital",
)


def demo_intake(payload):
    original = payload["request"].strip().rstrip(".")
    answers = " ".join(turn["answer"] for turn in payload["clarifications"])
    text = f"{original} {answers}"
    lowered = text.lower()
    places = {
        "london": ("London", "gb"),
        "bangalore": ("Bangalore", "in"),
        "bengaluru": ("Bangalore", "in"),
        "texas": ("Texas", "us"),
        "austin": ("Austin", "us"),
        "paris": ("Paris", "fr"),
        "new york": ("New York", "us"),
    }
    place, country = next(
        (place for cue, place in places.items() if cue in lowered), (None, None)
    )
    role = next(
        (
            title
            for title in (
                "Data Analyst",
                "Python Developer",
                "Data Engineer",
                "Software Engineer",
                "Product Designer",
                "Financial Analyst",
            )
            if title.casefold() in lowered
        ),
        None,
    )
    if role is None and not payload["clarifications"] and "," in original:
        candidate = original.split(",", 1)[0].strip()
        if candidate.casefold() not in {"engineer", "developer", "analyst", "designer"}:
            role = candidate
    seniority = next(
        (
            level
            for level in ("senior", "junior", "lead", "staff")
            if re.search(rf"\b{level}\b", lowered)
        ),
        "any",
    )
    return HiringRequest(
        role=role, country=country, location=place, seniority=seniority
    )


class DemoModel:
    def __init__(self, scenario):
        self.scenario = scenario

    def with_structured_output(self, schema):
        def structured(messages):
            payload = json.loads(messages[-1].content)
            if schema is HiringRequest:
                return demo_intake(payload)
            if schema is TitleVariants:
                return TitleVariants(titles=[])
            if schema is BatchAssessment:
                rows = payload["ads"]
                if self.scenario == "Partial analysis" and any(
                    row["id"] == "demo-1013" for row in rows
                ):
                    return {"postings": []}
                return {
                    "postings": [
                        {
                            "provider_id": row["id"],
                            "category": "direct",
                            "reason": "same_occupation",
                            "skills": [
                                skill for skill in SKILLS if skill in row["snippet"]
                            ],
                        }
                        for row in rows
                    ]
                }
            raise TypeError("Unsupported demo schema")

        return DemoRunnable(structured)

    def bind_tools(self, tools, tool_choice):
        def select(messages):
            payload = json.loads(messages[-1].content)
            plan = payload["plan"]
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": tool_choice,
                        "id": "offline-tool-call",
                        "args": {
                            "title": plan["title_variants"][0],
                            "country": plan["country"],
                            "location": plan["location"],
                            "max_days_old": plan["max_days_old"],
                            "start_page": 1,
                            "pages": 1,
                        },
                    }
                ],
            )

        return DemoRunnable(select)


class DemoRunnable:
    def __init__(self, callback):
        self.callback = callback

    def invoke(self, messages):
        return self.callback(messages)


def demo_transport(scenario):
    now = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    def respond(request):
        params = request.url.params
        location = params.get("where") or "United Kingdom"
        role = params["title_only"]
        country = request.url.path.split("/")[-3]
        # The deliberate mix retains examples for explicit seniority and all-level searches.
        rows = []
        if scenario == "No results":
            return httpx.Response(200, json={"results": rows})
        for i in range(36):
            level = ("Senior ", "Junior ", "Lead ", "")[i // 9]
            date = now - timedelta(days=2 + (i * 3) % 41)
            if (now - date).days >= int(params["max_days_old"]):
                continue
            index = 1001 + i
            title = f"{level}{role}"
            keys = [
                skill
                for j, skill in enumerate(SKILLS)
                if (i + j * 2) % (3 + j % 3) != 0
            ]
            base = (55000 + (i * 1375) % 36000) * (12 if country == "in" else 1)
            rows.append(
                {
                    "id": f"demo-{index}",
                    "title": title,
                    "company": {"display_name": EMPLOYERS[i % len(EMPLOYERS)]},
                    "location": {
                        "display_name": f"District {i // 6 + 1}, {location}",
                        "area": [country.upper(), location, f"District {i // 6 + 1}"],
                    },
                    "created": date.isoformat(),
                    "redirect_url": f"https://example.invalid/demo/{index}",
                    "description": "Requested skills: " + ", ".join(keys),
                    "salary_min": base
                    if scenario != "Missing salary" and i % 9
                    else None,
                    "salary_max": base + 10000
                    if scenario != "Missing salary" and i % 9
                    else None,
                    "salary_is_predicted": int(i % 11 == 0),
                    "salary_period": "annual",
                    "contract_type": "permanent",
                    "contract_time": "full_time",
                }
            )
        return httpx.Response(200, json={"results": rows})

    return httpx.MockTransport(respond)


def make_demo_service(target, budget, scenario, store):
    settings = replace(
        DEFAULT_SETTINGS, target=target, http_budget=budget, batch_size=12
    )
    return ScoutService(
        DemoModel(scenario),
        Adzuna(settings, demo_transport(scenario)),
        settings,
        store=store,
        synthetic=True,
    )
