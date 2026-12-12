import json
import threading
import time

import httpx
import pytest
from langgraph.types import Command
from test_scout import CLEAR, NOW, Assessments, MockModel, ad, invoke, scenario, thread

from talentatlas.agent import build_graph
from talentatlas.config import Settings
from talentatlas.manifest import RunManifest
from talentatlas.reporting import markdown
from talentatlas.salary import assess_salary
from talentatlas.semantic import BatchAssessment, encode, make_batches
from talentatlas.service import ScoutService
from talentatlas.tools import Adzuna, posting_from_ad


@pytest.mark.parametrize(
    ("extra", "reason", "midpoint"),
    [
        ({}, "ambiguous_period", None),
        ({"salary_period": "day"}, "eligible", 91000),
        ({"salary_period": "hour"}, "eligible", 728000),
        ({"salary_period": "weekly"}, "eligible", 18200),
        ({"salary_period": "monthly"}, "eligible", 4200),
        ({"salary_period": "annual"}, "eligible", 350),
        (
            {"salary_period": "daily", "salary_currency": "USD"},
            "different_currency",
            None,
        ),
        (
            {"salary_period": "daily", "salary_is_predicted": 1},
            "predicted_separate",
            91000,
        ),
        (
            {"salary_period": "daily", "contract_type": "contract"},
            "contract_separate",
            91000,
        ),
        (
            {"salary_period": "daily", "contract_time": "part_time"},
            "part_time_hours_unknown",
            None,
        ),
        ({"salary_min": -10}, "invalid_range", None),
        ({"salary_min": 500}, "invalid_range", None),
        ({"salary_min": "unknown"}, "invalid_value", None),
        ({"salary_min": None}, "missing_bound", None),
        (
            {"salary_period": "monthly", "description": "Pay is £350 per day."},
            "conflicting_period",
            None,
        ),
        ({"description": "Pay is £350 per day."}, "eligible", 91000),
        ({"description": "Pay is €350 per day."}, "different_currency", None),
        (
            {"description": "Pay is USD 350 per day.", "salary_currency": "GBP"},
            "conflicting_currency",
            None,
        ),
        ({"description": "Meals £30 per day; salary £350."}, "ambiguous_period", None),
    ],
)
def test_salary_period_eligibility(extra, reason, midpoint):
    posting = posting_from_ad(
        ad(**({"salary_min": 350, "salary_max": 350, "salary_is_predicted": 0} | extra))
    )
    decision = assess_salary(posting, "GBP")
    assert decision.reason == reason
    assert decision.annual_midpoint == midpoint
    if extra.get("description", "").startswith("Pay") and "salary_period" not in extra:
        assert decision.period_source == "matched_ad_text"


def test_contradictory_clarification_keeps_original_role():
    conflict = CLEAR.model_copy(update={"role": "Software Engineer"})
    graph, _, requests = scenario(
        parsed=[
            CLEAR.model_copy(update={"country": None, "location": None}),
            conflict,
            CLEAR,
        ]
    )
    assert invoke(graph)["__interrupt__"]
    result = graph.invoke(Command(resume="Software engineer in London"), thread("main"))
    assert result["__interrupt__"]
    assert result["parsed_request"].role == "Data Engineer"
    assert not requests
    final = graph.invoke(Command(resume="Data engineer in London"), thread("main"))
    assert final["final_brief"].request.role == "Data Engineer"
    assert "contradictory_clarification" in {
        w.code for w in final["final_brief"].warnings
    }


def test_plan_review_validated_edit_cancellation_and_preferences(tmp_path):
    settings = Settings("dummy-google", "dummy-id", "dummy-key", http_budget=1)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"results": []})

    service = ScoutService(
        MockModel([CLEAR, CLEAR, CLEAR]),
        Adzuna(settings, httpx.MockTransport(respond)),
        settings,
    )
    service.set_preferences("reviewer", require_plan_approval=True)
    run_id = service.start("Senior data engineer in London", user_id="reviewer")
    assert service.get_status(run_id) == "paused"
    assert service.get_interrupts(run_id)[0]["type"] == "search_plan"
    assert (
        service.resume(run_id, {"action": "edit", "changes": {"country": "us"}})
        == "paused"
    )
    assert service.get_interrupts(run_id)[0]["error"]
    assert not requests
    assert (
        service.resume(run_id, {"action": "edit", "changes": {"max_days_old": 10}})
        == "completed"
    )
    assert requests[0].url.params["max_days_old"] == "10"
    assert service.get_evidence(run_id).run_id == run_id
    assert service.get_evidence(run_id).analysis_coverage["classified_current"] == 0
    events = service.get_events(run_id)
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert {"plan_approved", "completed"} <= {event["stage"] for event in events}
    json_path, markdown_path, manifest_path = service.export(run_id, tmp_path)
    assert markdown_path.read_text(encoding="utf-8") == markdown(
        service.get_brief(run_id)
    )
    assert RunManifest.model_validate_json(manifest_path.read_bytes()).run_id == run_id
    assert json.loads(json_path.read_bytes())["relevant_count"] == 0
    with pytest.raises(FileExistsError):
        service.export(run_id, tmp_path)

    cancelled = service.start(
        "Senior data engineer in London", require_plan_approval=True
    )
    assert service.cancel(cancelled) == "cancelled"
    assert service.get_evidence(cancelled).status == "cancelled"
    assert service.get_brief(cancelled) is None
    assert len(requests) == 1


