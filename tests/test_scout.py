import json
from datetime import UTC, datetime

import httpx
from langchain_core.messages import AIMessage
from langgraph.types import Command
from pydantic import BaseModel

from talentatlas.agent import TitleVariants, build_graph
from talentatlas.config import Settings
from talentatlas.reporting import save_reports
from talentatlas.schemas import CHECKPOINT_SCHEMA_TYPES, HiringRequest, MarketBrief
from talentatlas.semantic import BatchAssessment
from talentatlas.tools import Adzuna, retry_delay

NOW = datetime(2026, 12, 12, tzinfo=UTC)
CLEAR = HiringRequest(
    role="Data Engineer", country="gb", location="London", seniority="senior"
)


class MockModel:
    def __init__(self, parsed, overrides=None):
        self.parsed = iter(parsed)
        self.tool_windows = []
        self.overrides = overrides or {}

    def with_structured_output(self, schema):
        if schema is HiringRequest:
            return Intake(self)
        if schema is BatchAssessment:
            return Assessments()
        return Variants()

    def bind_tools(self, tools, tool_choice):
        assert len(tools) == 1
        assert tools[0].name == tool_choice == "search_adzuna"
        assert tools[0].args_schema is not None
        return self

    def invoke(self, messages):
        payload = json.loads(messages[-1].content)
        plan = payload["plan"]
        self.tool_windows.append(plan["max_days_old"])
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_adzuna",
                    "id": f"call-{len(self.tool_windows)}",
                    "args": {
                        "title": plan["title_variants"][0],
                        "country": plan["country"],
                        "location": plan["location"],
                        "max_days_old": plan["max_days_old"],
                        "start_page": 1,
                        "pages": 2,
                        **self.overrides,
                    },
                }
            ],
        )


class Intake:
    def __init__(self, mock):
        self.mock = mock

    def invoke(self, messages):
        return next(self.mock.parsed).model_copy()


class Variants:
    def invoke(self, messages):
        assert json.loads(messages[-1].content)["role"]
        return TitleVariants(titles=["Data Engineering Specialist"])


class Assessments:
    def invoke(self, messages):
        payload = json.loads(messages[-1].content)
        role = payload["scope"]["role"].casefold()
        return {
            "postings": [
                {
                    "provider_id": row["id"],
                    "category": "direct"
                    if role in row["title"].casefold()
                    else "adjacent",
                    "reason": "same_occupation"
                    if role in row["title"].casefold()
                    else "related_occupation",
                    "skills": ["Python", "SQL", "AWS"],
                }
                for row in payload["ads"]
            ]
        }


def ad(
    id="1", title="Senior Data Engineer", city="London", company="North Ltd", **kwargs
):
    return {
        "id": id,
        "title": title,
        "company": {"display_name": company},
        "created": "2026-12-10T12:00:00Z",
        "redirect_url": f"https://www.adzuna.co.uk/jobs/{id}",
        "location": {"display_name": city, "area": ["UK", city]},
        "description": "Python, SQL, AWS",
        **kwargs,
    }


def scenario(parsed=None, rows=None, status=200, budget=12, overrides=None):
    model = MockModel(parsed or [CLEAR], overrides)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(status, json={"results": rows or []})

    settings = Settings(
        "fake-google-key", "fake-id", "fake-adzuna-key", http_budget=budget
    )
    jobs = Adzuna(settings, httpx.MockTransport(respond))
    graph = build_graph(model, jobs, settings, clock=lambda: NOW)
    return graph, model, requests


def invoke(graph, request="Hire a senior data engineer in London, UK"):
    return graph.invoke({"original_request": request}, thread("main"))


def thread(name):
    return {"configurable": {"thread_id": name}}


def test_clear_request_bypasses_clarification_and_executes_bound_tool():
    graph, model, requests = scenario(rows=[ad()])
    result = invoke(graph)
    assert not result.get("__interrupt__")
    assert result["final_brief"].relevant_count == 1
    assert requests[0].url.path == "/v1/api/jobs/gb/search/1"
    assert requests[0].url.params["title_only"] == "Data Engineer"
    assert requests[0].url.params["where"] == "London"
    assert model.tool_windows[0] == 30


def test_ambiguous_request_interrupts_before_search():
    graph, _, requests = scenario(parsed=[HiringRequest()])
    result = invoke(graph, "We need someone technical")
    assert [q["field"] for q in result["__interrupt__"][0].value["questions"]] == [
        "role",
        "geography",
    ]
    assert not requests
    assert graph.get_state(thread("main")).next == ("clarify",)


def test_resume_preserves_thread_state():
    graph, _, requests = scenario(
        parsed=[HiringRequest(role="Data Engineer"), CLEAR], rows=[ad()]
    )
    invoke(graph, "Find a data engineer")
    assert not graph.get_state(thread("other")).values
    result = graph.invoke(Command(resume="Senior in London, UK"), thread("main"))
    assert result["original_request"] == "Find a data engineer"
    assert (
        result["final_brief"].clarification_history[0].answer == "Senior in London, UK"
    )
    assert result["final_brief"].relevant_count == 1
    assert requests


