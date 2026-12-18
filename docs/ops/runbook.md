# Production operator runbook

Scope: Heroku app `majlis-elsaeed-api` (eu, container stack) running `web`
and `worker` dynos from the same image, Heroku Postgres
`postgresql-fluffy-87504` (`DATABASE_URL`, essential-0), Heroku Key-Value Store
(`REDIS_URL`, mini; app cache/limits and Celery broker/result backend), Qdrant
Cloud (`QDRANT_URL` + `QDRANT_API_KEY`, ADR-0017), R2 bucket `majlis`, and the
SPA at `https://majlis.elsaeed.dev` (Cloudflare Pages, ADR-0013). This file
covers deploy, rollback, bootstrap, backups, restore, rotation, scaling, the
core ship smoke (§10) and the AI pipeline operations/smoke (§11); the
architecture is in `docs/architecture.md` and the decisions in `docs/adr/`.

Never commit secrets or database dumps. All commands below are run by an
operator with Heroku access to the app. Use `-a majlis-elsaeed-api` on every
Heroku command (shown once below, omitted later).

## 1. Access and configuration

```bash
heroku login
heroku ps -a majlis-elsaeed-api
heroku config -a majlis-elsaeed-api --json | jq -r 'keys[]'   # names only
heroku config:get ADMIN_EMAIL -a majlis-elsaeed-api            # value, deliberately
heroku logs --tail -a majlis-elsaeed-api
```

Config vars: `APP_ENV=prod`, `FRONTEND_URL`, `CORS_ORIGINS`,
`RATE_LIMIT_CLIENT_IP_SOURCE=xff_rightmost`, `DATABASE_SSL_REQUIRED=1`,
`REDIS_SSL_CERT_REQS=none`, `S3_*`, `SECRET_KEY`, `MASTER_ENCRYPTION_KEY`,
`ADMIN_EMAIL`, `ADMIN_PASSWORD`, `SMTP_*` (see §7), the AI pipeline vars
`QDRANT_URL`, `QDRANT_API_KEY` (infra secrets, not vault keys),
`GROQ_STRONG_MODEL`, and the model/limit vars from `backend/app/core/config.py`
(`GROQ_FAST_MODEL`, `OPENROUTER_FAST_MODEL`, `OPENROUTER_STRONG_MODEL`,
`EXPERIENTIALLABS_BASE_URL`, `EXPERIENTIALLABS_FAST_MODEL`,
`EXPERIENTIALLABS_STRONG_MODEL`, `GEMINI_EMBEDDING_MODEL`, `TRANSCRIBE_*`,
`CORRECTION_*`, `RAG_*`, `CHAT_*`, `CHAT_AGENT_*`, `EXAM_GENERATION_*`).
`DATABASE_URL` and `REDIS_URL` are attached by Heroku.
Provider API keys (Groq, Gemini, optional OpenRouter/Experiential Labs) live
only in the encrypted vault (Admin → Vault), never in config vars or the repo.
`MASTER_ENCRYPTION_KEY` is generated as a Fernet key and is the only
provider-related env secret:

```bash
# Generate a fresh key (first-time setup only; see §7 for rotation).
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Config changes restart both the web and worker dynos, interrupting any
in-flight Celery job; a release command (`alembic upgrade head`) runs first,
and a failing release keeps the previous version live. Both `web` and `worker`
share the same config vars and image.

**Secret hygiene:** `heroku releases:info` prints the release's config vars,
including secret values, to the terminal. Do not paste its raw output into
tickets or chat. Use a filtered form instead:
`heroku releases:info vNN --json | jq '{version, status, description, eligible_for_rollback}'`.

## 2. Deploy

There are two independent deploy paths; one does not trigger the other.
`main` is the only environment — there are no previews (ADR-0013).

**Backend (API + worker → Heroku).** Push the commit to the `heroku` remote.
Heroku builds one `backend/Dockerfile` image for both `web` and `worker`,
creates a release, and runs `alembic upgrade head` in a fresh one-off dyno
before booting any web dyno. A non-zero release exits and the previous release
keeps serving. The worker is a separate process type; scaling is per app, not
per push: on a fresh app or after a release that first adds `worker`, scale it
once. Later releases restart an already-running worker.

```bash
git status --short
heroku pg:backups:capture -a majlis-elsaeed-api   # before risky AI migrations
git push heroku main
heroku releases | head -5
heroku releases:info vNN --json | jq '{version, status, description, eligible_for_rollback}'
heroku releases:output vNN                  # release-phase output (migrations)
heroku ps -a majlis-elsaeed-api
heroku ps:scale worker=1 -a majlis-elsaeed-api      # first time / after adding worker
heroku run --no-tty -a majlis-elsaeed-api -- celery -A app.worker.celery_app:celery_app inspect ping
heroku logs --tail --no-color -a majlis-elsaeed-api   # watch both web and worker
curl -s -o /dev/null -w '%{http_code}\n' https://api.majlis.elsaeed.dev/health   # 200
curl -s -o /dev/null -w '%{http_code}\n' https://majlis.elsaeed.dev/             # 200
```

The current Alembic head is `2768b127098d` (`heroku run alembic current` must
match `alembic heads` in the deployed image). The worker uses the same
`REDIS_URL` as broker/result backend and the same Postgres/Qdrant/R2/vault
config as `web`; it has no HTTP health endpoint, so verify it with
`heroku ps` (`worker.1: up`), `celery inspect ping`, and worker log lines.

**Frontend (SPA → Cloudflare Pages).** Pushing to `origin/main` starts
`.github/workflows/pages-deploy.yml`. It runs lint, tests and
`tsc -b && vite build`, checks `dist/_headers`, then Direct-Uploads `dist/`
with Wrangler 4.167.0. `VITE_API_URL` is baked in at build time. Any failed
step stops before publish, so the previous production deployment keeps
serving. The job needs only `CLOUDFLARE_API_TOKEN` (Pages: Edit) and
`CLOUDFLARE_ACCOUNT_ID` as GitHub secrets; neither touches DNS or R2.

```bash
git push origin main
gh run list --workflow=pages-deploy.yml --limit 3
gh run watch <run-id> --exit-status
curl -sI https://majlis.elsaeed.dev | grep -iE 'cache-control|content-security-policy'
```

**Order:** deploy the backend first, then the frontend, so a browser never
asks for an API field the old backend lacks. Schema changes must be
expand/contract across two deploys; put the app in maintenance mode for a
risky migration (§8). Every push to `main` publishes the SPA, including
backend-only commits — that is deliberate, because the header contract test
must run against both sources of the policy.

## 3. Rollback

Prefer a forward fix. Heroku rollback restores the old slug but does **not**
reverse database migrations, and it re-runs the release phase against the
current database.

```bash
heroku releases
heroku releases:info vNN --json | jq '{version, status, description, eligible_for_rollback}'
heroku releases:rollback vNN
heroku releases
curl -s -o /dev/null -w '%{http_code}\n' https://api.majlis.elsaeed.dev/health   # 200
```

Caveats, in order of importance:

- A rollback creates a **new** release and runs `alembic upgrade head` again.
  It does not downgrade the schema. Only roll back to a release whose Alembic
  head matches the live head; check with `heroku run alembic current`. If the
  database is ahead, the old slug may not even contain the newer revision
  file, so the release phase fails and the rollback is refused.
- For a destructive or forward-only migration, restore a backup (§6) instead
  of rolling back code, then deploy the corrected version.
- Config changes are part of a release. Rolling back v22 (which added the
  `SMTP_*` vars) to v21 would also drop the mail configuration and break
  verification/reset/invite email. Re-apply the config after such a rollback,
  or simply fix forward.
- **AI boundary (v24 onward):** the pre-AI code (`1e19831`, release v23 and
  earlier) has no `worker` process type, no ffmpeg in its image and no AI
  migrations. After
  the database reaches `2768b127098d`, `heroku releases:rollback v23` runs the
  old image's `alembic upgrade head`, cannot find revision `2768b127098d`, and
  the release (or rollback) is refused. Prefer a forward fix. If you really
  must return to the old schema: capture a backup (§5), then from the current
  release run `heroku run alembic downgrade b6419a8ca65a` (this drops the AI
  tables/columns: vault, usage log, captions, book passages/links, eval/gate,
  chat sessions/history, exam generations, and reverts `exams.status`), then
  roll back/deploy the old slug and re-scale `worker=0`. Downgrading is
  destructive; restoring a backup into a compatible database is equivalent.
- **Within the AI releases:** the rollback target must still contain the live
  Alembic head. Rolling back or restarting restarts the worker; in-flight jobs
  can be interrupted. Qdrant collections and R2 objects are not reverted by a
  Heroku rollback, so reindex under the restored code if the schema/embedding
  behavior changed. `62e5848c987b` adds the `chat_grade` enum value and
  `2768b127098d` adds the `experientiallabs` provider value; their downgrades
  delete rows carrying the new value and leave the value in place (Postgres
  cannot drop an enum value in place). Check `heroku ps` after rollback;
  queued/unacked Celery messages and rows stuck in
  `processing` may need the recovery steps in §11.1.

**Frontend.** Cloudflare Pages keeps every successful deployment. In the
dashboard: Workers & Pages → `majlis-elsaeed` → Deployments → choose the last
good *production* deployment → Rollback. The equivalent API call is
`POST /accounts/{account_id}/pages/projects/majlis-elsaeed/deployments/{deployment_id}/rollback`.
This changes only the SPA; it does not rebuild, and it does not touch the API
or database. To roll forward, revert the offending commit and push to
`origin/main`. Hard-refresh the site and confirm the asset hash changed.

## 4. First admin (bootstrap)

The only admin creation path is the seed in `backend/app/services/admin_seed.py`,
called from `main.py`'s lifespan on **every web dyno boot**. Public signup can
never create an admin or teacher. Setting the two config vars is the whole
bootstrap; the config change restarts the dyno and the seed runs.

```bash
# Source from the gitignored local env (or an operator's password manager).
admin_email=$(sed -n 's/^ADMIN_EMAIL=//p' backend/.env | head -1)
admin_password=$(sed -n 's/^ADMIN_PASSWORD=//p' backend/.env | head -1)
heroku config:set ADMIN_EMAIL="$admin_email" ADMIN_PASSWORD="$admin_password" -a majlis-elsaeed-api
unset admin_email admin_password
```

What the seed does: validates the email, looks up that address, and inserts one
`User` with `role=admin`, `is_verified=true`, `is_active=true` and an Argon2
hash of `ADMIN_PASSWORD` — only the hash is stored. If the row already exists
it returns it untouched. Missing or empty config is a no-op; an invalid email
fails boot loudly.

Verify (no password or token in the output):

```bash
cat <<'PY' | heroku run --no-tty -- python -
import asyncio, os
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
async def main():
    async with AsyncSessionLocal() as db:
        print((await db.execute(
            text("select email, role::text, is_verified, md5(hashed_password) "
                 "from users where email = :email"),
            {"email": os.environ["ADMIN_EMAIL"].lower()},
        )).one())     # one row: a duplicate would raise here
