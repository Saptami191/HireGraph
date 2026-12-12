# Interview preparation

| Question | Answer |
|---|---|
| What problem does it solve? | Converts hiring requests into structured market research based on job ads. |
| Why LangGraph rather than one prompt? | Research requires branches, pauses, retries and state; a single prompt cannot reliably control those operations. |
| What is StateGraph? | A graph whose nodes read and update a shared typed state. Edges decide what runs next. |
| What is interrupt? | A deliberate pause that exposes a question or plan to the user. |
| What is Command(resume=...)? | It supplies the user's answer to a paused graph. |
| Why the same thread ID? | The checkpointer uses it to find the saved state for that run. |
| What is a checkpointer? | A store of graph snapshots. This project uses InMemorySaver and a serialization allowlist. |
| What is Send? | It dispatches individual batches to worker nodes, whose results are merged. |
| How do you avoid invented statistics? | Gemini extracts semantic evidence; Python computes counts and quartiles from retained records. |
| How is Adzuna invoked? | The model selects a bound LangChain tool; code validates arguments against the plan and enforces the HTTP budget. |
| How do you deduplicate? | Normalize and screen ads, using IDs and equivalent title/employer/location fingerprints. This can merge distinct vacancies. |
| How is salary calculated? | Validate bounds, currency and period, annualize eligible values and compute median and quartiles of posting midpoints. |
| Why exclude predicted salaries? | Predictions are not equivalent to disclosed compensation; keep them separate. Missing period cannot safely be annualized. |
| Why only three Texas matches? | The reported run used strict mid-level markers and direct relevance. Missing markers can reduce recall; it is not proof of low market demand. |
| What if an API fails? | Bounded retries and structured errors; preserve successful batches and disclose incomplete evidence. |
| How do you limit calls? | A shared HTTP attempt budget includes retries; analysis has separate request and concurrency limits. |
| How do you validate output? | Pydantic schemas and bounded structured-output retries. |
| How are secrets protected? | Local environment or server-side secrets, Git exclusions and sanitized evidence. Public demo should disable live access. |
| What would you improve? | Durable checkpoints, better seniority and skill inference, candidate supply data, authentication and quotas. |

## Unseen request practice

Try “Find an engineer” in offline mode. Explain why role and geography need clarification. Supply a specific role and location, review the plan, inspect evidence and explain salary availability. Distinguish synthetic demo data from real provider evidence. If a result is incomplete, explain the limitation rather than inventing a number.