class ParallelAssessments:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.calls = []

    def invoke(self, messages):
        text = messages[-1].content
        rows = json.loads(text)["ads"]
        ids = [row["id"] for row in rows]
        with self.lock:
            self.active += 1
            self.peak = max(self.active, self.peak)
            self.calls.append((ids, len(text)))
            first_attempt = sum(group == ids for group, _ in self.calls) == 1
        try:
            time.sleep(0.035)
            if "40" in ids or ("0" in ids and first_attempt):
                return {"postings": []}
            return {
                "postings": [
                    {
                        "provider_id": row["id"],
                        "category": "adjacent" if row["id"] == "249" else "direct",
                        "reason": "related_occupation"
                        if row["id"] == "249"
                        else "same_occupation",
                        "skills": ["Power BI", "PowerBI", "DuckDB", "invented skill"],
                    }
                    for row in rows
                ]
            }
        finally:
            with self.lock:
                self.active -= 1


class BatchModel(MockModel):
    def __init__(self, parsed, analyzer, overrides=None):
        super().__init__(parsed, overrides)
        self.analyzer = analyzer

    def with_structured_output(self, schema):
        if schema is BatchAssessment:
            return self.analyzer
        return super().with_structured_output(schema)


def test_send_batches_handle_250_rows_and_preserve_partial_results():
    analyzer = ParallelAssessments()
    model = BatchModel([CLEAR], analyzer, {"pages": 5})
    settings = Settings(
        "dummy-google",
        "dummy-id",
        "dummy-key",
        http_budget=5,
        batch_size=20,
        text_budget=5000,
        analysis_concurrency=3,
    )
    rows = [
        ad(
            str(i),
            company=f"Employer {i}",
            description="Power BI, PowerBI and DuckDB.",
            title={
                248: "Senior Analytics Engineer",
                249: "Senior Language Data Specialist / Data Analyst",
            }.get(i, "Senior Data Engineer"),
        )
        for i in range(250)
    ]

    def respond(req):
        index = (int(req.url.path.rsplit("/", 1)[-1]) - 1) * 50
        return httpx.Response(200, json={"results": rows[index : index + 50]})

    graph = build_graph(
        model,
        Adzuna(settings, httpx.MockTransport(respond)),
        settings,
        clock=lambda: NOW,
    )
    result = invoke(graph)
    brief = result["final_brief"]
    manifest = RunManifest.model_validate(result["manifest"])
    assert 1 < analyzer.peak <= 3
    assert all(
        size <= settings.text_budget and len(ids) <= 20 for ids, size in analyzer.calls
    )
    assert manifest.retrieved_count == 250 and len(manifest.postings) == 250
    assert brief.relevant_count == 229
    assert brief.skills == {"DuckDB": 229, "Power BI": 229}
    assert manifest.analysis_coverage["failed_batches"] == 1
    assert manifest.analysis_coverage["classified_current"] == 230
    assert manifest.analysis_coverage["analysis_requests"] == len(analyzer.calls) == 15
    assert manifest.analysis_coverage["current_decisions_by_category"] == {
        "adjacent": 1,
        "direct": 229,
        "uncertain": 20,
    }
    assert len(manifest.http_attempts) == 5 and all(
        a["status"] == 200 for a in manifest.http_attempts
    )
    assert (
        len(manifest.tool_calls) == 1
        and manifest.tool_calls[0]["name"] == "search_adzuna"
    )
    assert manifest.postings[0].area == ["UK", "London"]
    assert "249" not in manifest.retained_ids
    assert "248" in manifest.retained_ids
    assert (
        "description"
        not in manifest.model_dump_json()
        .split('"postings":')[1]
        .split('"scope_exclusions"')[0]
    )
    first = next(d for d in manifest.relevance_decisions if d["provider_id"] == "0")
    assert {item["source"] for item in first["skills"]} == {"snippet"}
    assert {item["skill"] for item in first["skills"]} == {"Power BI", "DuckDB"}