asyncio.run(main())
PY

admin_email=$(heroku config:get ADMIN_EMAIL)
admin_password=$(heroku config:get ADMIN_PASSWORD)
body=$(jq -n --arg e "$admin_email" --arg p "$admin_password" '{email:$e,password:$p}')
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://api.majlis.elsaeed.dev/api/v1/auth/login \
  -H 'Content-Type: application/json' --data "$body"     # 200
unset admin_password body
```

`heroku restart` then re-runs the seed: the user count and the hash fingerprint
must stay the same. Changing `ADMIN_PASSWORD` in config alone does **not**
reset an existing admin's password (that is the idempotency contract). To
actually rotate it, set the new value and apply it once:

```bash
heroku config:set ADMIN_PASSWORD='<new-secret>'
cat <<'PY' | heroku run --no-tty -- python -
import asyncio, os
from sqlalchemy import select
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.security import get_password_hash
from app.models.user import User
async def main():
    s = get_settings()
    email = s.ADMIN_EMAIL.lower()
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one()
        user.hashed_password = get_password_hash(s.ADMIN_PASSWORD)
        await db.commit()
        print("rotated:", user.email, user.role)
asyncio.run(main())
PY
```

Verify the old password now 401s and the new one 200s. A password change does
**not** revoke existing JWTs; if the credential was compromised, rotate
`SECRET_KEY` too (§7).

Caveats: if an account with `ADMIN_EMAIL` already exists (e.g. a public
sign-up), the seed no-ops and does not promote it — check its role explicitly.
Changing `ADMIN_EMAIL` later creates a **second** admin on the next boot; the
old one remains. With `web=0` no boot occurs, so no seed runs.

## 5. Backups

Daily logical backups use Heroku PGBackups (ADR-0014), scheduled against the
`DATABASE_URL` attachment. Essential-0 retains 7 daily + 1 weekly scheduled
backup and 5 manual backups; backups live with the add-on (in the US, not in
the EU region) and disappear after it is deprovisioned. PGBackups is for
databases up to ~20 GB. **Heroku does not notify on scheduled backup
failures** — check the list periodically.

```bash
heroku pg:backups:schedule DATABASE_URL --at "02:00 Africa/Cairo"
heroku pg:backups:schedules                 # DATABASE_URL: daily at 2:00 Africa/Cairo
heroku pg:backups                           # IDs, status, size
heroku pg:backups:info b001
heroku pg:backups:download b001 -o /tmp/opencode/b001.dump
```

Capture before risky migrations. To compare a restore against the source
*at capture time* (not at drill time), take the counts in the same quiet
window — maintenance mode prevents writes between the dump and the count:

```bash
count_tables() {  # $1 = config var to read instead of DATABASE_URL, or empty
  local override="$1"
  local cmd="COUNT_TARGET=${override} python -"
  cat <<'PY' | heroku run --no-tty -- sh -c "$cmd" | jq -c .
import os
target = os.environ.get("COUNT_TARGET")
if target:
    os.environ["DATABASE_URL"] = os.environ[target]
os.environ["DATABASE_SSL_REQUIRED"] = "1"
import asyncio, json
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
async def main():
    async with AsyncSessionLocal() as db:
        tables = (await db.execute(text(
            "select schemaname, tablename from pg_tables "
            "where schemaname='public' order by tablename"
        ))).all()
        counts = {}
        for schema, table in tables:
            counts[table] = await db.scalar(text(f'select count(*) from "{schema}"."{table}"'))
        print(json.dumps(counts, sort_keys=True))
asyncio.run(main())
PY
}

heroku maintenance:on
heroku pg:backups:capture --wait-interval 5
count_tables "" > /tmp/opencode/source-counts.json
heroku maintenance:off
```

A schedule belongs to a database attachment: it is lost on a plan-tier change,
a swap, or a promote. After any of those, re-run `pg:backups:schedule` and
confirm with `pg:backups:schedules`.

## 6. Restore

### Rehearsal into a scratch database

Do not restore over the live database. Create a disposable database on the same
app, restore a backup into it, compare row counts with the source at capture
time, then delete it:

```bash
heroku addons:create heroku-postgresql:essential-0 --as RESTORE
# wait for State: available
heroku pg:backups:restore b001 RESTORE_URL --confirm majlis-elsaeed-api
```

Count every public table in the restored database with the same function and
compare it with the counts saved at capture time (§5):

```bash
count_tables RESTORE_URL > /tmp/opencode/restore-counts.json
diff <(jq -S . /tmp/opencode/source-counts.json) \
     <(jq -S . /tmp/opencode/restore-counts.json) && echo "ROW COUNTS MATCH"
