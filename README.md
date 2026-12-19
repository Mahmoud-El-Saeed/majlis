<p align="center">
  <img src="docs/assets/majlis-logo.svg" alt="Majlis logo" width="120" height="120">
</p>

<h1 align="center">Majlis · مجلس</h1>

<p align="center">
  <strong>A private, Arabic-first learning circle platform</strong><br>
  Lessons, exams, and cited AI answers grounded in the sheikh's own transcripts.
</p>

<p align="center">
  <img alt="Python 3.14" src="https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.141-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black">
  <img alt="PostgreSQL 18" src="https://img.shields.io/badge/PostgreSQL-18-4169E1?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="Qdrant" src="https://img.shields.io/badge/Qdrant-vectors-DC244C?style=flat-square">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white">
  <img alt="MIT License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square">
</p>

<p align="center">
  <a href="https://majlis.elsaeed.dev"><strong>Live app: majlis.elsaeed.dev</strong></a>
</p>

Majlis (مجلس) gives one sheikh and his students a single organized home for a study circle (حلقة): audio lessons with transcripts and captions, handouts and book PDFs, configurable exams with a gradebook, and a per-course assistant that answers only from what the sheikh actually taught — with citation to lesson title and pages.

![Majlis landing page](docs/screenshots/landing.png)

## Contents