def test_timeouts_count_against_global_http_budget(monkeypatch):
    monkeypatch.setattr(
        "talentatlas.tools.wait_exponential", lambda **kwargs: lambda _: 0
    )
    settings = Settings("dummy-google", "dummy-id", "dummy-key", http_budget=2)
    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("mock timeout", request=request)

    graph = build_graph(
        MockModel([CLEAR]),
        Adzuna(settings, httpx.MockTransport(timeout)),
        settings,
        clock=lambda: NOW,
    )
    result = invoke(graph)
    assert len(calls) == 2 == len(result["manifest"]["http_attempts"])
    assert result.get("search_retries", 0) == 0
    assert all(
        row["status"] is None and row["outcome"] == "transport_error"
        for row in result["manifest"]["http_attempts"]
    )
    assert result["final_brief"].relevant_count == 0
    assert "http_budget" in {w.code for w in result["final_brief"].warnings}


@pytest.mark.parametrize("request_budget", [1, 2])
def test_analysis_request_budget_reuses_unused_retry_capacity(request_budget):
    settings = Settings(
        "dummy-google",
        "dummy-id",
        "dummy-key",
        http_budget=1,
        batch_size=1,
        analysis_requests=request_budget,
    )
    rows = [ad("1", company="First"), ad("2", company="Second")]
    graph = build_graph(
        BatchModel([CLEAR], Assessments()),
        Adzuna(
            settings,
            httpx.MockTransport(
                lambda req: httpx.Response(200, json={"results": rows})
            ),
        ),
        settings,
        clock=lambda: NOW,
    )
    result = invoke(graph)
    assert result["final_brief"].relevant_count == request_budget
    assert (
        result["manifest"]["analysis_coverage"]["analysis_requests"] == request_budget
    )
    assert (
        result["manifest"]["analysis_coverage"]["unanalyzed_current"]
        == 2 - request_budget
    )


def test_malformed_tool_selection_retries_before_spending_http_budget():
    class FirstAttemptInvalid(MockModel):
        def invoke(self, messages):
            self.overrides = {"start_page": 0} if not self.tool_windows else {}
            return super().invoke(messages)

    model = FirstAttemptInvalid([CLEAR])
    settings = Settings("dummy-google", "dummy-id", "dummy-key", http_budget=1)
    graph = build_graph(
        model,
        Adzuna(
            settings,
            httpx.MockTransport(
                lambda req: httpx.Response(200, json={"results": []}),
            ),
        ),
        settings,
        clock=lambda: NOW,
    )
    result = invoke(graph)
    assert model.tool_windows == [30, 30]
    assert len(result["manifest"]["http_attempts"]) == 1
    assert result["manifest"]["tool_calls"][0]["args"]["start_page"] == 1


def test_source_url_retains_redirect_signature_without_credentials():
    item = ad(
        redirect_url="https://user:example@www.adzuna.co.uk/jobs/1?v=sign&"
        "app_key=example&token=example&utm_source=example"
    )
    posting = posting_from_ad(item, secrets=("example",))
    assert posting.url == "https://www.adzuna.co.uk/jobs/1?v=sign"


def test_batch_text_budget_accounts_for_json_escaping():
    rows = [
        posting_from_ad(ad(str(i), company=str(i), description='"\\' * 250))
        for i in range(5)
    ]
    from talentatlas.schemas import SearchPlan

    plan = SearchPlan(
        title_variants=["Data Engineer"],
        country="gb",
        location="London",
        seniority="any",
        max_days_old=30,
        target=225,
    )
    batches = make_batches(rows, "Data Engineer in London", plan, 20, 1000)
    assert [row["id"] for batch in batches for row in batch["ads"]] == [
        str(i) for i in range(5)
    ]
    assert max(len(encode(batch)) for batch in batches) <= 1000


def test_second_plan_approval_restores_queried_pages_from_checkpoint():
    settings = Settings("dummy-google", "dummy-id", "dummy-key", http_budget=2)
    fetched = []

    def respond(request):
        fetched.append(request.url.params["max_days_old"])
        return httpx.Response(200, json={"results": []})

    service = ScoutService(
        MockModel([CLEAR]), Adzuna(settings, httpx.MockTransport(respond)), settings
    )
    run_id = service.start("Senior data engineer in London", require_plan_approval=True)
    assert service.get_status(run_id) == "paused"
    assert fetched == []
    assert service.resume(run_id, {"action": "approve"}) == "paused"
    assert fetched == ["30"]
    assert service.get_interrupts(run_id)[0]["plan"]["max_days_old"] == 60
    assert service.resume(run_id, {"action": "approve"}) == "completed"
    assert fetched == ["30", "60"]
    manifest = service.get_evidence(run_id)
    assert manifest.run_id == run_id
    assert len(manifest.http_attempts) == 2