```

Also check `select version_num from alembic_version` and the admin row
(`email`, `role`, `md5(hashed_password)`) against the source. The same
`count_tables` function is used for both databases; only the config var
changes.
Delete the scratch add-on afterwards and verify the daily schedule still exists:

```bash
heroku addons:destroy postgresql-<scratch-id> --confirm majlis-elsaeed-api
heroku pg:backups:schedules
```

A local Docker scratch is an equivalent drill when an extra add-on is not
wanted: `heroku pg:backups:download b001 -o /tmp/opencode/b001.dump`, then
`docker run --rm -d --name majlis-restore -e POSTGRES_PASSWORD=restore -p 127.0.0.1:55432:5432 postgres:18.6`,
`docker exec majlis-restore createdb -U postgres majlis_restore`,
`docker exec -i majlis-restore pg_restore -U postgres -d majlis_restore --no-owner --no-privileges < /tmp/opencode/b001.dump`.
Delete the dump file afterwards — it contains user data.

### Production recovery (destructive)

1. Put the app in maintenance: `heroku maintenance:on`.
2. Create a new empty Postgres: `heroku addons:create heroku-postgresql:essential-0 --as RESTORE`.
3. Restore into it: `heroku pg:backups:restore bNNN RESTORE_URL --confirm majlis-elsaeed-api`.
4. Verify counts, Alembic head and a login against the restored database.
5. Promote it: `heroku pg:promote RESTORE_URL`; wait for `/health`.
6. Re-create the backup schedule on the promoted `DATABASE_URL` (§5),
   then `heroku maintenance:off`.
7. Only after verification, destroy the old database — its backups go with it.

Restoring directly over `DATABASE_URL` is possible but destructive and drops
all client connections; prefer the add-on + promote path above.

## 7. Rotation

### `SECRET_KEY` (all signed tokens)

`SECRET_KEY` signs access (15 min), refresh (7 days), verification (24 h),
password-reset (1 h) and teacher-invite (72 h) tokens. There is no dual-key
grace period: rotation invalidates **all** of them immediately. Users are
logged out and must log in again; already-emailed verify/reset/invite links
become unusable and invites must be re-sent. Database-backed state (exam
attempts and saved draft answers, enrollment, grades) is unaffected — a
student logs back in and resumes the same attempt. Rotate at a quiet time,
ideally outside exam windows.

```bash
heroku config:set SECRET_KEY="$(openssl rand -hex 32)"
curl -s -o /dev/null -w '%{http_code}\n' https://api.majlis.elsaeed.dev/health   # 200
# The pre-rotation access token now returns 401; a fresh login returns 200.
```

### Mail credential (ticket 28)

Production mail goes through Resend's SMTP relay (ADR-0015) as
`Majlis <no-reply@majlis.elsaeed.dev>`. The sending domain
`majlis.elsaeed.dev` must stay verified in Resend: keep the DKIM TXT at
`resend._domainkey.majlis.elsaeed.dev` and the DNS-only CNAME
`send.majlis.elsaeed.dev → send.forge.rmta.net`. There is no DMARC record in
V1; adding `_dmarc.majlis.elsaeed.dev` with `v=DMARC1; p=none; adkim=r; aspf=r`
is a future hardening step, not a send prerequisite.

| Variable | Production value |
| --- | --- |
| `SMTP_HOST` | `smtp.resend.com` |
| `SMTP_PORT` | `587` |
| `SMTP_TLS` | `starttls` |
| `SMTP_USERNAME` | `resend` |
| `SMTP_PASSWORD` | sending-only Resend API key |
| `SMTP_FROM` | `Majlis <no-reply@majlis.elsaeed.dev>` |

The relay refuses credentials on a plaintext connection, and the app refuses
to offer them unless TLS is active (`465` + `SMTP_TLS=ssl` is the equivalent
implicit-TLS fallback if `587` egress is blocked). A half-set
`SMTP_USERNAME`/`SMTP_PASSWORD` pair is rejected when mail is sent.

To set or rotate the key, read it from the gitignored `backend/.env` without
printing it, update config, then verify with a real password-reset or invite
email before revoking the old credential:

```bash
smtp_password=$(sed -n 's/^SMTP_PASSWORD=//p' backend/.env | head -1)
heroku config:set SMTP_HOST=smtp.resend.com SMTP_PORT=587 SMTP_TLS=starttls \
  SMTP_USERNAME=resend SMTP_PASSWORD="$smtp_password" \
  'SMTP_FROM=Majlis <no-reply@majlis.elsaeed.dev>' -a majlis-elsaeed-api
unset smtp_password
heroku config -a majlis-elsaeed-api --json | jq -r 'keys[] | select(startswith("SMTP_"))'  # names only
```

Creating the new credential first avoids a send-failure window. Rotation has
**no effect on live sessions** — signatures use `SECRET_KEY`, not the mail
credential — and previously sent links stay valid. A provider outage returns
502 on signup/invite with nothing persisted, logs the cause server-side, and
still returns the usual vague 200 on password-reset requests.

### Vault master key (`MASTER_ENCRYPTION_KEY`)

The vault uses Fernet with comma-separated master keys: the **first** key
encrypts new rows and **every** key decrypts existing rows. Losing every key
that can decrypt `llm_api_keys.encrypted_key` makes provider keys
unrecoverable; take a backup first. Rotate without downtime by prepending a
new key, then re-encrypting rows before dropping the old key:

```bash
new=$(python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
old=$(heroku config:get MASTER_ENCRYPTION_KEY -a majlis-elsaeed-api)
heroku config:set MASTER_ENCRYPTION_KEY="$new,$old" -a majlis-elsaeed-api
unset old
# Verify decrypt + rewrite every vault row under the first key:
cat <<'PY' | heroku run --no-tty -- python -
import asyncio
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.core.llm.crypto import decrypt_key, encrypt_key
from app.models.llm_key import LlmApiKey
async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(LlmApiKey))).scalars().all()
        for row in rows:
            row.encrypted_key = encrypt_key(decrypt_key(row.encrypted_key))
        await db.commit()
        print("reencrypted", len(rows))
asyncio.run(main())
PY
# Only after the re-encrypt succeeds, remove the old key:
heroku config:set MASTER_ENCRYPTION_KEY="$new" -a majlis-elsaeed-api
unset new
```

Then test one vault key per provider in Admin → Vault. Config changes restart
both web and worker.

### Provider vault keys (Groq / Gemini / OpenRouter / Experiential Labs)

Provider keys are data, not env vars: add, test, disable and delete them in
Admin → Vault (`/admin`). They are Fernet-encrypted at rest, shown only by
their last four characters, selected least-recently-used with weight as a
tie-break, and every attempt/skip is written to `llm_usage_log`. Rotation
procedure:

1. Create a new provider key in the provider dashboard.
2. Add it in Admin → Vault with the same provider (and weight/quota), press
   **Test** (a real call through the same vault path; tests the fast/embedding
   model, not the strong chat model).
3. Keep the old key active until the next real call succeeds, then disable or
   delete it. No deploy or config change is needed; a 429/5xx/network error
   puts a key in cooldown automatically, and a 4xx key error disables the row
   until reviewed. All runs also log to the admin usage log.

Production needs an active **Groq** key (Whisper transcription, correction,
fast chat/mapping and strong chat/exam generation via `GROQ_STRONG_MODEL`) and
a **Gemini** key (embeddings). OpenRouter or Experiential Labs keys are only
used if you switch `RAG_ANSWER_PROVIDER`/`EXAM_GENERATION_PROVIDER` to that
provider and set its model config (`OPENROUTER_*` or `EXPERIENTIALLABS_*`; the
Experiential Labs base URL defaults to `https://api.experientiallabs.ai/v1` and
its model default is `gpt-6-luna`).