- [Who it is for](#who-it-is-for)
- [Features](#features)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Prerequisites](#prerequisites)
- [Configuration](#configuration)
- [Run locally](#run-locally)
- [Tests and lint](#tests-and-lint)
- [Deployment](#deployment)
- [Project status](#project-status)
- [Documentation](#documentation)
- [License](#license)

## Who it is for

- **Admin (the developer):** invites teachers, migrates old content, manages the encrypted LLM key vault, can platform-ban.
- **Sheikh (Teacher):** owns **Courses** (lesson series, optionally built around one book), generates temporary **Join codes**, approves or rejects **Pending** students, uploads lesson recordings, reviews captions and AI-drafted exams, and grades essays.
- **Student:** signs up with email verification, joins a **Circle** only by code plus sheikh approval, listens to lessons, takes exams, and asks the course assistant questions.

## Features

### Enrollment & identity

- Invite-only teacher accounts; public student signup with email verification, JWT sessions, and password reset.
- Per-course join codes (expiring, limited uses, revocable, traceable) with a pending → approved / rejected / blocked lifecycle.
- Role is a capability level, not a partition: inviting an existing student promotes the same account to teacher; enrollment trust stays per course.

### Content library

- **Course** = lesson series (سلسلة دروس) with an optional single **Book**; **Lesson** = one recording session (درس) with optional pages range.
- Audio-only V1 recordings uploaded directly from the browser to private object storage via presigned URLs; streamed with byte-range support.
- Automatic Arabic transcription (Whisper large-v3) in a background worker, producing raw and corrected transcripts plus a timed **Caption track** students can read while listening.
- Lesson handouts (PDF or images) and course-level PDFs (one designatable as the main book), 100 MB per file.

### Assessment

- **Exams** scoped to a course or a single lesson, with attempts limit, duration, open/close window, pass score, and result visibility (immediate or after publish).
- MCQ, True/False, and essay questions; objective questions auto-score on submit, essays wait for teacher grading with feedback.
- Draft answers autosave during an attempt; timer resumes on return. Per-course **Gradebook** with CSV export.
- AI **Generated question sets** drafted from course transcripts, reviewed and published by the teacher as an ordinary exam.

### Knowledge & chat

- **RAG core** indexes the corrected voice transcript and book passages from Postgres into one Qdrant collection per course.
- Per-course chat with persisted sessions, citations (lesson title + pages), daily quota, answer caching, and a clear "not explained in lessons" refusal.
- **Key vault:** provider API keys are Fernet-encrypted in Postgres, chosen least-recently-used with rotation on rate-limit/server errors, and logged per call.

![Lesson player with captions](docs/screenshots/lesson.png)

![Course chat with citations](docs/screenshots/chat.png)

## Architecture

![Majlis conceptual architecture](docs/diagrams/architecture.svg)

The React SPA talks only to the FastAPI API. Browsers never touch storage or databases directly: uploads use short-lived presigned URLs and playback uses signed URLs after membership checks. A Celery worker handles transcription, passage indexing, caption rendering, and AI exam generation, calling external AI providers through the key vault.

For the full production topology, backend/frontend structure, and ERD, see [`docs/architecture.md`](docs/architecture.md). The diagram source is [`docs/diagrams/architecture.excalidraw`](docs/diagrams/architecture.excalidraw).

## Tech stack

| Layer | Choices |
| --- | --- |
| Frontend | React 19.3, TypeScript, Vite, Tailwind CSS 4, TanStack Query, Motion, Bun; Arabic-first RTL and responsive down to phone sizes |
| Backend | Python 3.14, FastAPI (async), SQLAlchemy async, Alembic, Pydantic, uv, Ruff, ty |
| Background work | Celery worker with Redis broker; ffmpeg audio chunking; LangGraph workflows |
| Data | PostgreSQL 18 (metadata, transcripts, vault, chat), Redis 8 (cache, rate limits, broker), Qdrant (per-course vectors) |
| Storage | Private S3-compatible object storage (Cloudflare R2 in production) |
| AI | Groq Whisper large-v3 (transcription), Groq / OpenRouter / Gemini via encrypted key vault, LangChain + LangGraph |
| Testing | pytest + httpx against real Postgres, Vitest + Testing Library, Playwright end-to-end |
| Packaging & deploy | Docker Compose for local parity; Cloudflare Pages for the SPA and a container stack for API + worker in production |

## Project structure

```
backend/            FastAPI app, Alembic migrations, Celery worker, tests, evaluation scripts
frontend/           React SPA, RTL Arabic UI, Vitest and Playwright suites
docs/               Architecture, ADRs, operator runbook, diagrams, screenshots
infra/              Docker Compose stack and reverse-proxy config
.github/workflows/  Frontend build, test, and production deploy workflow
CONTEXT.md          Domain glossary — canonical terms used across the repo
```

## Prerequisites

| Requirement | Needed for |
| --- | --- |
| Docker with Compose v2 | Building and running the full local stack (API, worker, frontend, Postgres, Redis, Qdrant, Mailpit, nginx) |
| uv | Managing Python dependencies and running backend commands and tests |
| Bun 1.4.2 | Installing frontend dependencies, dev server, build, and tests |
| PostgreSQL 18 | The application database; the backend test suite also expects a `majlis_test` database |
| S3-compatible bucket | Private media storage for recordings and attachments via presigned URLs |
| ffmpeg | Audio normalization and chunking for transcription in the worker |

## Configuration

All backend settings are environment variables; the complete reference lives in [`backend/.env.example`](backend/.env.example).

| Group | What it controls |
| --- | --- |
| App & security (`APP_ENV`, `SECRET_KEY`, `JWT_*`, token expiries, `FRONTEND_URL`, `CORS_ORIGINS`) | Runtime mode, JWT signing and lifetimes, allowed frontend origins |
| Database & Redis (`DATABASE_URL`, `DATABASE_SSL_REQUIRED`, `REDIS_URL`, `REDIS_SSL_CERT_REQS`) | Postgres and Redis connection URLs and TLS behavior |
| Email & bootstrap admin (`SMTP_*`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`) | Outgoing verification/reset/invite mail and first-admin seeding |
| Rate limits (`RATE_LIMIT_*`) | Throttling buckets and trusted-proxy client-IP resolution |
| Enrollment defaults (`CODE_*`, `INVITE_TOKEN_EXPIRE_HOURS`) | Join code length, expiry, usage caps, and active-code limits |
| Object storage (`S3_*`, `ATTACHMENT_MAX_FILE_BYTES`) | Private bucket credentials, presigned upload/playback lifetimes, attachment cap |
| Vault & model config (`MASTER_ENCRYPTION_KEY`, `LLM_*`, `GROQ_*`, `OPENROUTER_*`, `EXPERIENTIALLABS_*`, `GEMINI_EMBEDDING_MODEL`) | Fernet master key, key rotation/timing, and model names per provider and workload |
| Transcription & captions (`TRANSCRIBE_*`, `FFMPEG_BIN`, `FFPROBE_BIN`, `CORRECTION_*`, `CAPTIONS_CACHE_TTL_SEC`) | Whisper transcription, audio chunking, transcript correction, caption cache |
| RAG & chat (`QDRANT_*`, `RAG_*`, `EMBEDDING_*`, `PASSAGE_*`, `CHAT_*`, `RATE_LIMIT_UPLOAD_PER_MIN`) | Vector store, chunking/retrieval, quotas, cache, and the bounded agent loop |
| AI exam generation (`EXAM_GENERATION_*`) | Provider, model, question caps, and source limits for generated question sets |

Provider API keys (Groq, Gemini, OpenRouter, Experiential Labs) are not environment variables — they live encrypted in the Postgres vault (Admin → Vault); `MASTER_ENCRYPTION_KEY` is the only provider-related secret in the environment.

## Run locally

Requirements: Docker with Compose v2, plus an S3-compatible bucket (see [Prerequisites](#prerequisites)) and an ffmpeg-equipped worker image.

```bash
cp backend/.env.example infra/.env
# Edit infra/.env: set S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY,
# S3_BUCKET, MASTER_ENCRYPTION_KEY, ADMIN_EMAIL, and ADMIN_PASSWORD.
docker compose -f infra/docker-compose.yml up --build
```

- App: <http://localhost:8080>
- API: <http://localhost:8000>
- Mailpit (local SMTP inbox): <http://localhost:8025>
- Qdrant: <http://localhost:6333>

AI features need provider API keys added in the app's Admin → Vault screen (Groq, Gemini, and optionally OpenRouter); no provider keys belong in `.env`.

### Tests and lint

```bash
# Backend — runs against Postgres, never SQLite; needs a database named majlis_test
# (override with TEST_DATABASE_URL).
cd backend
uv sync
uv run pytest
uv run ruff check

# Frontend
cd frontend
bun install
bun run lint
bun run test
bun run e2e
```

## Deployment

- **API + worker:** one shared container image and one shared environment. Alembic migrations run in the release phase (`alembic upgrade head`) before any web or worker process starts.
- **Frontend:** a static build deployed by CI on every push to `main` (`.github/workflows/pages-deploy.yml`).
- **Ordering:** deploy the API before the frontend so the backend is ready for the new UI. Schema changes follow expand-then-contract across two deploys: first ship additive, backward-compatible changes, then remove the old shape once the cutover is complete.

## Project status

Majlis is live at [majlis.elsaeed.dev](https://majlis.elsaeed.dev) and in use for a private study circle. Shipped:

- Identity, invitations, join codes, approvals, and per-course bans
- Courses, lessons, direct audio uploads, automatic transcription, captions, and attachments
- Exams, attempts, essay grading, gradebook, and AI-drafted question sets
- Per-course RAG chat with citations, quotas, and an admin evaluation gate

Roadmap (V2): video recordings and transcoding, teacher self-upload UI beyond admin, and multi-organization support.

## Documentation

- [CONTEXT.md](CONTEXT.md) — domain glossary and canonical terms
- [.scratch/majlis-v1/spec.md](.scratch/majlis-v1/spec.md) — product spec and behavior contracts
- [docs/architecture.md](docs/architecture.md) — production architecture, module layout, ERD
- [docs/adr/](docs/adr/) — architecture decision records
- [docs/ops/runbook.md](docs/ops/runbook.md) — production operations runbook

## License

[MIT](LICENSE) © 2026 Mahmoud El-Saeed
