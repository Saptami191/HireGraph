# TalentAtlas AI | Technical write-up

## Problem and solution
TalentAtlas AI converts natural-language hiring requirements into structured, evidence-backed talent market briefs. It combines Gemini for semantic decisions with Adzuna job advertisements and deterministic Python calculations. Streamlit and the CLI share the same ScoutService.

## Architecture
A typed LangGraph StateGraph routes intake to clarification or planning. Optional plan approval precedes a bound LangChain job-search tool. Deterministic scope screening and deduplication precede Send-based parallel posting assessment. A merge node retains direct matches, routes bounded search broadening or additional analysis, and produces a Pydantic-validated brief, Markdown and evidence manifest.

## Human-in-the-loop
Clarification and plan review use interrupt(). ScoutService resumes via Command(resume=...) with the original run ID as thread_id. InMemorySaver uses an explicit MessagePack allowlist. Users can edit permitted plan fields or cancel; confirmed role, geography and seniority remain protected. InMemoryStore retains approval preferences within the process.

## Evidence and reliability
A shared HTTP budget includes retries; search broadening is limited to two rounds. Structured model failures receive bounded retries, and successful analysis batches survive partial failures. Salary observations require supported period and currency evidence; predicted salaries are separate. Annualized posting midpoints yield median and quartiles. Skill counts use posting-level evidence. Recommendations are coverage-gated; the outlook is directional, not a measure of candidate supply.

## Validation and limitations
Two live workflows were reported completed and independently audited locally: a clear request and an ambiguous request with two same-thread approvals. The latter had very limited direct evidence and no eligible salary observations. A prior verification reported 59 passing tests and one skipped live test. Strict seniority markers can reduce recall, and skill labels can be overly broad. Public demo data is synthetic; live artifacts remain private pending redistribution review.

## Next steps
Improve seniority inference and skill taxonomy, add durable checkpoint storage, licensed data sources and candidate-supply signals, and introduce asynchronous execution, authentication and per-user quotas for production.