### Qdrant Cloud API key (`QDRANT_API_KEY`)

`QDRANT_URL` (must be `https://…` for Qdrant Cloud) and `QDRANT_API_KEY` are
infrastructure secrets in Heroku config vars; they are **not** LLM vault keys
and never go in the frontend or repo. Both web and worker read them from the
same app config. Set or rotate from an operator shell without echoing the
value (or read it in a shell variable from your password manager):

```bash
heroku config:set QDRANT_URL='https://<cluster>.qdrant.io:6333' \
  QDRANT_API_KEY="$qdrant_api_key" -a majlis-elsaeed-api
unset qdrant_api_key
```

Rotation: create a new key in the Qdrant Cloud dashboard **first**, set it in
Heroku config (restarts web + worker; avoid during an in-flight job), run the
reachability probe in §11.2 and a real indexing/ask, then revoke the old key in
Qdrant Cloud and check worker logs for `qdrant`/`indexing_failed`. Changing
`QDRANT_URL`/key does not migrate existing collections; the free tier caps
storage, and `EMBEDDING_DIMENSIONS` must match the collection vector size.
Never run `heroku releases:info` raw just to read config (it prints secrets).

### Admin password

See §4. Config alone does not change it; apply the one-off hash update.
It does not invalidate sessions — rotate `SECRET_KEY` as well for a compromise.

## 8. Scaling and maintenance

```bash
heroku ps:scale web=1                 # 0 stops the API (and the boot seed)
heroku ps:scale worker=1              # Celery worker; 0 pauses all AI jobs
heroku ps:resize web=basic
heroku ps:resize worker=basic         # current production size
heroku ps:restart worker.1
heroku maintenance:on / heroku maintenance:off
heroku ps -a majlis-elsaeed-api
heroku logs --tail --no-color -a majlis-elsaeed-api -d worker
```

The worker runs one Celery process per dyno (`--concurrency=1`); audio chunks
are temporary local files, so keep one worker dyno per filesystem unless you
have verified the temp-dir/claim behavior. Each dyno opens a pool of 4 + 2
overflow connections; essential-0 caps the database at 20, including the
release and one-off dynos. With `web=1` and `worker=1` that is 12; scaling
either multiplies the budget — check with `heroku pg:info` before doing so.
Migrations run once in the release phase, not in web dynos. Scaling
`worker=0` does not fail queued jobs, but rows stay `processing` until a worker
returns; see §11.1 for stuck-job checks.

## 9. One-off command cheat sheet

| Task | Command |
| --- | --- |
| Deploy API | `git push heroku main` → `heroku releases` → `/health` |
| Deploy SPA | `git push origin main` → `gh run watch <id>` → hard refresh |
| Roll back API | `heroku releases:rollback vNN` (see §3 caveats) |
| Roll back SPA | Pages dashboard → Deployments → Rollback, or revert + push |
| Seed admin | `heroku config:set ADMIN_EMAIL=… ADMIN_PASSWORD=…` (restart; creates only if absent) |
| Rotate admin password | `heroku config:set ADMIN_PASSWORD=…` + the hash-update heredoc in §4 |
| Rotate session keys | `heroku config:set SECRET_KEY="$(openssl rand -hex 32)"` |
| Rotate mail key | create new Resend key, then the `heroku config:set SMTP_*` block in §7; revoke old key after a real send |
| Capture backup | `heroku pg:backups:capture` |
| Check backups | `heroku pg:backups` / `heroku pg:backups:schedules` |
| Restore drill | `heroku pg:backups:restore bNNN RESTORE_URL --confirm majlis-elsaeed-api` |
| Scale / freeze | `heroku ps:scale web=1 worker=1` / `heroku maintenance:on` |
| Worker health | `heroku ps` + `celery -A app.worker.celery_app:celery_app inspect ping` |
| Worker logs | `heroku logs --tail --no-color -a majlis-elsaeed-api -d worker` |
| Qdrant reachability | one-off probe in §11.2 |
| Quality gate eval | `heroku run --no-tty -- python scripts/eval_rag.py --course-id … --admin-email … --arm b` (§11.4), then grade in Admin |
| Transcription retry | failed lesson → “إعادة التفريغ” in `CaptionEditor`, or `POST /lessons/{id}/transcription/retry` (§11.3) |
| Core ship smoke | §10, then delete every probe row and R2 object |
| AI pipeline smoke | §11.5–§11.6, then restore baseline counts, Qdrant, R2 and Redis |

## 10. Ship smoke (ticket 29)

Run on the live domain with real accounts. Use a throwaway email alias you can
read, and delete all probe data when you are done. Capture a baseline of table
counts and `courses/` keys in R2 first so cleanup can be proven.

```bash
date -u '+smoke start %FT%TZ' | tee -a /tmp/opencode/smoke-markers.txt
heroku logs --tail --no-color -a majlis-elsaeed-api > /tmp/opencode/smoke-heroku.log 2>&1 &
# ... run the journey ...
kill %1                       # stop the tail from the same shell that started it
date -u '+smoke end %FT%TZ' | tee -a /tmp/opencode/smoke-markers.txt
head -1 /tmp/opencode/smoke-heroku.log   # first captured line bounds the window
tail -1 /tmp/opencode/smoke-heroku.log   # last captured line bounds the window
```

Journey checklist. Auth tokens live in `localStorage` for the SPA origin, so
switch roles by logging out and back in rather than using two tabs:

- [ ] **Student alias:** sign up; open the emailed activation link from
      `Majlis <no-reply@majlis.elsaeed.dev>` and confirm the account activates;
      log in.
- [ ] **Teacher/admin account:** create a course and a lesson, then upload
      lesson audio through the browser (upload-url → presigned PUT → confirm).
      The lesson becomes ready.
- [ ] **Invite a student:** the teacher issues a join code and shares it with
      the student alias. The student joins with that code; the teacher approves
      the pending request.
- [ ] **Student alias:** play the lesson — the audio element advances past
      zero.
- [ ] **Teacher/admin account:** author an exam (MCQ + essay). **Student
      alias:** submit an attempt. **Teacher/admin account:** grade the essay
      and publish the results. **Student alias:** confirm the grade is visible.
- [ ] No `H12`, `H13`, `H15` or `H18` lines, no `status=5xx` router lines, and
      no app `ERROR`/`Traceback`/`Failed to send` lines in the captured log
      (both `web` and `worker` dynos):

```bash
grep -E 'H12|H13|H15|H18' /tmp/opencode/smoke-heroku.log                       # empty
grep -E 'status=5[0-9][0-9]' /tmp/opencode/smoke-heroku.log                    # empty
grep -E 'app\[(web|worker)\.[0-9]+\].*(ERROR|Traceback|Failed to send|CRITICAL)' /tmp/opencode/smoke-heroku.log  # empty
```

For an AI-pipeline release, also complete the AI smoke in §11.5 and cleanup
in §11.6; the intentional transcription-failure retry check in §11.3 emits
expected worker error lines and should run outside the clean log window.

- [ ] Uploads and playback are browser-to-R2. In the browser network capture,
      the media `PUT`/`GET` go to `*.r2.cloudflarestorage.com`, playback `GET`
      is `206` with `Content-Range`, and the only API calls are small JSON
      (`/upload-url`, `/confirm`, `/play`). Heroku router `bytes=` stays in the
      low kilobytes: no media-sized request or response reaches the dyno.
- [ ] Cleanup: delete the probe course (cascades lessons, exams, attempts,
      enrollments and codes), the probe user, and the R2 object; confirm the
      table counts and `courses/` keys match the pre-run baseline.

## 11. AI pipeline operations and smoke (ticket 06)