def test_unresolved_clarification_is_bounded():
    graph, _, requests = scenario(parsed=[HiringRequest()] * 3)
    assert invoke(graph, "Help me hire")["__interrupt__"]
    assert graph.invoke(Command(resume="unsure"), thread("main"))["__interrupt__"]
    final = graph.invoke(Command(resume="still unsure"), thread("main"))
    assert not final.get("__interrupt__")
    assert len(final["final_brief"].clarification_history) == 2
    assert "unresolved_requirements" in {w.code for w in final["final_brief"].warnings}
    assert not requests


def test_deduplication_and_relevance():
    graph, _, _ = scenario(
        rows=[
            ad(),
            ad(),
            ad("2", company="North, Ltd."),
            ad("3", title="Junior Data Engineer"),
            ad("4", city="Manchester"),
            ad("5", title="Senior Data Engineer Manager"),
            ad("6", title="Senior Software Engineer"),
        ]
    )
    result = invoke(graph)
    assert [posting.provider_id for posting in result["relevant"]] == ["1"]


def test_broadening_stops_after_two_retries():
    graph, model, requests = scenario()
    result = invoke(graph)
    assert result["search_retries"] == 2
    assert model.tool_windows == [30, 60, 90]
    assert {request.url.params["where"] for request in requests} == {"London"}
    assert result["search_plan"].seniority == "senior"


def test_explicit_date_limit_is_preserved_and_pages_are_not_repeated():
    graph, model, requests = scenario(
        parsed=[CLEAR.model_copy(update={"max_days_old": 10})], overrides={"pages": 1}
    )
    invoke(graph)
    assert model.tool_windows == [10, 10, 10]
    assert len(requests) == 1


def test_empty_results_produce_valid_reports(tmp_path):
    graph, _, _ = scenario()
    result = invoke(graph)
    brief = result["final_brief"]
    json_path, markdown_path = save_reports(brief, tmp_path)
    assert (
        MarketBrief.model_validate_json(json_path.read_text(encoding="utf-8")) == brief
    )
    assert brief.relevant_count == brief.retrieved_count == 0
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "Unique relevant postings: 0" in markdown
    assert "job postings do not measure candidate supply" in markdown


def test_missing_and_predicted_salary_are_excluded():
    graph, _, _ = scenario(
        rows=[
            ad(),
            ad(
                "2",
                company="Second",
                salary_min=70000,
                salary_max=90000,
                salary_is_predicted=1,
            ),
        ]
    )
    brief = invoke(graph)["final_brief"]
    assert brief.compensation is None
    assert brief.suggested_salary_band is None
    assert [item.salary.predicted for item in brief.evidence] == [None, True]


def test_disclosed_salary_statistics():
    rows = [
        ad(
            str(i),
            company=f"Company {i}",
            salary_min=70000 + i * 1000,
            salary_max=90000 + i * 1000,
            salary_period="annual",
            salary_is_predicted=0,
        )
        for i in range(4)
    ]
    graph, _, _ = scenario(rows=rows)
    brief = invoke(graph)["final_brief"]
    assert brief.compensation.sample_size == 4
    assert brief.compensation.median_midpoint == 81500
    assert brief.compensation.q1 == 80750
    assert brief.compensation.q3 == 82250
    assert brief.suggested_salary_band is None


def test_api_errors_are_structured_and_omit_credentials():
    graph, _, _ = scenario(status=403)
    brief = invoke(graph)["final_brief"]
    warning = next(w for w in brief.warnings if w.code == "adzuna_http")
    assert warning.status == 403
    assert "fake-adzuna-key" not in brief.model_dump_json()


def test_out_of_plan_calls_do_not_reach_adzuna():
    graph, _, requests = scenario(overrides={"location": "Manchester"})
    brief = invoke(graph)["final_brief"]
    assert "out_of_plan" in {w.code for w in brief.warnings}
    assert not requests


def test_pagination_obeys_global_budget():
    rows = [ad(str(i), company=f"Employer {i}") for i in range(50)]
    graph, _, requests = scenario(rows=rows, budget=2)
    result = invoke(graph)
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == ["1", "2"]
    assert result["http_remaining"] == 0
    assert result["final_brief"].relevant_count == 50


def test_rate_limit_consumes_attempts_without_sleeping_past_budget():
    graph, _, requests = scenario(status=429, budget=1)
    result = invoke(graph)
    assert len(requests) == 1
    assert result["search_plan"].max_days_old == 30
    assert "adzuna_rate_limit" in {w.code for w in result["final_brief"].warnings}
    assert retry_delay("2") == 2


