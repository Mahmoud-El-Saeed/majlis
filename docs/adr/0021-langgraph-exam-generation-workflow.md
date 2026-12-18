# ADR-0021: LangGraph StateGraph for AI exam generation

Status: accepted

## Context

Ticket 05 generates a draft Exam from a scoped course's Book passages,
Explanation links and corrected Transcript (voice). The model call is slow,
must run in the existing Celery worker, and its output needs strict validation
with malformed Questions dropped individually rather than failing the run.
ADR-0020 already routes all provider chat through the vault seam and left the
LangGraph pin for this workflow.

## Decision

- Use the pinned `langgraph==1.2.9` with an explicit async `StateGraph`
  (`services/exam_generation_graph.py`), not `create_agent`. The graph has real
  branching: no scoped source content ends the run with `generation_no_content`;
  an unusable structured batch ends it with `generation_failed`; a partially
  invalid batch continues to persistence with only valid Questions.
- Keep the graph stateless per job: no LangGraph checkpointer. Postgres owns
  the durable `exam_generations` job row (claim token, status, error, produced
  `exam_id`) and the draft `Exam`/`Question` rows the teacher later reviews.
  The human review gate is therefore the draft's explicit publish transition,
  not a paused graph; the generation queue reuses the existing
  `KnowledgeQueue` worker seam rather than adding a new one.
- Nodes call the existing vault seam (`call_with_key` + `ProviderOp(schema=...)`)
  at `LlmPurpose.generation`; the provider/model/limits stay configuration. The
  provider-facing batch envelope is permissive per item so one malformed
  Question is dropped by strict per-Question validation instead of poisoning
  the whole structured parse.
- Grounding reads Postgres source-of-truth for the selected scope only (stored
  `BookPassage`/`ExplanationLink` rows and corrected voice text, never
  `transcript_raw`); sources are labelled `S1…Sn` and each generated Question
  must cite valid refs.
- A successful job creates a new draft `Exam` atomically with its Questions;
  regeneration always creates a new draft and never touches existing edits.
  Manual exam creation is draft-first too (existing pre-migration rows stay
  published), so a teacher can build questions across sessions without
  students seeing an unfinished exam. Publishing every draft is the explicit
  `POST /exams/{id}/draft/publish` action. The existing `/exams/{id}/publish`
  route stays the separate attempt-result publication gate.

## Consequences

- Worker retries remain Celery's job-level concern; the vault owns provider key
  rotation and every attempt is visible in the usage log.
- A failed job leaves no empty draft exam; a partial run saves only Questions
  that pass the strict schema/config check.
- Students receive the existing ordinary Exam projection, with no `status` or
  AI-generation label, and existing enrollment, attempt and publish gates are
  unchanged.