This section covers the Celery worker, Qdrant Cloud, transcription retry, the
manual RAG quality gate, the AI-feature ship smoke and probe cleanup. Read
§1–§3, §7 and §8 first.

### 11.1 Worker operations and stuck jobs

Celery `worker` uses the same image and config as `web`; `REDIS_URL` is both
broker and result backend (`acks_late`, prefetch 1, concurrency 1). Task names:
`transcription.run`, `knowledge.map_book_passages`, `knowledge.index_lesson`,
`exams.generate`. Durable job state is in Postgres, not Celery:

| Task | Visible status | UI action |
| --- | --- | --- |
| `transcription.run` | `lessons.transcription_status/error/job_id` | failed → “إعادة التفريغ” (`POST /lessons/{id}/transcription/retry`) |
| `knowledge.map_book_passages` | `lessons.passage_status/error` | “تقسيم نص الكتاب” / “إعادة التقسيم” |
| `knowledge.index_lesson` | `lessons.index_status/error` | `POST /courses/{id}/knowledge/reindex` (no button in the SPA) |
| `exams.generate` | `exam_generations.status/error` | regenerate in the generation modal |

Check health from an operator shell (all dynos share the app image/config):

```bash
heroku ps -a majlis-elsaeed-api
heroku ps:scale worker=1 -a majlis-elsaeed-api
heroku run --no-tty -a majlis-elsaeed-api -- \
  celery -A app.worker.celery_app:celery_app inspect ping
heroku run --no-tty -a majlis-elsaeed-api -- \
  celery -A app.worker.celery_app:celery_app inspect active reserved
heroku logs --tail --no-color -a majlis-elsaeed-api -d worker
```

Tasks have `max_retries=0`; expected failures are persisted and logged with
`logger.exception`. There is no global job-list page; the UI shows per-lesson
and per-generation status. `LessonManage` does not poll transcription status,
so refresh after uploading; `BookPassageEditor` and the generation modal poll.
A row stuck in `processing` is not retryable from the UI until it is reset.
First confirm the worker is up and inspect `active reserved`; then detect stuck
rows (read-only):

```bash
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(text("""
            select id, course_id, transcription_status, transcription_job_id,
                   transcription_error, passage_status, index_status
            from lessons
            where transcription_status = 'processing'
               or passage_status = 'processing'
               or index_status = 'processing'
        """))).all()
        for r in rows:
            print(tuple(r))
        gens = (await db.execute(text("""
            select id, course_id, status, job_id
            from exam_generations where status = 'processing'
        """))).all()
        for r in gens:
            print("generation", tuple(r))
asyncio.run(main())
PY
```

Only after confirming no active/reserved task exists: reset a stuck
transcription row to `failed` with the captured job-id guard, then click
“إعادة التفريغ” (mints a fresh job id and re-enqueues):

```bash
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
LESSON_ID = "PASTE_LESSON_UUID"
JOB_ID = "PASTE_TRANSCRIPTION_JOB_UUID"
async def main():
    async with AsyncSessionLocal() as db:
        async with db.begin():
            out = await db.execute(text("""
                update lessons
                   set transcription_status = 'failed',
                       transcription_error = 'transcription_failed'
                 where id = cast(:id as uuid)
                   and transcription_status = 'processing'
                   and transcription_job_id = cast(:job as uuid)
            """), {"id": LESSON_ID, "job": JOB_ID})
            print("reset_rows=", out.rowcount)
asyncio.run(main())
PY
```

For a stuck `index_status`, `POST /courses/{id}/knowledge/reindex` is the
retry path (queues every lesson again). For a stuck generation, reset only the
row after checking no active task, then start a new generation from the UI;
re-publishing the same `exams.generate` job is safe only while the original
job-id guard still matches. Kombu's Redis visibility timeout is 3600 seconds,
so a hard-killed worker can delay redelivery for up to an hour; a graceful
restart may interrupt in-flight work.

### 11.2 Qdrant Cloud reachability and key handling

Collections are `course_<course_uuid_hex>` (UUID without dashes), one per
course, COSINE vectors of `EMBEDDING_DIMENSIONS` (default 768), with payload
indexes `lesson_id`, `source_type` and `chunk_index`. `QDRANT_URL` must be
`https://…` and `QDRANT_API_KEY` is an infra secret in Heroku config (see §7);
both web and worker read them. Verify reachability from a one-off dyno (same
config/image as web and worker) without printing the key or URL credentials:

```bash
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from app.core.config import get_settings
from qdrant_client import AsyncQdrantClient

async def main():
    s = get_settings()
    client = AsyncQdrantClient(url=s.QDRANT_URL, api_key=s.QDRANT_API_KEY or None, timeout=5)
    try:
        cols = await client.get_collections()
        print("qdrant_reachable=true collections=%d names=%s" % (
            len(cols.collections), sorted(c.name for c in cols.collections)))
    finally:
        await client.close()

asyncio.run(main())
PY
```

API reachability is proven by an eval answer or chat ask completing; worker
reachability is proven by `knowledge.index_lesson` completing (worker log +
`lessons.index_status=ready` + points in the collection). Missing collection
is treated as empty by the app, but an unreachable Qdrant/API-key error in the
ask path currently surfaces as a 500 — preflight before the smoke.

### 11.3 Transcription failure and retry

A failed transcription shows a localized Arabic detail on the lesson
(`transcription_failed`, `transcription_quota_exceeded` or
`audio_chunk_too_large`) and a retry button for the owner/admin: either
`CaptionEditor` on `/teach/courses/:id/lessons/:lessonId` or the lesson page
for `can_manage` users. The button calls
`POST /api/v1/lessons/{id}/transcription/retry`; retry returns 409 when there
is no audio, when status is `processing`, or when it is already `ready`. Raw
provider diagnostics stay in logs/admin only.

To prove the failure/retry path on production, run this check **outside the
clean smoke log window** (the expected failure emits a worker `ERROR` and
traceback):

1. Confirm a working Groq key is active and tested in Admin → Vault.
2. Temporarily disable all active Groq keys (or create a second probe lesson
   after disabling them), confirm/upload a small audio file, and wait for the
   lesson's `transcription_status=failed`; verify the Arabic error and
   “إعادة التفريغ” button render. With no active key the detail is
   `transcription_quota_exceeded`; a bad key yields `transcription_failed` and
   disables that key on a 4xx.
3. Re-enable the Groq key, click “إعادة التفريغ”, and verify the status moves
   to `processing` then `ready` with captions. Record the expected failure
   lines separately; keep the clean journey window free of them.

If the job fails at enqueue time, `storage._start_transcription` marks the
lesson `failed` (`transcription_failed`) and logs the exception. If the worker
is down, the row stays `processing`; use §11.1 after confirming the worker.

### 11.4 Manual quality gate

Chat is closed (409) until an admin has graded an eval run and recorded a pass
for the **serving pipeline version**. Prerequisites: transcription ready,
book passages split and Explanation links reviewed/saved (unreviewed passages
never enter Qdrant), indexing complete (`lessons.index_status=ready`), active
Groq strong + Gemini vault keys, and reachable Qdrant. The eval CLI and its
question fixture are in the image; run from a one-off dyno:

```bash
heroku run --no-tty -a majlis-elsaeed-api -- \
  python scripts/eval_rag.py --course-id <course-uuid> \
  --admin-email "$(heroku config:get ADMIN_EMAIL -a majlis-elsaeed-api)" \
  --questions eval/questions_ar.json --arm b --out /tmp/eval-results.json
```

The eval set covers direct factual, boundary/continuation, colloquial
phrasing, book↔voice bridge, multi-lesson synthesis and out-of-scope refusal
cases. The gate requires at least 20 results, all graded, and a pass rate of
at least `RAG_EVAL_PASS_RATE=0.8`. Structured cases carry `expected_evidence`
keyed by `lesson_title` + `source_type` + `chunk_index`; update those titles and
chunk indices to the real course being evaluated (the shipped examples match
the local reference corpus) or expected-chunk recall reports zero.

