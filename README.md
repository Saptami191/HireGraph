[![CI](https://github.com/Saptami191/HireGraph/actions/workflows/ci.yml/badge.svg)](https://github.com/Saptami191/HireGraph/actions/workflows/ci.yml)

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://hiregraph-ashuqymijcg5h2gtmtfqkb.streamlit.app)

## Live Demo

[Launch TalentAtlas AI](https://hiregraph-ashuqymijcg5h2gtmtfqkb.streamlit.app)

The public deployment uses synthetic demonstration data.
Real market research is supported through the locally
configured Gemini and Adzuna integrations.

# TalentAtlas AI | Talent Market Scout

TalentAtlas turns a natural-language hiring request into a market brief with source links from Adzuna. Gemini extracts the hiring scope, proposes title variants, and chooses calls to a bound LangChain tool. Python filters the sample and calculates the report.

## Quick start: offline demo

No account or API credentials are needed for the synthetic demo. From the repository root, install the project and launch Streamlit:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Select Offline demo. For public hosting set `TALENTATLAS_WEB_LIVE_ENABLED=false` in deployment secrets.

## Install and run (live CLI)

Requires Python 3.11 or later and API credentials for Gemini and Adzuna. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
Copy-Item .env.example .env
```

Set `GOOGLE_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY` in the local `.env`. Use `GEMINI_MODEL` to select a Gemini model with structured output and function calling. The default is `gemini-3.5-flash-lite`.

```powershell
.\.venv\Scripts\python.exe -m talentatlas.cli "Hire a senior data engineer in London, UK" --output reports
.\.venv\Scripts\python.exe -m talentatlas.cli "Find a data engineer"
```

Enter clarification answers when prompted. The CLI writes `market-brief.json` and `market-brief.md` from the same validated brief. If essential requirements are unresolved after two turns, it writes a brief with warnings and exits with code 2. The default reports directory, local environment files, and `assessment/` are ignored by Git.

The dependency declarations pin the verified LangGraph, LangGraph SDK, and LangChain versions. The examples use the Python module entry point because managed Windows hosts can block generated console launchers.

## Graph and state

```mermaid
flowchart LR
    START --> Initialize --> Intake
    Intake -->|Details missing| Clarify
    Clarify -->|Same thread resumes| Intake
    Clarify -->|Cancel| Cancelled --> END
    Intake -->|Scope resolved| Plan
    Intake -->|Scope unresolved| Analyze
    Plan -->|Review enabled| Approve
    Approve -->|Invalid edit| Approve
    Approve -->|Cancel| Cancelled
    Approve -->|Approved| Jobs
    Plan -->|Review disabled| Jobs
    Jobs --> Scope
    Scope -->|Send| AssessA[Assess batch]
    Scope -->|Send| AssessB[Assess batch]
    Scope -->|No eligible work| Merge
    AssessA --> Merge
    AssessB --> Merge
    Merge -->|Unused posting request capacity| Scope
    Merge -->|Below target, HTTP budget available| Broaden
    Broaden --> Plan
    Merge -->|Target met or retries exhausted| Analyze
    Analyze --> Report --> END
```

The clarification node uses LangGraph `interrupt()`. The CLI resumes with `Command(resume=...)` on the same `thread_id` backed by `InMemorySaver`. The supplied checkpointer can be replaced by a caller. CLI checkpoints live for the current process and use an explicit MessagePack schema allowlist.

| State field | Meaning |
| --- | --- |
| `original_request` | Request text supplied to the CLI. |
| `parsed_request` | Latest typed hiring scope, including an explicitly requested age limit. |
| `missing` | Unresolved role or geography. Seniority defaults to all levels when omitted. |
| `clarification_history` | Questions and answers from completed clarification turns. |
| `search_plan` | Allowed title variants, country, locality, seniority, age limit, and sample target. |
| `retrieved` | Cumulative normalized ad rows, including repeats across queries. |
| `relevant` | Latest deduplicated, scope-matched sample. |
| `search_retries` | Number of search broadening rounds taken. |
| `http_remaining` | Remaining Adzuna requests, including transient retry attempts. |
| `search_blocked` | Whether a rate limit or authorization failure stopped further Adzuna calls. |
| `queried_pages` | Title, age limit, and page combinations already attempted. |
| `errors` | Structured provider or model failures. |
| `warnings` | Structured issues that limit evidence or describe skipped data. |
| `analysis` | Deterministic metrics, evidence, and suggestions. |
| `final_brief` | Validated report data with the search scope and run history. |
| `run_id`, `require_approval`, `approval_attempts`, `approval_status`, `approved`, `cancelled` | Run identity and plan-review control. |
| `sample_as_of`, `candidates`, `exclusions` | Analysis clock, scoped deduplicated postings, and scope rejection records. |
| `batches`, `decisions` | Append-only worker results and final ordered relevance and skill decisions. |
| `tool_calls`, `http_attempts`, `search_history`, `events` | Structured run diagnostics and search history. |
| `salary_decisions`, `manifest` | Annualization and eligibility decisions, and final derived evidence. |

History, retrieved rows, errors, and warnings have append reducers. Other fields are replaced by their owning nodes. Tool calls run serially so all calls in the round share a single request budget.

## Search and interpretation

- Adzuna scopes each search to one supported country. The tool validates title, country, locality, date filter, and page range against the current plan. It uses `title_only`, `where`, and `max_days_old`. The API reference lists 19 country codes. [Adzuna OpenAPI reference](https://developer.adzuna.com/swagger/spec/test2.json)
- `TALENTATLAS_TARGET` defaults to 225 relevant ads and accepts 200–250. `TALENTATLAS_HTTP_BUDGET` defaults to 36 HTTP attempts and accepts 1–60. A round allows at most six model-selected calls. The search uses 50 ads per page and pages 1–10.
- There are at most two broadening rounds. Default age limits are 30, 60, and 90 days. An explicit age limit is preserved. Geography and seniority stay fixed. Each HTTP page has up to three attempts for transport failures, rate limiting, and server errors. Retry-After values longer than ten seconds end that page request.
- Relevance combines deterministic scope screening with structured semantic role assessment. Seniority-specific requests require an identifiable title marker. Fingerprints collapse equivalent normalized titles at the same listed employer and location, which can merge separate vacancies. The first in-scope copy is retained.
- Skill terms come from structured posting assessment and are checked against the supplied title or snippet. Salary fields use the eligibility and normalization rules below. [Adzuna search response examples](https://developer.adzuna.com/docs/search)
- Thirty relevant ads is the minimum useful sample. The report describes observed ads, with no estimate of total demand. The outlook uses recent ad activity and is directional because postings do not measure candidate supply. Below 30 ads, `Competitive` is a required neutral label with an explicit low-evidence note.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest -m "not live"
```

Mocked tests exercise the compiled graph and actual LangChain tool wrapper with a mocked model and HTTP transport. To run the real provider smoke test with valid credentials, opt in explicitly:

```powershell
$env:TALENTATLAS_RUN_LIVE = "1"
.\.venv\Scripts\python.exe -m pytest -m live
```


## Phase 2 workflow

The service uses the graph above.

- Intake resolves role and geography. Seniority defaults to all levels. Clarification pauses with a checkpoint, and a conflicting answer leaves established scope intact.
- Planning optionally pauses for approval. Edit the title variants, maximum posting age, or target. Geography, seniority, the primary role, and the original age ceiling remain fixed. Approval mode reviews each proposed round.
- The bound Adzuna tool executes with a single run-level HTTP budget. Scope and duplicate screening precede LangGraph Send fan-out. Each worker returns structured relevance decisions and skill terms with source evidence. The merge admits direct roles into primary statistics. Adjacent, irrelevant and uncertain postings remain visible in supporting evidence.
- The graph retries search broadening at most twice, then calculates metrics and exports the brief and derived evidence. Cancelling a paused run ends the graph and leaves the available evidence accessible by run ID.

Run the CLI with --approve-plan to enable review. It adds run-evidence.json to new output. If the requested output directory contains existing artifacts, the CLI writes to a run-specific subdirectory.

## Salary methodology

Adzuna documents bounds in local currency, a prediction flag, and contract metadata. Its search result schema gives no annual-period guarantee. The scout keeps the original bounds and available period metadata. Explicit provider units are preferred. A listing-text period is eligible only when the amount or range in the text exactly matches the provider bounds. A conflicting period, an unsupported unit, a missing period, unknown prediction status, invalid bounds, a different currency, or a part-time conversion with unknown hours excludes the observation. Prediction and contract cohorts remain separate. A provider non-predicted flag does not establish employer verification.

Annualization assumes 2,080 hours, 260 days, 52 weeks or 12 months. These factors describe full-time-equivalent scenarios. At least three eligible observations are required. The median and inclusive Q1 and Q3 use each posting's normalized midpoint. Q1–Q3 is the observed middle half. The recommendation is a separate, coverage-gated market-aligned starting range. [Adzuna search schema](https://developer.adzuna.com/swagger/spec/test2.json)

## Budgets and evidence

TALENTATLAS_HTTP_BUDGET sets the total outbound Adzuna attempts, including transient retries. Use 1 for a low-quota smoke configuration. Posting analysis supports TALENTATLAS_BATCH_SIZE, TALENTATLAS_TEXT_BUDGET (serialized payload characters), TALENTATLAS_ANALYSIS_CONCURRENCY and TALENTATLAS_ANALYSIS_REQUESTS. A batch reserves up to two attempts. The next wave reuses capacity unspent on retries. Successful batches remain available if another fails. The limit prioritizes earlier batches when there is insufficient capacity for all retrieved posts.

The versioned manifest contains run identity and request, clarification history, search plans, sanitized tool arguments, request status and returned-row counts, source IDs and URLs, per-ID retrieval counts, scope exclusions, relevance decisions, salary eligibility and normalized midpoints, short skill evidence, coverage and calculation methods. Raw payloads and descriptions are excluded from the export. The in-memory execution state carries provider snippets transiently for analysis. The manifest supports metric checks against retained evidence. Reproducing exact semantic decisions or reconstructing the original source responses requires separately permitted input. Check Adzuna's terms and your licence before retaining or publishing derived data commercially. [Adzuna API terms](https://developer.adzuna.com/docs/terms_of_service)

## Python service contract

Instantiate ScoutService with the Gemini model, Adzuna tool client, and Settings. Reuse the service instance across a UI session. start returns the run ID after reaching a pause or completion. resume and cancel act on that same ID. A frontend can call these synchronous operations in a worker thread if it needs a responsive UI.

| Operation | Result |
| --- | --- |
| start(request, require_plan_approval=None, user_id=None) | New run ID |
| get_status(run_id), get_interrupts(run_id) | Run status and pending payloads |
| resume(run_id, response), cancel(run_id) | Resulting status |
| get_events(run_id) | Sequenced structured events |
| get_brief(run_id), get_evidence(run_id) | Validated brief and evidence manifest when available |
| export(run_id, output) | Paths to JSON, Markdown and evidence JSON |
| set_preferences(user_id, require_plan_approval=...), get_preferences(user_id) | Explicit LangGraph Store preference for plan review |

Default state and preferences are process-local. The Python service is shared by the CLI and the web app. State remains process-local. Development tests use mocks. Subsequent controlled live workflows are summarized in [samples/README.md](samples/README.md).


## Phase 3 web application

From the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The landing page starts in offline demo mode. The demo uses deterministic synthetic providers with the same ScoutService and LangGraph interrupts. It supports populated, missing-salary, partial-analysis, and empty sample scenarios. Demo exports retain their synthetic marker. Example buttons only populate the hiring request.

For locally authorized live research, configure .env with GOOGLE_API_KEY, GEMINI_MODEL, ADZUNA_APP_ID and ADZUNA_APP_KEY. Switch the app to Live research and explicitly submit the run. Per-run posting and HTTP limits are editable within the backend bounds. Set TALENTATLAS_WEB_LIVE_ENABLED=false to keep the interface offline even when keys are present.

For Streamlit Community Cloud, choose root app.py as the entry point and Python 3.13. The root requirements.txt installs the repository and its declared Streamlit and Plotly dependencies. Use the deployment Secrets panel for the TOML values shown in .streamlit/secrets.toml.example. Do not commit the real secrets file. Leave live mode disabled for a public assessment instance to protect server-shared provider quotas. Review provider permissions before enabling live research or publishing reports.

Research, Market overview, Agent activity, Evidence explorer, Reports, and Preferences share one browser-session registry. Starting and resuming are synchronous. While the service is working, the UI shows a processing indicator. Agent activity displays the actual recorded graph events afterward. Reloading widgets or downloading an export does not initiate provider work. Checkpoints, preferences and run history can be lost on restart or a new browser session.

The salary recommendation uses the observed eligible annual Q1–Q3 as a market-aligned starting range. Defaults require at least 15 eligible observations, 40% eligible coverage of directly relevant postings, and at most 10% unresolved salary quality issues. Configure these independently through TALENTATLAS_RECOMMENDATION_MIN_SAMPLE, TALENTATLAS_RECOMMENDATION_MIN_COVERAGE, and TALENTATLAS_RECOMMENDATION_MAX_QUALITY_ISSUES. A recommendation can be unavailable even when observed compensation statistics are shown.

Run the offline verification suite in PowerShell:

```powershell
$env:TALENTATLAS_RUN_LIVE = "0"
$env:LANGGRAPH_STRICT_MSGPACK = "true"
.\.venv\Scripts\python.exe -m pytest -q
```


## Submission and limitations

Two controlled live workflows were reported completed and audited locally. See the [redacted workflow record](samples/README.md). Full live artifacts are private pending provider redistribution review. The ambiguous run had limited direct evidence and no eligible annual salary observations. Strict seniority markers can reduce recall; extracted skill labels can include overly broad terms. The public demo is synthetic, not live market evidence. No public deployment has been verified.

See [technical write-up](docs/technical-writeup.pdf) and [implementation coverage](docs/assessment-coverage.md).
