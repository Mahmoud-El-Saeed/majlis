# Majlis — Architecture, Structure & ERD

Companion to `.scratch/majlis-v1/spec.md`, `CONTEXT.md`, and `docs/adr/`. Ticket 01 builds from this file.

## 1. Production architecture (tickets 25–26)

```mermaid
flowchart LR
    Student([Student browser]) --> CF[Cloudflare edge<br/>TLS + CDN + HSTS]
    Teacher([Teacher browser]) --> CF
    Admin([Admin]) --> CF
    CF --> Pages[Cloudflare Pages<br/>React 19.3 static SPA<br/>majlis.elsaeed.dev]
    CF --> Heroku[Heroku router + web dyno<br/>api.majlis.elsaeed.dev]
    Heroku --> API[FastAPI async API]
    API --> PG[(Heroku Postgres<br/>metadata + transcripts + vault + chat)]
    API --> RD[(Heroku Key-Value Store<br/>rate-limit + cache + rotation ptr + Celery broker)]
    API --> R2[(Cloudflare R2<br/>private audio bucket)]
    API --> QD[(Qdrant Cloud<br/>per-course RAG chunks, ADR-0017)]
    API --> LLMs[Groq / OpenRouter / Gemini<br/>via key vault]
    API --> SMTP[Resend SMTP prod<br/>Mailpit in dev]
    RD --> Worker[Heroku worker dyno<br/>Celery worker, ADR-0016/0017]
    Worker --> PG
    Worker --> R2
    Worker --> QD
    Worker --> LLMs
```

Rules: browsers never touch R2/Postgres directly — every byte goes through presigned URLs (uploads) or signed playback URLs (streaming) after API membership checks. Neither the API nor worker dyno stores media bytes long-term (transcription chunks are temporary local files, ADR-0016).

The SPA is published to Pages by `.github/workflows/pages-deploy.yml` on every push to `main` (ADR-0013); the API and Celery worker ship to Heroku from `heroku.yml` as separate `web` and `worker` process types (ADR-0012/0016/0017). Postgres is backed up daily by Heroku PGBackups, with restores rehearsed into a scratch database (ADR-0014); operator commands live in `docs/ops/runbook.md`. The compose stack below is the local/development parity unit, not the production target; it additionally runs Redis, Qdrant and a worker service for local parity (ADRs 0016–0017).

## 2. Docker Compose topology (ticket 01)

Services: `api`, `worker`, `frontend`, `postgres`, `qdrant`, `redis`, `reverse-proxy`, plus `mailpit` as dev SMTP. The Celery worker runs transcription, correction, passage mapping, indexing and exam generation (ADR-0016/0017/0021). Volumes only for database data (Postgres, Redis, Qdrant); media lives in R2. Single private R2 bucket, prefix `courses/{course_id}/lessons/{lesson_id}/`.

## 3. Backend structure (per fastapi-templates skill)

```
backend/
├── app/
│   ├── api/v1/endpoints/
│   │   ├── auth.py          # signup/verify/login/refresh/reset + me
│   │   ├── users.py         # admin: teacher invites, bans
│   │   ├── courses.py       # series CRUD (optional single book, kind fixed at creation)
│   │   ├── lessons.py       # lesson CRUD + audio refs + transcription status
│   │   ├── enrollment.py    # codes generate/trace/revoke + join + approve/reject/block
│   │   ├── uploads.py       # presigned PUT issue + confirm/verify + playback URLs
│   │   ├── exams.py         # exam + question bank CRUD (authoring)
│   │   ├── attempts.py      # take/submit/auto-grade
│   │   ├── grades.py        # essay grading + gradebook + CSV
│   │   ├── keys.py          # admin vault CRUD + usage log
│   │   ├── knowledge.py     # passages/explanation links + RAG eval gate + chat
│   │   ├── lesson_captions.py  # caption track read/edit
│   │   └── chat.py          # per-course chat over RAG core
│   ├── core/                # config, security (JWT/Fernet), database, rate-limit, queues
│   ├── models/              # SQLAlchemy models (one module per aggregate)
│   ├── schemas/             # Pydantic request/response per endpoint
│   ├── services/            # business logic (enrollment, grading, rotation, RAG/chat incl. optional bounded LangGraph agent loop, ADR-0022, exam generation)
│   ├── worker/              # Celery app + transcription/knowledge/exam-generation tasks
│   ├── repositories/        # data access per aggregate
│   └── main.py              # app entry, lifespan, middleware, router
├── tests/                   # behavior tests per seam (fakes at R2/LLM boundary)
├── alembic/                 # migrations
└── pyproject.toml           # uv + ruff config
```