def test_installed_gemini_accepts_real_tool_schema():
    from talentatlas.cli import make_model
    from talentatlas.schemas import SearchPlan
    from talentatlas.tools import Budget

    settings = Settings("fake-google-key", "fake-id", "fake-adzuna-key")
    model = make_model(settings)
    assert model.temperature is None
    plan = SearchPlan(
        title_variants=["Data Engineer"],
        country="gb",
        location="London",
        seniority="senior",
        max_days_old=30,
        target=225,
    )
    jobs = Adzuna(settings)
    with httpx.MockTransport(
        lambda request: httpx.Response(200, json={"results": []})
    ) as transport:
        tool = jobs.bindable_tool(plan, transport, Budget(1), set())
        assert model.bind_tools([tool], tool_choice=tool.name) is not None
        assert model.with_structured_output(HiringRequest) is not None


def test_long_retry_after_stops_further_search():
    settings = Settings("fake-google-key", "fake-id", "fake-adzuna-key")
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "120"})

    graph = build_graph(
        MockModel([CLEAR]),
        Adzuna(settings, httpx.MockTransport(respond)),
        settings,
        clock=lambda: NOW,
    )
    result = invoke(graph)
    assert len(requests) == 1
    assert result["http_remaining"] == settings.http_budget - 1
    assert result["search_blocked"]
    assert "adzuna_rate_limit" in {w.code for w in result["final_brief"].warnings}


def test_cli_resumes_and_saves_both_reports(monkeypatch, tmp_path, capsys):
    from talentatlas import cli

    model = MockModel([HiringRequest(role="Data Engineer"), CLEAR])
    monkeypatch.setattr(cli, "make_model", lambda settings: model)
    monkeypatch.setattr("builtins.input", lambda prompt: "Senior in London, UK")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-value")
    monkeypatch.setenv("ADZUNA_APP_ID", "test-value")
    monkeypatch.setenv("ADZUNA_APP_KEY", "test-value")

    def make_jobs(settings):
        transport = httpx.MockTransport(
            lambda req: httpx.Response(200, json={"results": []})
        )
        return Adzuna(settings, transport)

    monkeypatch.setattr(cli, "Adzuna", make_jobs)
    assert cli.main(["Find a data engineer", "--output", str(tmp_path)]) == 0
    brief = MarketBrief.model_validate_json(
        (tmp_path / "market-brief.json").read_text(encoding="utf-8")
    )
    assert brief.clarification_history[0].answer == "Senior in London, UK"
    assert (tmp_path / "market-brief.md").is_file()
    assert (tmp_path / "run-evidence.json").is_file()
    output = capsys.readouterr().out
    assert "Which city or region" in output
    assert "What seniority" not in output


def test_clear_request_defaults_to_all_seniority_levels():
    parsed = {"role": "Data Analyst", "country": "gb", "location": "London"}
    assert (
        HiringRequest.model_validate({**parsed, "seniority": None}).seniority == "any"
    )
    graph, _, _ = scenario(
        parsed=[HiringRequest.model_validate(parsed)],
        rows=[
            ad("1", title="Junior Data Analyst"),
            ad("2", title="Senior Data Analyst"),
        ],
    )
    result = invoke(graph, "Data Analyst, London, UK")
    assert not result.get("__interrupt__")
    assert result["search_plan"].seniority == "any"
    assert result["final_brief"].clarification_history == []
    assert result["final_brief"].relevant_count == 2


class UnregisteredCheckpointValue(BaseModel):
    value: int


def test_checkpoint_allowlist_round_trips_app_schemas_and_blocks_unregistered_types(
    caplog,
):
    graph, _, _ = scenario(
        parsed=[HiringRequest(role="Data Engineer"), CLEAR], rows=[ad()]
    )
    invoke(graph, "Data engineer")
    result = graph.invoke(Command(resume="London, UK, senior"), thread("main"))
    saved = graph.get_state(thread("main")).values
    assert saved["final_brief"] == result["final_brief"]
    assert saved["clarification_history"] == result["clarification_history"]
    serde = graph.checkpointer.serde
    for schema in (*CHECKPOINT_SCHEMA_TYPES, TitleVariants):
        value = schema.model_construct()
        assert type(serde.loads_typed(serde.dumps_typed(value))) is schema
    assert "unregistered" not in caplog.text.lower()

    unknown = UnregisteredCheckpointValue(value=1)
    assert serde.loads_typed(serde.dumps_typed(unknown)) == {"value": 1}
    assert "Blocked deserialization" in caplog.text


def test_gemini_model_does_not_send_unsupported_temperature(monkeypatch):
    from talentatlas import cli

    monkeypatch.setattr(cli, "ChatGoogleGenerativeAI", lambda **kwargs: kwargs)
    settings = Settings("fake-google-key", "fake-id", "fake-adzuna-key")
    arguments = cli.make_model(settings)
    assert arguments["model"] == settings.model
    assert "temperature" not in arguments