Three arms are selectable with `--arm a|b|c`:

- `--arm a` — one-shot radius 0; stamps e.g. `oneshot-r0-p1`.
- `--arm b` — default; one-shot with the serving neighbour radius, e.g.
  `oneshot-r1-p1`.
- `--arm c` — the bounded LangGraph agent, run only through the eval CLI
  (`shadow` mode; it never changes the serving path while `CHAT_AGENT_MODE`
  is `off`/`shadow`). It stamps an agent-derived version (`mode="agent"`),
  so an arm-C run never inherits a ticket-04 gate and, outside `on` mode,
  cannot open the serving chat gate.

Recorded metrics per arm: human correctness grade (Admin flow), automatic
citation validity, expected-chunk recall via `CitationOut.chunk_index`,
refusal precision/recall, CLI-timed p95 latency, and provider calls/tokens
per answer from the usage log. Use `--arm c` when evaluating the agent:

```bash
heroku run --no-tty -a majlis-elsaeed-api -- \
  python scripts/eval_rag.py --course-id <course-uuid> \
  --admin-email "$(heroku config:get ADMIN_EMAIL -a majlis-elsaeed-api)" \
  --questions eval/questions_ar.json --arm c --out /tmp/eval-agent.json
```

The run prints its `run_id` and records pending results in Postgres; `/tmp` in
the one-off dyno is ephemeral, so the Admin UI is the source for grading.
The CLI answers sequentially with no pause or retry: on Groq's free tier
(8,000 TPM per model) all strong-model calls can hit `429` mid-run and
abort the script before `record_eval_run`, so no partial run is recorded.
Use a paid tier, a second vault key, or a paced one-off wrapper (sleep ~18 s
between questions, retry after the 60 s cooldown) for the live gate; the
recorded results/admin panel are identical.

**Enabling the agent.** `CHAT_AGENT_MODE=off|shadow|on` (`off` default).
Arm C ships only if the three-arm eval proves it materially beats arm B on
continuation and phrasing without a citation-validity regression; otherwise
close the agent work as not-proven and keep the one-shot pipeline. When it
wins: record the three-arm results in the ticket, set
`CHAT_AGENT_MODE=on`, and expect each course to re-pass under the agent
serving version — existing one-shot gates read stale/closed until re-run and
re-graded, so announce the per-course re-grade window. `shadow` is
CLI-only for grading; it never serves traffic.

In `https://majlis.elsaeed.dev/admin` → “بوابة جودة المحادثة الذكية”: select
the course, read each answer/citations, mark every answer ناجح/راسب, then
“حفظ الدرجات”. The panel disables saving below 20 results or with any
ungraded row; a pass opens chat only when `gate.pipeline_version` equals the
current serving version. Changing `CHAT_EXPAND_RADIUS`, `PROMPT_VERSION`, or
flipping `CHAT_AGENT_MODE` to `on` closes chat until you run the matching eval
arm (`--arm b` for one-shot, `--arm c` under the agent version when `on`) and
regrade. The grading itself stays a human step; do not automate it. Eval
runs/results/gates cascade when the course is deleted.

### 11.5 AI-feature ship smoke

Prerequisites: release live, `alembic current` = `2768b127098d`, `worker.1:
up` and `celery inspect ping` replies, `QDRANT_URL`/`QDRANT_API_KEY` set and
the §11.2 probe succeeds, `MASTER_ENCRYPTION_KEY` and `GROQ_STRONG_MODEL` set,
and active tested Groq + Gemini keys in Admin → Vault. Take a backup (§5) and
capture the baseline **after** provisioning persistent keys, in a quiet
window, right before the journey:

- `count_tables "" > /tmp/opencode/ai-pre-counts.json` (now 27 public tables
  including `alembic_version`).
- Qdrant collection list via the probe in §11.2 saved to
  `/tmp/opencode/ai-pre-qdrant.txt`.
- R2 `courses/` key list via the one-off in §11.6 (before any probe upload).
- `llm_api_keys` id/count, `llm_usage_log` count and `llm_key_daily_usage`
  rows if production keys pre-exist (the cleanup script in §11.6 restores
  them):

```bash
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python - > /tmp/opencode/ai-pre-usage.json
import asyncio, json
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
async def main():
    async with AsyncSessionLocal() as db:
        daily = (await db.execute(text(
            "select key_id::text, day::text, attempted "
            "from llm_key_daily_usage order by key_id, day"
        ))).all()
        counts = {}
        for table in ("llm_api_keys", "llm_usage_log"):
            counts[table] = await db.scalar(text(f"select count(*) from {table}"))
        print(json.dumps({"daily": [list(r) for r in daily], "counts": counts}))
asyncio.run(main())
PY
```

  Record `SMOKE_START=$(date -u +%FT%TZ)` just before the journey.

Run the failure/retry check (§11.3) first, then start a clean log tail with
UTC markers as in §10 (`heroku logs --tail --no-color -a majlis-elsaeed-api`
captures web and worker) and complete the full journey:

- [ ] **Probe student:** sign up with a throwaway readable alias, open the
      activation link from `Majlis <no-reply@majlis.elsaeed.dev>`, log in.
      (If the operator cannot read the inbox, a one-off can mint the same
      verify JWT with `create_verification_token(str(user.id))`; email sending
      itself was already proven in ticket 29.)
- [ ] **Admin/teacher:** confirm Groq and Gemini keys are active/tested in
      Admin → Vault; create a course and a lesson; paste non-empty Transcript
      (book) with page numbers; upload audio through the browser (presigned
      PUT directly to R2) and confirm; wait for `transcription_status=ready`,
      captions visible/editable, and media playback works. Optionally edit a
      caption segment and confirm students see the edit immediately (cache
      invalidation).
- [ ] **Admin/teacher:** split the book text into Book passages, review/edit
      the proposed Explanation links and save; confirm indexing finishes
      (`index_status=ready`) and the Qdrant collection contains points. If
      needed, call `POST /api/v1/courses/{id}/knowledge/reindex`.
- [ ] **Admin:** run the quality gate (§11.4), grade all 25 answers in
      `/admin`, and confirm the effective gate status is passed (chat open).
- [ ] **Enrollment:** teacher issues a join code; probe student joins; teacher
      approves.
- [ ] **Probe student:** ask a question answerable from the lesson in chat;
      verify the grounded answer cites lesson title, page and timestamp; click
      the citation and confirm playback starts at that timestamp with caption
      sync. Ask an out-of-scope question and confirm the clear Arabic refusal.
- [ ] **Admin/teacher:** generate a draft exam (MCQ/True-False/essay, default
      Arabic) in the generation modal; wait for `ready`; review/edit a
      question; publish the draft. If you want to exercise manual result
      publish, set the exam's show-result mode to `after_publish` before the
      attempt (generated exams default to `immediate`, and `POST
      /exams/{id}/publish` returns 400 for immediate exams).
- [ ] **Probe student:** confirm the generated exam appears as an ordinary
      published exam (no AI label), sit and submit it. **Admin/teacher:** grade
      the essay, publish results (`after_publish` exam), and confirm the
      student's grade is visible.
- [ ] **Log gate:** bounded by the `date -u` markers and the captured tail's
      first/last lines — zero `H12`/`H13`/`H15`/`H18`, zero `status=5xx`
      router lines, zero `ERROR`/`Traceback`/`CRITICAL`/`Failed to send` lines
      for `web` and `worker` (excluding the intentional §11.3 failure window):