## 4. Frontend structure (React 19.3 + bun; Pages in production, own nginx container in compose)

```
frontend/
├── src/
│   ├── pages/               # login/signup/verify, student dashboard, teacher dashboard, admin
│   ├── features/            # auth, courses, lessons (audio player), media (playback position), enrollment, exams, grades, chat
│   ├── components/          # shared RTL UI primitives
│   └── api/                 # typed client for the v1 endpoints
├── public/_headers          # Pages response policy, pinned to infra/nginx.conf by src/pages-deploy.test.ts
└── …                        # bun project files
```

Arabic-first RTL throughout, responsive down to phone sizes, no native app in V1. `VITE_API_URL` is baked at build time: the absolute Heroku API origin for Pages, same-origin `/api/v1` for compose (ADR-0013).

## 5. ERD (Postgres; Qdrant collections mirror lesson transcripts and passages)

```mermaid
erDiagram
    users ||--o{ teacher_invites : creates
    users ||--o{ courses : teaches
    users ||--o{ enrollments : holds
    users ||--o{ attempts : sits
    users ||--o{ llm_api_keys : manages
    users ||--o{ rag_eval_runs : creates
    users ||--o{ chat_sessions : owns
    users ||--o{ exam_generations : requests
    courses ||--o{ lessons : contains
    courses ||--o{ course_attachments : has
    lessons ||--o{ lesson_attachments : has
    lessons ||--o{ caption_segments : has
    lessons ||--o{ book_passages : has
    courses ||--o{ enrollment_codes : issued_for
    courses ||--o{ exams : assessed_by
    courses ||--o{ enrollments : has
    courses ||--o{ rag_eval_runs : evaluated_by
    courses ||--o| rag_quality_gates : gated_by
    courses ||--o{ chat_sessions : has
    courses ||--o{ exam_generations : generates
    lessons ||--o{ exams : scoped_to
    book_passages ||--o{ explanation_links : linked_by
    caption_segments ||--o{ explanation_links : explained_in
    rag_eval_runs ||--o{ rag_eval_results : contains
    chat_sessions ||--o{ chat_messages : contains
    courses {
        uuid id PK
        text title
        text description_NULL
        text book_title_NULL
    }
    course_attachments {
        uuid id PK
        uuid course_id FK
        text title
        text file_key_NULL
        bool is_main_book
    }
    lesson_attachments {
        uuid id PK
        uuid lesson_id FK
        text title
        text file_key_NULL
    }
    lessons {
        uuid id PK
        uuid course_id FK
        text title
        text description_NULL
        timestamptz lesson_date_NULL
        int pages_from_NULL
        int pages_to_NULL
        text audio_key_NULL
        text media_type
        text transcript_voice
        text transcript_raw
        text transcript_book
        text transcription_status
        text passage_status
        text index_status
        text status
    }
    caption_segments {
        uuid id PK
        uuid lesson_id FK
        int position
        int start_ms
        int end_ms
        text text
    }
    book_passages {
        uuid id PK
        uuid lesson_id FK
        int position
        text text
        int page_from_NULL
        int page_to_NULL
    }
    explanation_links {
        uuid id PK
        uuid passage_id FK
        uuid caption_segment_id FK
        text source
    }
    enrollment_codes {
        uuid id PK
        uuid course_id FK
        text code
        timestamptz expires_at
        int max_uses
        int uses
        bool revoked
    }
    enrollments {
        uuid id PK
        uuid user_id FK
        uuid course_id FK
        text status
    }
    rag_eval_runs {
        uuid id PK
        uuid course_id FK
        uuid created_by FK
        timestamptz created_at
        text pipeline_version_NULL
    }
    rag_eval_results {
        uuid id PK
        uuid run_id FK
        int position
        text question
        text answer_NULL
        bool refused
        jsonb citations
        text verdict
        text note_NULL
    }
    rag_quality_gates {
        uuid course_id PK
        text status
        text pipeline_version_NULL
        uuid graded_by FK_NULL
        timestamptz graded_at_NULL
        timestamptz updated_at
    }
    chat_sessions {
        uuid id PK
        uuid user_id FK
        uuid course_id FK
        text title
        timestamptz created_at
        timestamptz updated_at
    }
    chat_messages {
        uuid id PK
        uuid session_id FK
        int position
        text role
        text text
        bool refused
        jsonb citations
        text pipeline_version
        timestamptz created_at
    }
    chat_daily_usage {
        uuid user_id PK
        uuid course_id PK
        date day PK
        int attempted
    }
    exam_generations {
        uuid id PK
        uuid course_id FK
        uuid created_by FK_NULL
        text title_NULL
        text scope
        jsonb lesson_ids
        jsonb specs
        text difficulty
        text example_questions_NULL
        text language
        text status
        text error_NULL
        uuid job_id
        uuid exam_id FK_NULL
        timestamptz created_at
        timestamptz completed_at_NULL
    }
    exams {
        uuid id PK
        uuid course_id FK
        uuid lesson_id FK_NULL
        text title
        int attempts_limit
        int duration_minutes_NULL
        timestamptz open_at_NULL
        timestamptz close_at_NULL
        int pass_score
        text show_result
        text status
    }
    exams ||--o{ questions : has
    exams |o--o{ exam_generations : produced_as
    questions {
        uuid id PK
        uuid exam_id FK
        text type
        text prompt
        jsonb options_NULL
        int correct_index_NULL
        bool correct_answer_NULL
        int max_score
        int position
    }
    attempts {
        uuid id PK
        uuid exam_id FK
        uuid user_id FK
        int score
        bool published
    }
    attempts ||--o{ attempt_answers : contains
    llm_api_keys {
        uuid id PK
        text provider
        text encrypted_key
        text key_hint
        int weight
        bool is_active
        int quota_NULL
        timestamptz last_used_at_NULL
        timestamptz cooldown_until_NULL
        timestamptz created_at
    }
    llm_key_daily_usage {
        uuid key_id PK
        date day PK
        int attempted
    }
    llm_api_keys ||--o{ llm_usage_log : produces
    llm_api_keys ||--o{ llm_key_daily_usage : tracks
```

