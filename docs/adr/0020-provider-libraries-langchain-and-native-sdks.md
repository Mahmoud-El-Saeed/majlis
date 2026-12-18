# ADR-0020: Provider libraries — LangChain for chat, native SDKs for Whisper and embeddings

Status: accepted

## Context

Tickets 01–02 hand-rolled the provider HTTP with `httpx`: an OpenAI-compatible
client for Groq/OpenRouter chat and correction, multipart Whisper calls, and a
Gemini `embedContent` probe whose vector was discarded. Every new provider
surface (structured output for passage mapping and answers, embeddings for
RAG, the LangGraph exam workflow in ticket 05) would otherwise mean more
hand-rolled request/response/error handling per provider.

## Decision

- **Chat** (probe, correction, passage linking, answers, exam generation):
  the maintained LangChain integrations — `langchain-groq` (`ChatGroq`),
  `langchain-openrouter` (`ChatOpenRouter`, built on the official OpenRouter
  SDK) and `langchain-openai` (`ChatOpenAI`) for the OpenAI-compatible
  Experiential Labs endpoint (`EXPERIENTIALLABS_BASE_URL`). Structured output
  is Pydantic-first via `with_structured_output` (tool-calling), never
  "please reply with JSON" prompt parsing.
- **Whisper transcription**: the native `groq` SDK (`AsyncGroq`), because
  `langchain-groq` has no speech-to-text surface.
- **Gemini embeddings**: the native `google-genai` SDK (`client.aio.models.embed_content`),
  not `langchain-google-genai` — embeddings stay off the LangChain interface.
- The internal seam is unchanged: `ProviderClient.call(ProviderOp, key)` behind
  the vault (`call_with_key`). All SDK clients are built per attempt with the
  vault-decrypted key and `max_retries=0`, so one vault attempt is exactly one
  provider attempt (quota reservation and usage logging stay truthful).
  `ChatOpenRouter`'s timeout is milliseconds; adapters convert.
- Libraries are pinned in `pyproject.toml` (`langchain-groq`, `langchain-openrouter`,
  `langchain-openai`, `langchain-core`, `groq`, `google-genai<3` — v3 changes
  transport/API defaults, so the cap is deliberate).

## Consequences

- New provider features (structured output, provider routing on OpenRouter)
  arrive with the libraries instead of bespoke HTTP.
- Error classification is duck-typed across the SDK exception families
  (status-code based), redacted before logging, as before.
- ADR-0003/0006/0019 are otherwise unchanged: keys stay encrypted in Postgres,
  models stay configuration, decrypt only in worker/API memory paths already
  sanctioned.