```bash
date -u '+smoke start %FT%TZ' | tee -a /tmp/opencode/smoke-markers.txt
heroku logs --tail --no-color -a majlis-elsaeed-api > /tmp/opencode/ai-smoke-heroku.log 2>&1 &
# ... journey ...
kill %1
date -u '+smoke end %FT%TZ' | tee -a /tmp/opencode/smoke-markers.txt
head -1 /tmp/opencode/ai-smoke-heroku.log; tail -1 /tmp/opencode/ai-smoke-heroku.log
grep -E 'H12|H13|H15|H18' /tmp/opencode/ai-smoke-heroku.log                       # empty
grep -E 'status=5[0-9][0-9]' /tmp/opencode/ai-smoke-heroku.log                    # empty
grep -E 'app\[(web|worker)\.[0-9]+\].*(ERROR|Traceback|Failed to send|CRITICAL)' /tmp/opencode/ai-smoke-heroku.log  # empty
```

- [ ] **Direct-to-R2:** browser network capture shows media `PUT`/`GET`
      to `*.r2.cloudflarestorage.com` (playback `206` with `Content-Range`),
      only small JSON API calls (`/upload-url`, `/confirm`, `/play`), and
      Heroku router `bytes=` stays in the low kilobytes.
- [ ] **Qdrant from both surfaces:** API ask/eval succeeded (API reached
      Qdrant) and the worker indexing job completed (worker reached Qdrant);
      include the §11.2 probe output and worker task success in the ticket
      record.
- [ ] **Agent shadow check (optional):** when `CHAT_AGENT_MODE=off|shadow`,
      run `eval_rag.py --arm c` on the probe course; confirm the run is
      recorded under an agent pipeline version, the serving gate/chat status
      is unchanged (arm C never opens the one-shot serving gate), and the
      usage log shows `chat_grade` at the fast model and `generation` at the
      strong model. Do not flip `CHAT_AGENT_MODE=on` during a smoke unless
      the three-arm eval has already justified it (§11.4).

### 11.6 Probe cleanup and baseline proof

Stop or wait for worker jobs to be idle (`celery inspect active reserved`),
then clean only the probe identifiers (plus the smoke-window usage rows and
exact vault-counter restore in a quiet window with no concurrent AI calls).
Never use Redis `FLUSHDB`, delete bucket-wide R2, or delete production vault
keys unless they were smoke-only. Order: targeted Redis keys → probe course →
probe student (course first; user FKs can restrict deletion) → probe teacher
invite if one was created → usage/daily counters restore and smoke-only keys
→ Qdrant collection → R2 prefix → verify diffs against baseline.
`alembic_version` stays 1 and the head stays `2768b127098d`.

```bash
# 1) Targeted Redis cleanup (fill in probe ids captured during the run):
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from app.core.rate_limit import get_redis
COURSE_ID = "PASTE_PROBE_COURSE_UUID"
LESSON_IDS = ["PASTE_PROBE_LESSON_UUID"]
async def main():
    r = get_redis()
    patterns = [f"mj:chat:v2:{COURSE_ID}:*"] + [f"mj:captions:v1:{lid}:*" for lid in LESSON_IDS]
    patterns += [f"rl:chat-ask:{COURSE_ID}:*"]
    deleted = 0
    for pattern in patterns:
        async for key in r.scan_iter(match=pattern):
            deleted += await r.delete(key)
    print("deleted_targeted_redis_keys=", deleted)
    await r.aclose()
asyncio.run(main())
PY

# 2) DB cleanup + usage snapshot restore (paste PRE_DAILY from pre-run capture):
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
COURSE_ID = "PASTE_PROBE_COURSE_UUID"
DELETE_USER_IDS = ["PASTE_PROBE_STUDENT_UUID"]  # probe accounts only; never the seeded admin
SMOKE_START = "PASTE_SMOKE_START_ISO_UTC"
PRE_DAILY = []                                  # jq .daily from /tmp/opencode/ai-pre-usage.json
INVITE_IDS = []                                 # probe teacher invite uuids, if any
SMOKE_ONLY_KEY_IDS = []                         # ids of provider keys added for the smoke, if any
async def main():
    async with AsyncSessionLocal() as db:
        async with db.begin():
            for invite_id in INVITE_IDS:
                await db.execute(text("delete from teacher_invites where id = cast(:id as uuid)"), {"id": invite_id})
            out = await db.execute(text("delete from courses where id = cast(:id as uuid)"), {"id": COURSE_ID})
            print("courses_deleted=", out.rowcount)
            for user_id in DELETE_USER_IDS:
                out = await db.execute(text("delete from users where id = cast(:id as uuid)"), {"id": user_id})
                print("users_deleted=", out.rowcount)
            out = await db.execute(text(
                "delete from llm_usage_log where created_at >= cast(:start as timestamptz) "
                "or key_id = any(cast(:keys as uuid[]))"
            ), {"start": SMOKE_START, "keys": SMOKE_ONLY_KEY_IDS})
            print("usage_rows_deleted=", out.rowcount)
            out = await db.execute(text(
                "delete from llm_api_keys where id = any(cast(:ids as uuid[]))"
            ), {"ids": SMOKE_ONLY_KEY_IDS})
            print("keys_deleted=", out.rowcount)
            await db.execute(text("delete from llm_key_daily_usage"))
            existing_keys = {
                str(k) for k in (await db.execute(text("select id from llm_api_keys"))).scalars()
            }
            restored = 0
            for key_id, day, attempted in PRE_DAILY:
                if key_id in existing_keys:
                    await db.execute(text(
                        "insert into llm_key_daily_usage (key_id, day, attempted) "
                        "values (cast(:k as uuid), cast(:d as date), :a)"
                    ), {"k": key_id, "d": day, "a": attempted})
                    restored += 1
            print("daily_rows_restored=", restored)
asyncio.run(main())
PY

# 3) Delete the probe Qdrant collection (does not touch other collections):
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio
from app.core.config import get_settings
from qdrant_client import AsyncQdrantClient
COURSE_ID = "PASTE_PROBE_COURSE_UUID"
async def main():
    s = get_settings()
    c = AsyncQdrantClient(url=s.QDRANT_URL, api_key=s.QDRANT_API_KEY or None, timeout=5)
    target = "course_" + COURSE_ID.replace("-", "")
    try:
        before = sorted(x.name for x in (await c.get_collections()).collections)
        print("qdrant_before=", before)
        if await c.collection_exists(target):
            await c.delete_collection(target)
            print("deleted_collection=", target)
        after = sorted(x.name for x in (await c.get_collections()).collections)
        print("qdrant_after=", after)
    finally:
        await c.close()
asyncio.run(main())
PY

# 4) Delete the probe R2 prefix (lesson audio/attachments under one course):
cat <<'PY' | heroku run --no-tty -a majlis-elsaeed-api -- python -
import asyncio, aioboto3
from app.core.config import get_settings
from app.core.storage_client import build_s3_client_kwargs
COURSE_ID = "PASTE_PROBE_COURSE_UUID"
async def main():
    s = get_settings()
    async with aioboto3.Session().client("s3", **build_s3_client_kwargs()) as s3:
        prefix, keys, token = f"courses/{COURSE_ID}/", [], None
        while True:
            kw = {"Bucket": s.S3_BUCKET, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            out = await s3.list_objects_v2(**kw)
            keys += [o["Key"] for o in out.get("Contents", [])]
            if not out.get("IsTruncated"):
                break
            token = out.get("NextContinuationToken")
        for key in keys:
            await s3.delete_object(Bucket=s.S3_BUCKET, Key=key)
        print("deleted_r2_keys=", len(keys))
asyncio.run(main())
PY
```