Status enums: `enrollments.status` = pending/approved/rejected/blocked; `lessons.status` = pending/processing/ready; `lessons.transcription_status` / `passage_status` / `index_status` = pending/processing/ready/failed; `exams.status` = draft/published; `exams.show_result` = immediate/after_publish; `explanation_links.source` = ai_proposed/teacher; `verdict`/`rag_quality_gates.status` = pending/passed/failed (effective gate can read `stale` when pipeline versions differ); `exam_generations.status` = processing/ready/failed (scope lesson/lessons/course, difficulty easy/medium/hard); `chat_messages.role` = user/assistant; `llm_usage_log.purpose` includes `chat_grade` for the agent's fused grading call; `llm_provider` includes `groq`/`openrouter`/`gemini`/`experientiallabs` (`langchain-openai` against the configured OpenAI-compatible base URL). Gradebook is a read projection over attempts, not a table. RAG chunks live in Qdrant (metadata: lesson_id, course_id, pages, passage/segment IDs, source_type voice|book), not Postgres; a course's chat opens only when its recorded quality gate matches the serving pipeline version.

## 6. Key flows

- **Upload & transcription:** API presigned PUT → browser → R2 → client confirm → API verify → lesson media ready; confirm enqueues Celery transcription (ADR-0016) → worker Whisper raw → correction → captions + RAG source (teacher can retry a failed job).
- **Knowledge:** book transcript → book passages → AI-proposed explanation links → teacher review; worker indexes voice + reviewed book chunks into Qdrant (ADR-0017); admin RAG eval grading records the per-course gate (pass rate) for the serving pipeline version.
- **Chat:** per-course chat over the gated RAG core → cited answers, Redis cache and daily quota; sessions/messages persisted in Postgres. An optional bounded LangGraph agent loop (`services/chat_agent.py`, ADR-0022) is selected by `CHAT_AGENT_MODE` (`off` default one-shot, `shadow` eval-CLI only, `on` serves the agent after a three-arm eval win and per-course gate re-pass).
- **Exam:** author (07) or AI-generate (05: Celery + LangGraph StateGraph, ADR-0021) → draft → publish draft → take + auto-grade (08) → manual grade + publish results (09).
- **Enroll:** code → pending → teacher approve/reject/block.
