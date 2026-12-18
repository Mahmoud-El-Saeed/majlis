# 05: AI exam generation — draft → review → publish

**What to build:** a teacher can create a whole Exam from scratch in one action instead of facing a blank authoring page. The generated Exam is grounded in the course's Book passages, Explanation links and corrected Transcript (voice), arrives as a draft for review, and becomes an ordinary Exam only when the teacher publishes it. Students never see that it was AI-generated.

**Blocked by:** 03 Knowledge base — Book passages, Explanation links, RAG + quality gate.

**Status:** ready-for-agent

- [x] The teacher can choose the scope (one lesson, several lessons, or the whole Course), the Question types and count for each (MCQ, True/False, essay), scores, difficulty, optional example questions and language, with Arabic as the default.
- [x] Generation draws only on that course's Book passages, Explanation links and corrected Transcript (voice); no question is sourced from outside the course content.
- [x] A LangGraph workflow produces structured output validated against a strict schema before anything is persisted. Malformed questions are dropped rather than failing the whole run, and generation runs in the worker so a slow model never times out the request.
- [x] The Exam is saved as a draft. The teacher can edit, add and remove questions, and publishing is an explicit action; normal enrollment and publish-setting gates then apply to students.
- [x] Regeneration creates a new draft and never overwrites the teacher's edits.
- [x] Students see an ordinary Exam: attempts, auto-grading, essay grading and gradebook are unchanged, and no "AI-generated" label is shown.
- [x] Generation calls go through the vault and appear in the usage log; exhausted keys produce the Arabic busy detail.
- [x] Tests fake the structured-output model at the Assessment authoring seam (no network): schema rejection, draft state, review/edit/publish, scope and type/count configuration, and student visibility. Postgres isolation, frontend tests and Playwright throughout. This extends the existing Assessment authoring seam; no new seam is added.

## Notes

New ticket for this epic. Uses the Generated question set glossary term. Can be worked in parallel with ticket 04 once ticket 03 is done — it does not depend on the chat surface.

## Comments

- **Data + migration** (`d0f94fe604bb`): `exam_status` + `exams.status` default `draft` for every new exam (manual and generated); pre-migration rows are backfilled `published` so live exams stay visible; `exam_generations` job table with native enums `exam_generation_scope`, `exam_difficulty`, `exam_generation_status`, `exam_generation_error_code`. Upgrade → downgrade → upgrade proven on Postgres.
- **Generation** (`services/exam_generation.py`, `services/exam_generation_graph.py`, `worker/tasks/exams.py`): explicit LangGraph `StateGraph` (ADR-0021, `langgraph==1.2.9`) collects scoped Postgres sources only (Book passages, Explanation links, corrected voice; never raw transcript), calls the vault at `LlmPurpose.generation` with the strong model, validates strict question shapes per item (dropping malformed/extras and logging the count), and persists draft Exam + Questions atomically only on success. `generation_no_content` / `generation_failed` / quota-exhausted `generation_quota_exceeded` persist cleanly without an empty draft.
- **API**: `POST /courses/{id}/exams/generate` (202 job), `GET /courses/{id}/exams/generations/{id}`, `POST /exams/{id}/draft/publish` (existing `/exams/{id}/publish` remains attempt-result publishing). Student list/detail/start hide drafts; `StudentExamOut` omits `status` and all AI metadata. Regeneration always creates a new exam.
- **Frontend**: Arabic generation form (scope/lessons, type counts/scores, difficulty, examples, language default `ar`), polling, draft badge, hold-to-confirm publish, regenerate link; manual exam creation opens its draft page to support resuming later; error catalog entries and `generationErrorAr` busy copy.
- **Verification**: backend 355 passed on Postgres; frontend 268 passed + `tsc`; Playwright 42 passed + 1 skipped (chat spec flaked once and passed on rerun); `ruff`/`ty` clean on changed files; `/code-review` axes fixed (source-ref enforcement, no-content branch in graph, queue seam reuse, frontend invalid-spec abort, wrong-schema test).
