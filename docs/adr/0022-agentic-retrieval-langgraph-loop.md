# ADR-0022: Bounded LangGraph loop for agentic retrieval

Status: accepted

## Context

Ticket 07 (ticket 04 Slice 4B) adds an agentic retrieval loop on top of the
ticket-04 retrieval core: grade retrieved evidence, optionally expand
neighbours or rewrite the query, and generate only from validated sources.
The loop must stay bounded, preserve the vault seam and server-side source
registry, and serve traffic only after a three-arm eval proves it beats the
one-shot pipeline materially. Research basis:
`docs/research/langgraph-agentic-rag.md`.

Ticket 07 originally named ADR-0021 for this decision, but ADR-0021 was
consumed by ticket 05's LangGraph exam-generation workflow. This ADR records
the agentic-retrieval decision under 0022; the LangGraph pin and vault-seam
rules are shared with ADR-0021.

## Decision

- Use an explicit async LangGraph `StateGraph` in
  `services/chat_agent.py` with the already-pinned `langgraph==1.2.9` (no bump
  required). Do not use `create_agent`, a plain service-loop reimplementation,
  or the `langchain` umbrella package. The graph is bounded and explicit:

  ```text
  retrieve -> grade_or_rewrite
    ├─ sufficient      -> generate -> validate_citations -> END
    ├─ needs_neighbors -> expand_neighbors (bounded linked explanation)
    │                     -> grade_or_rewrite
    ├─ insufficient    -> rewrite -> retrieve   (while attempts < max)
    └─ attempts spent  -> refuse -> END
  ```

  `expand_neighbors` may fetch a bounded linked book↔voice explanation
  (`CHAT_AGENT_LINKED_EXPLANATION_MAX_CHARS`) when the eval bridge category
  requires it. `validate_citations` is the server-side registry check; an
  invalid or blank answer becomes a refusal with no regeneration loop in v1.
- No LangGraph checkpointer. Postgres `ChatSession`/`ChatMessage` own product
  history; the graph is invoked statelessly per turn with recent turns loaded
  from Postgres as context.
- Deterministic neighbour expansion remains the default in the retrieval
  core (`retrieve_evidence`). The agent adds only the bounded expansion
  escape hatch and linked book↔voice explanations. The model supplies query
  text and registry refs only; course scope is structural (per-course Qdrant
  collection) and all refs are assigned and validated server-side. Invented
  refs are dropped; stale lessons are re-filtered.
- Preserve the vault seam: every provider call goes through `call_with_key`
  with `ProviderOp`. The fused grade/rewrite call uses the fast model at the
  new `LlmPurpose.chat_grade` purpose; generation uses the strong model at
  `LlmPurpose.generation`. Keeping grading overhead distinct in the usage log
  is the core eval instrument. The `chat_grade` PG enum value is added by
  migration with the documented awkward downgrade (the enum value stays
  unused after downgrade).
- Budgets are product parameters in config, all tested:
  `CHAT_AGENT_MAX_RADIUS=2`, `CHAT_AGENT_MAX_SEARCHES=2`,
  `CHAT_AGENT_MAX_EXPANSIONS=1`, `CHAT_AGENT_MAX_PROVIDER_CALLS=5`,
  `CHAT_AGENT_TURN_TIMEOUT_SEC=45`,
  `CHAT_AGENT_GRADE_HTTP_TIMEOUT_SEC=30`,
  `CHAT_AGENT_GENERATE_HTTP_TIMEOUT_SEC=45`,
  `CHAT_AGENT_GRADE_MAX_TOKENS=1024`,
  `CHAT_AGENT_LINKED_EXPLANATION_MAX_CHARS=4000` and
  `CHAT_AGENT_RECURSION_LIMIT=12` (explicit recursion limit). The
  provider-call counter lives in a mutable runtime-context object and is
  incremented before every provider call, including the query embedding.
  Node retries are disabled (`RetryPolicy(max_attempts=1)`) around
  provider-calling nodes because the vault owns key rotation; nodes also have
  per-node timeouts, and the turn is wrapped in an overall deadline. Budget
  exhaustion routes to refusal. Busy-failure anywhere in the loop refunds the
  turn's quota.
- Quota, cache and gate keep their existing shape: gate pre-check -> cache
  (key carries the derived pipeline version) -> reserve once per turn ->
  graph -> store validated finals. `CHAT_AGENT_MODE=off|shadow|on`:
  `off` serves the one-shot pipeline and is the default; `shadow` runs the
  graph only from the eval CLI for grading; `on` serves the agent and makes
  the agent pipeline version the serving version. Enabling `on` requires
  each course to re-pass its quality gate under the agent version (existing
  one-shot gates read stale/closed until re-evaluated).
- The eval gate is three-arm over a structured eval set covering direct
  factual, boundary/continuation, colloquial phrasing, book↔voice bridge,
  multi-lesson synthesis and out-of-scope refusal cases. Arm A is one-shot
  radius 0, arm B is the ticket-04 serving settings, arm C is the agent
  (shadow/CLI only). Each run stamps its arm-derived version via
  `pipeline_version_for(mode, radius, PROMPT_VERSION)`; arm C's version
  (`mode="agent"`) can never collide with the one-shot serving pass. It
  opens serving chat only when `CHAT_AGENT_MODE=on` (after per-course
  re-grading under that version); under `off`/`shadow` it stays a stale
  eval-only stamp. Metrics: citation validity (automatic, registry),
  expected-chunk recall via `CitationOut.chunk_index`, refusal precision and
  recall, p95 latency, and provider calls/tokens per answer from the usage
  log. C ships only if it beats B materially on continuation and phrasing
  without a citation-validity regression; otherwise 4B is closed as
  not-proven and the one-shot pipeline stands.

## Consequences

- One-shot remains the default until the eval proves otherwise
  (`CHAT_AGENT_MODE=off`). The agent is a config flip after per-course
  re-passes, and the expected re-grade window on flip is communicated, not
  silent.
- Agent overhead is visible per op in `llm_usage_log` (`chat_grade` at fast,
  `generation` at strong), and worst-case cost per turn is bounded by the
  provider-call ceiling regardless of graph branch.
- The graph has no durable execution state in v1; a future need to pause or
  resume mid-run would add a Postgres checkpointer keyed by session id as a
  separate execution store, never as product history.
- Rejected alternatives: `create_agent` (model-driven loop with middleware
  setup and a 9,999-step default, plus the `langchain` umbrella package);
  a plain service loop (no explicit graph structure, typed state, per-node
  timeouts or super-step observability); `langchain-classic` retrievers;
  enabling the agent by default before the three-arm eval; reusing
  `LlmPurpose.generation` for grading (hides agent overhead in the usage
  log); and binding provider calls outside `call_with_key` (breaks key
  rotation, quota and usage logging).
