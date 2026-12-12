import os
from typing import get_args
from uuid import uuid4

import pytest

from talentatlas.agent import build_graph
from talentatlas.cli import make_model
from talentatlas.config import Settings
from talentatlas.schemas import Country
from talentatlas.tools import Adzuna


@pytest.mark.live
def test_live_gemini_and_adzuna():
    if os.getenv("TALENTATLAS_RUN_LIVE") != "1":
        pytest.skip("Set TALENTATLAS_RUN_LIVE=1 with valid credentials to opt in.")
    settings = Settings.from_env()
    graph = build_graph(make_model(settings), Adzuna(settings), settings)
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = graph.invoke(
        {"original_request": "Hire a senior software engineer in London, UK."}, config
    )
    assert not result.get("__interrupt__")
    assert result["search_plan"].country in get_args(Country)
    assert result["http_remaining"] < settings.http_budget
    assert result["final_brief"].retrieved_count > 0
