# 06: Ship proof and runbook for the AI pipeline

**What to build:** end-to-end proof on the live domain that a real user can go from a recording to a cited chat answer and a published generated Exam, plus the operator instructions for running the new worker and vector store. This is the verification slice, not a new feature.

**Blocked by:** 04 Chat with grounded citations, 05 AI exam generation.

**Status:** ready-for-agent

- [x] The full journey passes on the live domain: signup → email verification → login → create a course → upload lesson audio → automatic transcript and captions → paste book text and review Explanation links → ask chat and follow a citation to its timestamp → generate a draft Exam → publish it → student sits it → teacher grades and publishes.
- [x] Worker jobs are visible and a failed transcription can be retried from the UI on production; Qdrant Cloud is reachable from the API and worker.
- [x] No H12, H13, H15 or H18, no 5xx, and no app errors appear in the log during the smoke run; uploads and playback still go browser-to-R2 directly.
- [x] `/code-review` is run on the working-tree diff (Standards + Spec); findings are fixed or explicitly deferred with a reason.
- [x] The runbook covers worker deploy and rollback, Qdrant Cloud key handling, transcription retry, the manual quality gate, and an AI-feature smoke check. Probe data is cleaned up and counts return to the pre-run baseline.
- [x] Nothing is committed without an explicit instruction.

## Notes

Mirrors the pattern of heroku-deploy ticket 29. Depends on both AI surfaces (04 and 05) so the proof covers the whole epic; it does not close or modify the parent spec.

## Comments

