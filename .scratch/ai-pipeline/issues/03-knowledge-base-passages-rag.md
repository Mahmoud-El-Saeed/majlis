# 03: Knowledge base — Book passages, Explanation links, RAG + quality gate

**What to build:** the teacher pastes Transcript (book) as today, and the system turns the lesson content into a knowledge base students can later ask about. An AI workflow splits the book text into Book passages with IDs and page references and proposes Explanation links to the Caption segments where the sheikh explained them; the teacher reviews the proposals. The corrected voice transcript and the passages are then indexed into Qdrant through the vault, and an admin manually grades an eval set before chat may be enabled.

**Blocked by:** 02 Recording → Transcript (voice) + Caption track.

**Status:** ready-for-agent

- [x] Pasted Transcript (book) stays a textarea. The workflow splits it into Book passages with IDs and page references; a passage may have several Explanation links to Caption segments, and links are stored as queryable records rather than an opaque document.
- [x] The teacher can review, add, edit and remove proposed Explanation links before they affect retrieval; the page number appears in citation metadata.
- [x] Indexing reads the corrected Transcript (voice) and Book passages from Postgres, never media files. Chunks carry lesson, course, page range, passage and segment identifiers plus a source type (voice|book) that can later include images.
- [x] Chunk size and overlap are configuration (~800 tokens / ~150 overlap), not constants. One Qdrant collection per course: Qdrant Cloud in production, compose for development. Embeddings go through the vault as in ADR-0006.
- [x] Retrieval and answer generation are callable from a CLI or an endpoint and return citations; out-of-scope questions are refused, and no raw transcript, correct_index or correct_answer leaks through the path.
- [x] An eval script answers 20–30 realistic Arabic questions and logs each answer with its citations. The admin grades the set manually and records pass/fail; chat stays unavailable until a pass is recorded — enforced, not merely documented.
- [x] Failing or rate-limited keys are skipped and logged via ticket 01; every AI call appears in the usage log.
- [x] Tests use fakes at the Knowledge core seam (no LLM, embedding, Qdrant or R2 network): mapping edits, chunk metadata, no-leak, citations, refusal and gate enforcement. Postgres isolation and reversible migrations throughout; no new seam beyond the existing Knowledge core.

## Notes

Merges old tickets 04 and 05 of this epic. The quality gate is a deliberate human step inside this ticket; a following ticket cannot be picked up until the admin has graded the eval set. Glossary terms: Book passage, Explanation link, Caption track, Chunk, Quality gate.

## Comments

Implementation record (review decisions, recorded here + ADR-0020):

- **Provider libraries (ADR-0020).** Chat migrated from hand-rolled HTTP to
  `langchain-groq` (`ChatGroq`) and `langchain-openrouter` (`ChatOpenRouter`);
  Whisper uses the native `groq` SDK (`AsyncGroq` — LangChain has no STT);
  embeddings use the native `google-genai` SDK (`client.aio.models.embed_content`,
  pinned `<3`), not `langchain-google-genai`. The `ProviderClient` protocol,
  vault rotation/quota/usage-log and `model_for` config are unchanged.
  All SDK clients run with `max_retries=0` (one vault attempt = one provider
  attempt). `ChatOpenRouter` timeouts are milliseconds — adapters convert.
- **Structured output is Pydantic-first.** Correction, passage linking and
  answers use `with_structured_output(schema, include_raw=True)`; no
  prompt-engineered JSON parsing remains. Token usage is read from the raw
  message so the usage log stays accurate.
- **Split + link.** Book text is split deterministically (verbatim
  paragraphs/sentences); the LLM only assigns page refs + candidate segment
  ids per passage in batches (validated, ids filtered, pages clamped to the
  lesson range). Teacher review is lesson-level: replace-all
  `PUT /explanation-links` sets `passages_reviewed_at`; unreviewed passages
  never reach retrieval. Editing book text, or caption segments (rows are
  replaced, links cascade), clears the review stamp.
- **Indexing.** Per-lesson Celery job (transcription finalize, caption edit,
  link-review save, course reindex). Voice chunks group caption segments;
  book chunks carry passage id/pages/linked segment ids + earliest start.
  Deterministic uuid5 point ids; delete-then-upsert per lesson. Embeddings
  are 768-dim via `output_dimensionality`, one vault call per chunk.
- **Gate is per-course.** `rag_quality_gates` per course; pass requires all
  results graded and pass rate >= `RAG_EVAL_PASS_RATE` (0.8). The ask
  endpoint enforces it (409); the eval CLI (`backend/scripts/eval_rag.py`)
  bypasses by design. The human grading step itself remains manual before
  ticket 04 starts.
- **Migration proof** on `majlis_test`/dev Postgres: `alembic upgrade head`
  creates the six enum types; `downgrade -1` drops them; `upgrade head`
  recreates (reversible both ways).