Then verify the baseline: rerun `count_tables ""` and diff with
`/tmp/opencode/ai-pre-counts.json` (`jq -S`), re-list Qdrant collections and
R2 `courses/` keys and diff against the pre-run snapshots, and confirm the
targeted Redis keys are gone. Probe rows that do **not** cascade on course/user
deletion and are handled explicitly above: `llm_usage_log` (rows at/after
`SMOKE_START` or produced by smoke-only keys) and `llm_key_daily_usage`
(restore the captured rows exactly); `llm_api_keys` stays if it is a
persistent production key (never delete a key the app needs); if the keys
were smoke-only, delete them in the same transaction (their daily-usage rows
cascade). `teacher_invites` has no course cascade; delete only the probe
invite. Celery result keys (`celery-task-meta-*`) are ephemeral and expire by
TTL; leave them alone unless you specifically need to clear probe task
metadata. `alembic_version` remains 1. Record the before/after counts, log
gate evidence, release/code version and cleaned identifiers in ticket 06.

## 12. Drill log

_2026-11-24, ticket 27:_

- Admin seeded from the operator's gitignored `.env`: one row, role `admin`,
  verified; login → 200 and `/auth/me` → `admin`. After `heroku restart` the
  row count and the admin hash fingerprint were unchanged and login → 200.
- Schedule `DATABASE_URL: daily at 2:00 Africa/Cairo`; manual backup `b001`
  Completed (43.04 KB from an 8.68 MB database). Source counts were taken in
  the same maintenance window as the capture.
- Restore into a scratch `essential-0` add-on from `b001`: all 14 public table
  counts matched (`users=1`, `alembic_version=1`, the rest `0`), as did the
  Alembic head `b6419a8ca65a` and the admin's hash fingerprint. The scratch
  add-on was destroyed; the schedule and `b001` remained.
- `SECRET_KEY` rotated: the pre-rotation access token returned 401 with the new
  key, a fresh login returned 200, and `/health` stayed 200.
- Mail credential rotation is documented in §7; ticket 28 fixed the final
  `SMTP_*` names and wired the Resend relay (ADR-0015). Media backups remain
  out of scope (ADR-0005).

_2026-11-26, ticket 29 — ship smoke on release v22 (code `1e19831`):_

- Full journey passed on `https://majlis.elsaeed.dev`: signup with a Gmail
  alias → activation email from the verified Resend sender opened in the
  operator's inbox → login → admin created a course and lesson → a 960,931-byte
  MP3 uploaded directly to R2 (presigned PUT, HTTP 200, matching ETag) → the
  teacher issued a join code as the student invite → student joined and the
  admin approved → lesson played as an approved student (`currentTime` 3.37 s
  of 60 s) → MCQ + essay exam submitted → essay graded 3/3, results published,
  student saw **5 / 5**.
- Direct-to-R2 proof from the browser network capture: upload PUT carried
  960,931 bytes to `*.r2.cloudflarestorage.com`; playback GET returned `206`
  with `Content-Range: bytes 0-960930/960931` and the same ETag; the API's
  `upload-url` request/response were 29/609 bytes, `confirm` 116/548, and
  `play` 483. Heroku's router logged 171 requests with a maximum response of
  **1,355 bytes** — no media-sized body passed through the dyno.
- Log gate over 11:11–12:09 UTC, bounded by the first and last lines of the
  captured tail with `date -u` markers around it: zero `H12`/`H13`/`H15`/`H18`,
  zero `status=5xx`, zero app `ERROR`/`Traceback`/`Failed to send` lines.
  `/health` and the SPA stayed 200.
- Cleanup restored the exact baseline: `users=1` (seeded admin),
  `alembic_version=1`, zero in the other 13 public tables, and zero `courses/`
  keys in R2. The probe user, course and local password/audio files were
  deleted.
- `/code-review` ran on the docs diff along the Standards and Spec axes. Every
  finding was fixed or explicitly deferred with a reason in ticket 29's
  comment; see §10 for the smoke procedure this run followed.
- Deploy and rollback were **documented but not rehearsed** by decision: a v22
  rollback would revert the config-only release that added `SMTP_*`, and we do
  not rehearse downgrades in production. See §§2–3 for the commands and caveats.

_2026-12-18, ticket 06 — AI pipeline ship smoke on release v28 (code `fb49401`):_

- Production config: `QDRANT_URL`/`QDRANT_API_KEY` set in Heroku config;
  `MASTER_ENCRYPTION_KEY` generated and set; `GROQ_STRONG_MODEL` set; worker
  scaled `worker=1` (Basic) and `celery inspect ping` replied. Qdrant Cloud
  probe from a one-off dyno returned `qdrant_reachable=true`, 0 collections.
- Two worker blockers were found and fixed before the proof: Celery's Redis
  result backend read `backend_use_ssl` instead of `redis_backend_use_ssl`
  and crashed on `rediss://` (`2934595`), and LangChain `ChatGroq` left its
  async SDK client unclosed so closed loops logged `Task exception was never
  retrieved` (`fb49401`); the eval CLI and question fixture were also copied
  into the image (`2934595`). Both production blockers are in the deployed
  release; review follow-up refinements (OpenRouter client closing and test
  hardening) remain uncommitted pending the operator's instruction.
- Failed-transcription retry proof (outside the clean log window): with the
  Groq key disabled, a probe lesson failed with
  `transcription_quota_exceeded` and the UI showed the Arabic error plus
  “إعادة التفريغ”; after re-enabling the key, clicking the button moved the
  lesson to `ready`. The expected worker `LlmUnavailable` traceback was
  logged at 16:22:34 UTC and is recorded separately from the clean window.
- Main journey (clean log window 16:35:15–16:47:38 UTC): signup with a Gmail
  plus-alias → `/verify?token=…` UI activation (token minted with the live
  `SECRET_KEY` since the agent had no inbox access; Resend send path ran on
  signup) → login → admin created course + lesson with 5-paragraph book text
  → browser PUT 727,104 bytes directly to `*.r2.cloudflarestorage.com`
  (HTTP 200, ETag `1e1bf88e680e1d08157eaf5be014516f`) → Whisper transcription
  + correction produced 19 caption segments → book mapping produced 5
  passages and 15 proposed Explanation links, reviewed and saved → indexing
  produced 6 Qdrant points (5 book, 1 voice). Playback GET returned `206`
  `Content-Range: bytes 0-727103/727104` and `65536-727103/727104` directly
  from R2; the API's upload-url/confirm/play calls were small JSON and
  Heroku's router max response was 16,718 bytes (eval JSON).
- Manual quality gate: paced one-off over the 25 default Arabic questions
  (free-tier Groq 8k TPM; arm B, pipeline `oneshot-r1-p1`) recorded run
  `4a9b6d8b-2f3c-49aa-a911-1a54c33a7a14`; all 25 answers were grounded with
  citations and all 25 were graded ناجح in the Admin panel (`effective_status`
  → `passed`).
- Chat: approved student asked “ما تعريف التوحيد وما أنواعه؟” and received a
  grounded answer citing pages 1–5 at `00:02`; clicking the citation opened
  `/lessons/…?t=2` with `audio.currentTime = 2.00` and caption
  “بسم الله الرحمن الرحيم”.
- Generated Exam: draft generated with 2 MCQ + 1 True/False + 1 essay, hidden
  from the student list until draft publish; result mode set to
  `after_publish`; student saw an ordinary published exam (no status/AI
  fields), submitted, teacher graded the essay 5/5 (attempt 8/10), published
  results, and the student saw 8/10 published.
- Log gate on the clean window (338 lines): zero `H12`/`H13`/`H15`/`H18`,
  zero `status=5xx`, zero `web`/`worker` `ERROR`/`Traceback`/`CRITICAL`.
- Cleanup removed the probe course, probe student, 2 smoke-only provider
  keys, 74 usage rows, 13 targeted Redis keys, the Qdrant collection and the
  R2 object. Final counts returned to the pre-key baseline: 27 public tables,
  `users=1`, `alembic_version=1`, head `d0f94fe604bb`, all other tables 0,
  Qdrant collections `[]`, R2 `courses/` keys `[]`. Worker remains at 1.
