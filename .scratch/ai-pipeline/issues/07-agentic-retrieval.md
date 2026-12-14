# 07: Agentic retrieval — bounded LangGraph loop behind an eval gate

**What to build:** a bounded LangGraph agent loop over the ticket-04 retrieval core (grade → expand/rewrite → generate) that serves traffic only after a three-arm eval proves it beats the one-shot pipeline materially. Filed from ticket 04 Slice 4B when 4A landed; 4B never blocks 4A/4C.

**Blocked by:** 04 Chat with grounded citations (Slice 4C history must land first, so follow-ups have real context).

**Status:** ready-for-agent

## Enablement gate (before any agent code serves traffic)

Extend the eval set beyond the current 25 bare questions (`backend/eval/questions_ar.json`): structured cases (`question`, `category`, `expect_refused`, expected evidence identified by lesson title + `source_type` + `chunk_index`) covering: direct factual; **boundary/continuation** (answer spans into chunk N+1); colloquial phrasing far from transcript wording; book↔voice explanation bridge; multi-lesson synthesis; out-of-scope refusal. The eval CLI gains `--arm a|b|c`: A = oneshot radius 0, B = 4A serving settings, C = agent (`shadow` mode only, invoked from the CLI). Each run records its arm-derived version via `pipeline_version_for(mode, radius, PROMPT_VERSION)` — arm C's version (`mode="agent"`) can never collide with a serving pass. Metrics: human correctness grade (existing Admin flow), citation validity (automatic, registry), expected-chunk recall (via `CitationOut.chunk_index`), refusal precision/recall, per-question latency (CLI-timed; p95 reported), provider calls/tokens per answer (the usage log already records per-attempt ops). **C ships only if it beats B materially** (continuation + phrasing categories) without citation-validity regression; otherwise 4B is closed as not-proven and the one-shot pipeline stands.

`CHAT_AGENT_MODE=off|shadow|on` (deployment config): `shadow` runs the graph only from the eval CLI for grading; `on` serves it per deployment **after** each course re-passes under the agent version.

Start with **ADR-0021** (LangGraph StateGraph vs `create_agent` vs plain service loop; deterministic-expansion default; vault-seam preservation; the `chat_grade` purpose decision below) and pin `langgraph==1.2.9` per spec — if a newer 1.2.x is current at implementation time, record the bump in the ADR. Research basis: `docs/research/langgraph-agentic-rag.md` (ticket 04).

## The graph

Explicit `StateGraph` (async nodes), state as a typed schema — server-trusted fields stay out of model-visible messages:

```text
START → retrieve        (embed + search + deterministic expansion — the 4A retrieval core)
      → grade_or_rewrite (ONE structured fast-model call: sufficient? needs_neighbors?
      │                    neighbor refs? rewritten query? missing aspect?)
      ├─ sufficient ─────→ generate → validate_citations → END
      ├─ needs_neighbors → expand_neighbors (bounded) → grade_or_rewrite
      ├─ insufficient ───→ rewrite → retrieve        (only while attempts < MAX)
      └─ attempts spent ─→ refuse → END
```

- **Retrieval core reuse:** `retrieve_evidence(...)` from ticket 04 is the graph's search step; refs accumulate server-side across rounds (append-only, stable once assigned, evidence-capped). Qdrant scope is structural (per-course collection); the model never supplies course/lesson ids.
- **`grade_or_rewrite`** via `model_for(provider, "fast")` + `ProviderOp(schema=ChatGradeOut)` through `call_with_key`: `{sufficient, needs_neighbors, neighbor_refs, rewritten_query, missing_aspect}`. Evidence is treated as data — prompts instruct ignoring instructions embedded in sources.
- **`expand_neighbors`**: resolves refs **only** against the server registry; radius clamped to `CHAT_AGENT_MAX_RADIUS=2`; same lesson+source only; stale lessons re-filtered; invented refs dropped. Counts against the provider-call budget.
- **`get_linked_explanation`** (only if the eval bridge category demands it): book ref → linked caption-segment texts from Postgres (position-ordered, char-capped); voice ref → reviewed book passages. Same registry discipline.
- **`generate`** reuses the ticket-03/04 structured answer at the strong model, now citing registry refs; **`validate_citations`** is the ticket-04 registry check — invalid/blank → refusal, no regeneration loop in v1.
- **Budgets are product parameters, all in config, all tested — and the provider-call counter is the real ceiling.** Initial values, deliberately conservative: `CHAT_AGENT_MAX_SEARCHES=2`, `CHAT_AGENT_MAX_EXPANSIONS=1`, `CHAT_AGENT_MAX_PROVIDER_CALLS=5`. The counter lives in a **mutable runtime-context object**, incremented **before** every provider call; node retries disabled around provider-calling nodes (the vault already handles key rotation). Plus per-node `timeout=`, an overall turn deadline (`CHAT_AGENT_TURN_TIMEOUT_SEC=45` initial), and an explicit small `recursion_limit`.
- **Usage-log purposes:** leaning to add **`chat_grade`** as a new `LlmPurpose` enum value for the fused grade call (ADR-0021 decision; the migration documents the awkward downgrade). Separate visibility of agent overhead in the usage log is the core eval instrument.
- **Quota/cache/gate unchanged in shape:** gate pre-check → cache (key carries the agent pipeline version) → reserve once **per turn** → graph → store only validated finals. Busy anywhere in the loop refunds the turn.
- **No LangGraph checkpointer in v1:** Postgres `ChatSession`/`ChatMessage` (ticket 04 Slice 4C) are the source of truth for history; the graph is invoked **statelessly per turn** with recent turns loaded from Postgres as context. No `create_agent`, no `langchain` umbrella package, no classic retrievers.

## Tests

Fakes at the same seams (`FakeProviderClient.ops` counts every logical call): grade-sufficient first round → exactly 3 calls (embed + grade + generate); phrasing-miss → rewrite → second search → grounded (5 calls, at budget); continuation → `needs_neighbors` → expansion without a second embed; budget exhaustion on any mixed path → refusal with calls ≤ `CHAT_AGENT_MAX_PROVIDER_CALLS` (including that a retried node cannot exceed it); invented neighbor ref → dropped; busy mid-loop → 503 + refund; cache hit on an agent answer costs 0 provider ops. Latency/cost assertions only as budgets (call counts), never wall-clock.

**Done when:** the three-arm eval is recorded in this ticket, ADR-0021 is accepted, the losing arm (if any) is explicitly rejected in writing, and enabling `CHAT_AGENT_MODE=on` is a config flip after per-course re-passes — with the usage log showing the expected per-op purposes (`chat_grade` at fast per the ADR decision, generation at strong).
