# ADR-0019: Model names are configuration, not vault data

Status: accepted

## Context

ADR-0003/0006 put a free-text `model` on every `llm_api_keys` row: the admin
typed a model name per credential, and call sites used `key.model`. In
practice the same model string was duplicated across rows (with typos
possible per row), and changing a model meant editing every key row — even
though a provider credential works for every model its provider offers, and
the model a call needs is a property of the workload (light correction vs
long-context generation vs embedding), not of the credential. Ticket 02
already kept the Whisper model in configuration (`TRANSCRIBE_MODEL`) for
exactly this reason.

## Decision

- `llm_api_keys` carries only the provider and the encrypted credential
  (plus weight/quota/active/cooldown). The `model` column is dropped.
- Model names are deployment configuration, resolved per provider and
  workload role at call time (`llm_key_service.model_for`):
  `GROQ_FAST_MODEL`, `GROQ_STRONG_MODEL`, `OPENROUTER_FAST_MODEL`,
  `OPENROUTER_STRONG_MODEL`, `EXPERIENTIALLABS_FAST_MODEL`,
  `EXPERIENTIALLABS_STRONG_MODEL`, `GEMINI_EMBEDDING_MODEL`. The OpenAI-compatible
  Experiential Labs endpoint adds its base URL as deployment config too
  (`EXPERIENTIALLABS_BASE_URL`), not vault data. Strong models default to
  empty (unset) until the generation tickets (04/05) need them; resolving
  an unconfigured combination is a configuration error, never an empty model
  sent upstream. Whisper is not part of `model_for`: the transcription call
  site reads the existing `TRANSCRIBE_MODEL` setting directly, as it did
  before this ADR.
- `llm_usage_log.model` is unchanged: it records the model actually called,
  which is the audit trail, not configuration.

This supersedes the per-key model clauses of ADR-0003 ("provider, model,
Fernet-encrypted key…") and ADR-0006 ("Provider/model per key is data");
their other clauses (encrypted vault, rotation, no provider secrets in
`.env`) stand.

## Related conflict flagged — ADR-0018

ADR-0018 allowed API-process decryption of a key **for ticket 01 only** and
required removing it in ticket 02. The admin probe still decrypts in the API
process today, because it is an interactive in-request action (press test →
classified result in the same HTTP response) with no worker round-trip; all
worker paths (transcription, future generation) decrypt in the worker.
Extending ADR-0018's exception beyond ticket 01 is flagged here rather than
silently broadened in the spec: the spec's vault clause now names the probe
exception explicitly.

## Consequences

- Changing a model is one config change (plus the dyno restart any config
  change implies on Heroku) instead of editing every key row.
- All keys of a provider serve the same configured model per role; running
  two different strong models from one provider at once is no longer
  possible without a config change. Acceptable today: roles, not keys,
  choose models.
- The Vault UI no longer asks for a model name when adding a key; the probe
  tests the configured model the production path will actually use.