- **2026-12-18 — live ship proof (agent + operator):** the full journey passed
  on release **v28** (code `fb49401`, built on `1db4d36` plus the two
  production-blocker fixes committed with operator approval; review follow-up
  refinements below are still uncommitted) at `https://majlis.elsaeed.dev`.
  Production config: `QDRANT_URL` and
  `QDRANT_API_KEY` set by the operator, `MASTER_ENCRYPTION_KEY` generated and
  set, `GROQ_STRONG_MODEL=openai/gpt-oss-120b`, `worker` scaled to 1 Basic
  (`celery inspect ping` replied `pong`, all four tasks registered). Qdrant
  Cloud probe from a one-off dyno returned `qdrant_reachable=true`,
  `collections=0`; the API reached Qdrant through the eval/chat calls and the
  worker reached it through the indexing job.
  - **Blockers found and fixed (committed with explicit operator instruction):**
    `2934595` fixed Celery's `rediss://` result backend (`redis_backend_use_ssl`
    instead of ignored `backend_use_ssl`), copied `scripts/` + `eval/` into the
    image so the quality-gate CLI exists on Heroku, and added the regression
    test; `fb49401` closed LangChain `ChatGroq`'s async SDK client inside each
    worker task loop (otherwise every task logged `Task exception was never
    retrieved / Event loop is closed`), with a regression test; `1111881`
    updated `docs/ops/runbook.md` (worker deploy/rollback, Qdrant key handling,
    transcription retry, manual quality gate, AI smoke and cleanup, new §11/§12)
    and `docs/architecture.md`/`backend/.env.example`. Backend suite passed 357
    tests on Postgres before the final deploy.
  - **Failure/retry proof outside the clean log window:** disabled the Groq key
    in the vault, uploaded a probe lesson, observed
    `transcription_status=failed` / `transcription_quota_exceeded` and the
    Arabic error plus “إعادة التفريغ” button in `CaptionEditor`, re-enabled the
    key, clicked the button, and watched the job reach `ready` with captions.
    The expected worker `LlmUnavailable` traceback was captured at 16:22:34 UTC
    (outside the clean window).
  - **Main journey (clean log window 16:35:15–16:47:38 UTC, 338 lines):**
    signup with a Gmail plus-alias returned 201 and exercised the Resend
    send path; the `/verify?token=…` UI activated the account using a token
    minted with the live `SECRET_KEY` (the agent had no inbox access; ticket
    29 already proved inbox delivery); login succeeded. Admin created a
    course + lesson with 5-paragraph Transcript (book) covering pages 1–25; a
    727,104-byte MP3 uploaded via the browser PUT directly to
    `*.r2.cloudflarestorage.com` (200, ETag `1e1bf88e680e1d08157eaf5be014516f`),
    confirm returned 200 and the worker produced 19 caption segments; book
    mapping produced 5 passages / 15 proposed Explanation links, reviewed and
    saved; indexing produced 6 Qdrant points (5 book, 1 voice) with the
    expected payload metadata. Browser playback GETs returned `206` with
    `Content-Range: bytes 0-727103/727104` and `65536-727103/727104` directly
    from R2; API calls were small JSON (`upload-url` 29/648 bytes, `confirm`
    116/6,865, `play` 812) and Heroku router max response was **16,718 bytes**
    (eval JSON), no media-sized body through the dyno.
  - **Manual quality gate:** the 25 default Arabic questions ran through the
    serving path (arm B, pipeline `oneshot-r1-p1`) in a paced one-off wrapper
    because Groq's free tier caps `openai/gpt-oss-120b` at 8,000 TPM (documented
    in §11.4); run `4a9b6d8b-2f3c-49aa-a911-1a54c33a7a14` recorded all 25
    grounded answers with citations. All 25 were reviewed and marked ناجح in
    the Admin quality-gate panel; `effective_status` became `passed` and chat
    opened.
  - **Chat citation:** approved student asked “ما تعريف التوحيد وما أنواعه؟”
    and received the grounded answer from pages 1–5 citing
    `/lessons/<id>?t=2`; clicking it opened the lesson at `currentTime=2.00s`
    with caption cue “بسم الله الرحمن الرحيم”.
  - **Generated exam:** draft generated in the worker with 2 MCQ (2 pts) +
    1 True/False (1 pt) + 1 essay (5 pts), title “اختبار: الدرس الأول:
    التوحيد والصلاة”; draft was absent from the student list until
    `/exams/{id}/draft/publish`. Exam result mode was set to `after_publish`;
    the student saw an ordinary published exam (no status/AI fields), submitted
    (auto score hidden until publish), teacher graded the essay 5/5 (attempt
    8/10) and published results; the student then saw 8/10 published.
  - **Log gate (clean window):** zero `H12`/`H13`/`H15`/`H18`, zero
    `status=5xx` router lines, zero `app[web.*]`/`app[worker.*]`
    `ERROR`/`Traceback`/`CRITICAL`/`Failed to send` lines. Worker startup/alert
    warnings unrelated to errors did not match the gate.
  - **Cleanup/baseline:** deleted the probe course (1), probe student (1), the
    2 smoke-only provider keys, 74 `llm_usage_log` rows, 13 targeted Redis
    keys, collection `course_<hex>` and the R2 object. Final counts returned to
    the pre-key baseline: 27 public tables, `users=1` (seeded admin),
    `alembic_version=1`, head `d0f94fe604bb`, all other 25 tables 0, Qdrant
    collections `[]`, R2 `courses/` keys `[]`. Worker remains at 1; smoke-only
    test provider keys were removed from the vault (empty until permanent
    keys are added); the operator revokes the external test tokens after
    handoff.
  - **`/code-review` (Standards + Spec, diff `1db4d36` → working tree):**
    findings fixed: missing review record (this note); `docs/architecture.md`
    status field corrected to `exams.show_result`; `_close_chat_model`
    extended to close OpenRouter SDK clients too with Groq/OpenRouter
    regression tests; Celery reload test wrapped in `try/finally`;
    runbook §11.4 now states an unpaced 429 aborts before `record_eval_run`;
    runbook §11.6 cleanup now deletes smoke-only key usage rows by key id,
    restores vault counters in a quiet window, and no longer globally deletes
    Celery result keys; cleanup wording aligned with the live run. Judgement
    calls deferred with reason: (1) `LessonManage` requires a refresh to show
    transcription progress (existing ticket-02 UI contract; this is a
    verification slice, no UI feature changes); (2) `docs/architecture.md`
    and `.env.example` expanded beyond the runbook (justified documentation
    sync so the architecture and config inventory match the shipped
    worker/Qdrant runtime); (3) glossary terms appear lowercased/plural in
    prose (existing docs style; terms match `CONTEXT.md` conceptually, no
    synonym drift). Final verification after review fixes: backend suite
    359 passed on Postgres, `ruff check .` clean, `ty check app` and
    `ty` on all changed files clean. Production still runs `fb49401`; the
    review follow-up code/test/docs edits are uncommitted pending an explicit
    commit instruction.
