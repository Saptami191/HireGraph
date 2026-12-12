"""Streamlit rerun and workflow integration tests. All providers are offline."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from talentatlas.web import demo, workspace

ROOT = Path(__file__).resolve().parents[1]


def app():
    instance = AppTest.from_file(str(ROOT / "app.py"), default_timeout=65).run()
    assert not instance.exception
    return instance


def begin(instance, example=0):
    instance.button(key=f"example_{example}").click().run()
    instance.button(key="start_research").click().run()
    assert not instance.exception
    run_id = instance.session_state["selected_run"]
    return run_id, instance.session_state["runs"][run_id]


def navigate(instance, page):
    instance.radio(key="page").set_value(page).run()
    assert not instance.exception


def by_label(widgets, label):
    return next(widget for widget in widgets if widget.label == label)


def test_landing_and_disabled_live_without_configuration(monkeypatch):
    monkeypatch.setattr(
        workspace, "configuration", lambda: (None, "Server credentials are missing.")
    )
    instance = app()
    assert instance.radio(key="page").value == "Research"
    assert instance.radio(key="mode").value == "Offline demo"
    assert not instance.session_state["runs"]
    instance.button(key="start_research").click().run()
    assert any("Enter a role" in entry.value for entry in instance.error)
    assert not instance.session_state["runs"]
    instance.button(key="example_0").click().run()
    assert instance.text_area(key="request").value == workspace.EXAMPLES[0]
    assert not instance.session_state["runs"]
    instance.radio(key="mode").set_value("Live research").run()
    assert instance.button(key="start_research").disabled
    assert "credentials" in instance.warning[0].value
    assert not instance.exception


def test_demo_report_navigation_evidence_filters_downloads_and_no_rerun_calls(
    monkeypatch,
):
    calls = []
    transport = demo.demo_transport

    def counted(scenario):
        mock = transport(scenario)

        def handle(request):
            calls.append(request.url.path)
            return mock.handle_request(request)

        import httpx

        return httpx.MockTransport(handle)

    monkeypatch.setattr(demo, "demo_transport", counted)
    instance = app()
    run_id, run = begin(instance)
    assert instance.radio(key="page").value == "Market overview"
    assert run.service.get_status(run_id) == "completed"
    brief = run.service.get_brief(run_id)
    evidence = run.service.get_evidence(run_id)
    assert brief.synthetic and evidence.synthetic
    assert brief.relevant_count and brief.suggested_salary_band
    assert not brief.clarification_history
    assert len(instance.get("plotly_chart")) >= 3
    requests_after_start = len(calls)
    assert requests_after_start > 0
    instance.run()
    navigate(instance, "Evidence explorer")
    by_label(instance.text_input, "Search evidence").set_value(
        "NONEXISTENT EVIDENCE"
    ).run()
    assert any("No postings match" in item.value for item in instance.info)
    by_label(instance.text_input, "Search evidence").set_value("").run()
    before = len(by_label(instance.selectbox, "Inspect posting").options)
    by_label(instance.selectbox, "Employer").set_value(demo.EMPLOYERS[0]).run()
    assert not instance.exception
    after = len(by_label(instance.selectbox, "Inspect posting").options)
    assert 0 < after < before
    navigate(instance, "Reports")
    assert len(instance.get("download_button")) == 3
    download_data = instance.session_state[f"downloads_{run_id}"]
    assert b'"synthetic": true' in download_data[0]
    assert b"Offline demo" in download_data[1]
    assert b'"synthetic": true' in download_data[2]
    navigate(instance, "Agent activity")
    assert any("Execution completed" in item.value for item in instance.success)
    assert len(calls) == requests_after_start
    assert instance.session_state["selected_run"] == run_id
    assert run.service.get_brief(run_id) == brief


def test_clarification_preserves_same_run():
    instance = app()
    run_id, run = begin(instance, example=1)
    assert run.service.get_status(run_id) == "paused"
    assert not run.service.get_evidence(run_id)
    question = run.service.get_interrupts(run_id)[0]["questions"][0]["question"]
    by_label(instance.text_input, question).set_value("Software Engineer")
    by_label(instance.button, "Continue research").click().run()
    assert not instance.exception
    assert instance.session_state["selected_run"] == run_id
    brief = run.service.get_brief(run_id)
    assert brief.request.role == "Software Engineer"
    assert len(brief.clarification_history) == 1


def test_plan_edits_and_cancellation_use_graph_interrupts():
    instance = app()
    instance.toggle(key="research_approval").set_value(True).run()
    run_id, run = begin(instance)
    assert run.service.get_status(run_id) == "paused"
    assert run.service.get_interrupts(run_id)[0]["type"] == "search_plan"
    assert not any(
        event["stage"] == "search_round_completed"
        for event in run.service.get_events(run_id)
    )
    by_label(instance.number_input, "Maximum posting age in days").set_value(14)
    by_label(instance.button, "Apply edits and approve").click().run()
    assert not instance.exception
    assert run.service.get_status(run_id) == "paused"
    assert any(
        event["stage"] == "search_round_completed"
        for event in run.service.get_events(run_id)
    )
    by_label(instance.button, "Cancel run").click().run()
    assert not instance.exception
    assert run.service.get_status(run_id) == "cancelled"
    assert (
        run.service.get_evidence(run_id).search_history[0]["plan"]["max_days_old"] == 14
    )
    assert len(run.service.get_evidence(run_id).http_attempts) == 1


@pytest.mark.parametrize("scenario", ["Missing salary", "Partial analysis"])
def test_scenarios_handle_incomplete_data(scenario):
    instance = app()
    instance.selectbox(key="demo_scenario").set_value(scenario).run()
    run_id, run = begin(instance)
    brief = run.service.get_brief(run_id)
    assert brief.relevant_count
    if scenario == "Missing salary":
        assert brief.compensation is None
        assert any("does not support annual" in item.value for item in instance.info)
    else:
        assert run.service.get_evidence(run_id).analysis_coverage["failed_batches"] > 0
        assert any(item.code == "failed_analysis_batches" for item in brief.warnings)


def test_preferences_and_runs_are_isolated_between_sessions():
    first = app()
    navigate(first, "Preferences")
    by_label(first.toggle, "Review generated search plans by default").set_value(True)
    by_label(first.button, "Save preferences").click().run()
    assert not first.exception
    navigate(first, "Research")
    assert first.toggle(key="research_approval").value
    begin(first)
    second = app()
    assert not second.session_state["runs"]
    assert not second.toggle(key="research_approval").value
    assert first.session_state["browser_id"] != second.session_state["browser_id"]
