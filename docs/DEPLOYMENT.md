# Deployment guide (GitHub Actions, Render, Neon)

> **Configuration preparation vs. actual deployment.** Everything in the repository (`.github/workflows/ci.yml`, `render.yaml`,
> `gunicorn.conf.py`, this guide) is **configuration preparation**. As of Phase 10 **nothing has been pushed to GitHub,
> no Neon database exists, no Render Blueprint has been applied and nothing is deployed.** Phase 10 added a *local* production-style
> simulation (section 13) which is **not** hosted verification. Each section below says which actions
> are yours and which are only descriptions of what the files will do once you decide to act.

## Which branch gets deployed (read first)
Render builds the repository's **default branch** (`render.yaml` names none). Today `main` is the *original* pre-redesign project; all upgrade work
(Phases 1-10) lives on `feature/neo-futuristic-ui`. Deploying `main` as it is would deploy the old application without the production configuration.
Choose one, deliberately, **after you approve it**:
* **Recommended:** push `main` and `feature/neo-futuristic-ui`, open a pull request feature -> main so CI (PostgreSQL) runs on it, review, then merge
  (a fast-forward is possible because `main` is an ancestor). Render then builds the merged `main`.
* Alternative: keep `main` untouched and, in the Render dashboard, set the service's branch to `feature/neo-futuristic-ui`. CI does not run on pushes
  to that branch (only on PRs into `main` and pushes to `main`).
Checkpoint/backup branches are local safety references; you do not need to push them.

## Overview of the intended flow
1. Push the repository to GitHub -> CI runs the tests (**actual deployment step 1: yours**).
2. Create a Neon project and database (**yours**).
3. From your own computer: apply migrations, migrate content, create the first teacher (free Render services have no shell).
4. Create the Render Blueprint from `render.yaml`, type the two secrets, press **Manual Deploy**.
5. Verify `/health/live` and `/health/ready`, then verify the proxy count.

## 1. GitHub repository setup
1. Create an empty repository on GitHub (private is recommended; the app handles student data in production).
2. Before the first push, check what would be uploaded: `git ls-files | grep -E "database.db|\.env|\.db$"` must print nothing
   (`.gitignore` excludes `database.db`, `.env*` and other local data; a test enforces it). The shipped `models_ml/` artifacts and
   `data/` datasets **are** tracked on purpose: the app needs them at runtime.
3. `git remote add origin <your-repo-url>` then `git push -u origin main` (**not done**).
4. In *Settings -> Branches*, protect `main` and require the `CI` workflow's job (**pytest (Python from .python-version, PostgreSQL 16)**) to pass before merging.
5. Do not add repository secrets for CI: it needs none. Never put `SECRET_KEY`/`DATABASE_URL` into GitHub.

## 2. GitHub Actions workflow (`.github/workflows/ci.yml`)
* **When:** on every pull request targeting `main` and every push to `main`. No other triggers (no `pull_request_target`, no schedule, no manual deploy).
* **Environment:** `ubuntu-latest`, Python taken from `.python-version` (3.13), dependencies from `requirements-dev.txt` with `constraints.txt`
  (exact pins), followed by `pip check`. Permissions are `contents: read` only; no secrets are referenced.
* **PostgreSQL:** a throw-away `postgres:16` service container on the runner (`127.0.0.1:5432`, `POSTGRES_HOST_AUTH_METHOD=trust`, so there is
  no password anywhere). `tests/test_data_migration.py` and the readiness tests connect as superuser through `TEST_POSTGRES_URL`, create
  uniquely named databases, and drop them. `REQUIRE_POSTGRES_TESTS=1` turns "PostgreSQL unreachable" into a failure instead of a skip.
  The workflow never touches Neon or any production database.
* **Steps:** checkout -> Python -> install -> `pytest` (whole suite, JUnit XML + log) -> skip guard -> upload artifacts.
* **Skip guard:** the only tests allowed to skip on a clean checkout are the three that need the git-ignored local `database.db`; any other
  skip fails the job.
* **Result:** a failing test fails the job (red cross on the PR/commit). Artifact `test-reports` (14 days) holds `junit.xml` and `pytest.log`.
  Logs contain only test output; the suite uses fake secrets and local databases.
* **Expected on a healthy run:** about 600+ tests passed, 3 skipped (the `database.db` ones), 2-4 minutes.
* **Not yet proven on GitHub.** It was exercised only by running the same install and test commands in a clean copy of the repository
  with a local disposable PostgreSQL (see the Step 9 report). The first real run may reveal runner differences; fix them before relying on it.
* Actions are referenced by major-version tag (`@v4`, `@v5`), not by commit SHA. Pinning to SHAs is stricter and a reasonable later hardening.

## 3. Render Blueprint (`render.yaml`): review and apply
**Review checklist before applying** (each item is also enforced by `tests/test_deployment_config.py`):
* exactly one resource: a `web` service on the **`free`** plan; no database, Redis, worker or paid resource;
* `buildCommand: pip install -r requirements.txt -c constraints.txt`; `startCommand: gunicorn --config gunicorn.conf.py app:app` (same as the `Procfile`);
* `healthCheckPath: /health/live` (not `/health/ready`: that queries the database and would keep a scale-to-zero Neon compute awake);
* `autoDeploy: false`: Render never builds on its own; you press **Manual Deploy**;
* `SECRET_KEY` and `DATABASE_URL` are `sync: false` (no values in the file);
* `AUTO_CREATE_DB=false`, `ALLOW_WEB_RETRAIN=false`, `ALLOW_PUBLIC_TEACHER_SIGNUP=false`, `APP_ENV=production`, `TRUSTED_PROXY_COUNT=0`;
* no `PYTHON_VERSION` (Render reads `.python-version`; setting both would create two sources of truth);
* no `preDeployCommand`: migrations are **never** run automatically (and free services do not document support for it).

**Applying it (yours, later):** Render dashboard -> *New* -> *Blueprint* -> pick the GitHub repo -> Render reads `render.yaml`, shows the
service, and prompts for the two `sync: false` values -> *Apply*. Because `autoDeploy` is false, review the plan, then use *Manual Deploy*.
Render only prompts for `sync: false` values when the Blueprint is first created; later edits to `render.yaml` do not ask again, so change
secrets in the dashboard (*Environment*). The default region is Oregon; pick a Neon region nearby (for example AWS us-west-2).
Property names were checked against Render's published Blueprint reference (`services`, `type`, `runtime`, `plan`, `autoDeploy`,
`buildCommand`, `startCommand`, `healthCheckPath`, `envVars` with `value`/`sync`); `autoDeployTrigger` is deliberately not used.

## 4. Environment variables
| Variable | Value | Where it is set |
|---|---|---|
| `APP_ENV` | `production` | `render.yaml` |
| `SECRET_KEY` | random, 48+ characters | **dashboard** (`sync: false`) |
| `DATABASE_URL` | Neon URL with `?sslmode=require` | **dashboard** (`sync: false`) |
| `AUTO_CREATE_DB` | `false` | `render.yaml` |
| `ALLOW_WEB_RETRAIN` | `false` | `render.yaml` (enabling it in production aborts startup) |
| `ALLOW_PUBLIC_TEACHER_SIGNUP` | `false` | `render.yaml` |
| `ALLOWED_HOSTS` | your service host name (recommended) | **dashboard** (`sync: false`) |
| `TRUSTED_PROXY_COUNT` | `0` now; the verified count later | `render.yaml` / dashboard |
| `PORT` | provided by Render | automatic (read by `gunicorn.conf.py`) |
| optional: `LOG_LEVEL`, `LOG_FORMAT`, `MIN_COHORT_SIZE`, `RATELIMIT_*`, `GUNICORN_*`, `DB_*` | see CONFIGURATION.md | dashboard |

## 5. Generating SECRET_KEY
Run locally and paste the output into the Render dashboard only:
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```
Keep it in a password manager, never in git, chat, logs or CI. Changing it later signs every user out. The app rejects short, placeholder and
low-randomness keys at startup.

## 6. Neon `DATABASE_URL` and TLS
Format (placeholders only; copy the real string from the Neon console):
```
postgresql://USER:PASSWORD@ENDPOINT-HOST/DBNAME?sslmode=require
```
* `sslmode=require` is **mandatory** for a remote host: the app refuses to start without it, and the migration scripts refuse too.
* Use the **direct** (non-pooled) endpoint for migrations, the content-migration script and `create-teacher`. The pooled (`-pooler`) endpoint
  is for the running app only if you need many connections; if you use it and see prepared-statement errors, set `DB_DISABLE_PREPARED_STATEMENTS=true`.
  Neither pooled behaviour nor Neon in general has been tested.
* `postgres://` and `postgresql://` are normalised to the `postgresql+psycopg://` driver automatically.
* Neon free-plan limits as published when checked (2026-11-30; they change, re-check before relying on them): 1 GB storage per project, 100 compute-unit hours per
  project per month, scale-to-zero after 5 minutes idle (cannot be disabled), 6-hour instant-restore window, 1 manual snapshot, 5 GB monthly public transfer.
  When compute hours or transfer run out, connections drop and new ones are refused until the next period; storage overage fails writes. Source: Neon's free-plan FAQ.
  Neon's page does not state a connection-count limit; the app's pool defaults to 5 (+5 overflow) on one worker.
* Do **not** use Render's own free PostgreSQL for this project: per Render it expires 30 days after creation, has no backups and a 1 GB cap.

## 7. Migration commands (yours, from your computer: not part of deployment)
Free Render web services have **no shell and no one-off jobs**, and this project never migrates at startup, so schema changes are applied
from your own machine against the Neon **direct** URL. Set the values in the shell without saving them in history (bash example):
```bash
export APP_ENV=production
read -rs SECRET_KEY && export SECRET_KEY            # paste the same key the service uses (or any strong key for CLI use)
read -rs DATABASE_URL && export DATABASE_URL        # Neon direct URL with ?sslmode=require
flask --app app db upgrade                          # empty Neon database -> head (migrations 0001, 0002)
flask --app app db current                          # must show the head revision
```
Rehearse on a throw-away Neon branch first. Never run `flask db stamp`, `seed.py` or `seed-demo` against production (the CLI refuses). To copy the
existing topics and quiz questions (not users or student data) use `docs/DATA_MIGRATION.md` (backup, dry run, verify).
Order matters: **migrate schema -> create teacher -> migrate content -> deploy** (so `/health/ready` is green on first start).

## 8. Creating the production teacher (yours)
```bash
flask --app app create-teacher        # same shell variables as above; prompts for name, email and a hidden password
```
In production it refuses unless the database is exactly at the latest revision and a hidden terminal prompt is available. Public teacher
signup stays off. Details: `docs/CLI.md`.

## 9. Health-check verification
After the first manual deploy (replace the host with your service URL):
```bash
curl -s https://YOUR-SERVICE.onrender.com/health/live    # {"status":"alive"}                         -> process is up
curl -s https://YOUR-SERVICE.onrender.com/health/ready   # {"status":"ready","database":"ok","migrations":"current"}
```
`/health/ready` returns 503 with `database: unavailable` (cannot reach Neon: check `DATABASE_URL`, TLS, Neon suspended/limits) or
`migrations: mismatch | unstamped | unknown` (run section 7). Render's own probe uses `/health/live`. A cold free service can take about a
minute to answer the first request.

### Proxy count (`TRUSTED_PROXY_COUNT`): verify before changing it
Render's proxy chain has not been verified, so it stays `0`. Consequence while it is `0`: the app sees the proxy's address for every request, so the
**per-IP** login/signup limits are shared by all users (the per-account limit still works). For a small group that may be acceptable; otherwise raise
`RATELIMIT_LOGIN_IP` and `RATELIMIT_SIGNUP_IP` temporarily. To verify and then set `1` (or whatever you observe):
1. Set `TRUSTED_PROXY_COUNT=1`, redeploy manually.
2. From two different networks (e.g. home Wi-Fi and a phone), submit wrong logins until one is limited. The other network must **not** be limited.
3. From one network send requests with a forged header (`curl -H "X-Forwarded-For: 203.0.113.7" ...`) and rotate the forged value: you must still be limited
   (if rotation escapes the limit, the count is too high; if both networks are limited together, it is too low).
Record the evidence, then keep that value.

## 10. Logs and troubleshooting
Render dashboard -> your service -> **Logs** (live tail and search). Production logs are one JSON object per line (see OPERATIONS.md); every
error page shows a *Reference* that equals `request_id` in the log.
| Symptom | Likely cause / action |
|---|---|
| Deploy fails at start with a `ConfigError` message | a required variable is missing/weak (`SECRET_KEY`, `DATABASE_URL` without `sslmode=require`, `ALLOW_WEB_RETRAIN=true`...): fix in *Environment* |
| Health check fails / service restarts | check logs for the start-up error; `/health/live` needs no database |
| `/health/ready` 503 | section 9 |
| Users get "Request rejected" (400) on forms | session cookie not sent or token expired: check the site is opened over HTTPS and the page was reloaded |
| "Too many attempts" (429) for many users | per-IP limits shared while `TRUSTED_PROXY_COUNT=0` (section 9) |
| Out-of-memory restarts | the free plan has 512 MB; keep `GUNICORN_WORKERS=1` |
| First request very slow | free service spin-down plus Neon scale-to-zero: both wake on demand |

## 11. Free-tier limitations and the ephemeral filesystem
Per Render's free-instance documentation (checked 2026-11-30; re-check): the service spins down after 15 minutes without inbound traffic (about a minute to wake); 750 free
instance hours per calendar month per workspace (all free services suspended when exhausted; spun-down time is not counted); Render may restart the service at any time;
outbound SMTP ports (25, 465, 587) are blocked (the app sends no email); **local files are lost on every redeploy, restart and spin-down**; no persistent
disks, no one-off jobs, no SSH/shell, no scaling beyond one instance. Consequences here:
* A stack wake-up is two cold starts: Render (about a minute) then Neon (compute resumes on the first query). The first request after idle can be slow; `pool_pre_ping` reconnects stale connections.
* The database must be Neon; SQLite would be wiped. `AUTO_CREATE_DB` stays off.
* The app writes nothing it needs to keep; `models_ml/` is read-only at runtime and retraining is CLI-only on your machine (commit the new artifact, then deploy).
* Rate-limit counters and sessions-in-memory state reset on each wake/restart (the session itself is a signed cookie and survives).
* Check Render's and Neon's current free-plan pages; limits change.

## 12. Backup and recovery
* **Source of truth is Neon.** Take regular logical backups from your computer: `pg_dump "$DATABASE_URL" -Fc -f backup-$(date +%F).dump` (direct URL), store them
  somewhere private and test a restore into a scratch database occasionally. Neon's built-in history/branching window on the free plan is short: do not depend on it alone.
* Keep the original SQLite `database.db` copy and the migration backup (`docs/DATA_MIGRATION.md`) until production is confirmed good.
* Code and configuration are recoverable from GitHub; `SECRET_KEY` and `DATABASE_URL` live only in the Render dashboard and your password manager.
* **Recovery:** create a new Neon database -> `flask --app app db upgrade` -> `pg_restore` (or content migration) -> point `DATABASE_URL` at it -> manual deploy -> check `/health/ready`.
* Losing `SECRET_KEY` only logs users out; losing the database password means rotating it in Neon and updating `DATABASE_URL`.

## 13. Phase 10: local production-style simulation (what was and was not verified)
Run on a development machine (Linux x86_64, Python 3.13, Flask 3.1.3/Werkzeug 3.1.9, Gunicorn 23.0.0, PostgreSQL 16 with TLS enabled and a
self-signed certificate, a throw-away database, synthetic users, random throw-away `SECRET_KEY`; nothing written to the repository):

| Check | Result |
|---|---|
| `flask --app app db upgrade` on an empty PostgreSQL database over `sslmode=require` | 0001 -> 0002 applied |
| `gunicorn --config gunicorn.conf.py app:app` (the Procfile command) with `APP_ENV=production` | boots; `/health/ready` reached in about 0.8 s on the second start |
| `/health/live`, `/health/ready` | 200; ready reports database ok, migrations current |
| `ALLOWED_HOSTS`: wrong Host header | 400; `/health/live` still 200 |
| Static CSS/JS | 200 |
| CSRF | POST login without token: 400; token but no same-origin `Referer` over HTTPS (browsers send it): 400; token + Referer: accepted |
| Session cookie | `Secure; HttpOnly; SameSite=Lax`, no `Domain`; a browser-session cookie, with the 12 h lifetime enforced server-side |
| HSTS | sent only when the request is HTTPS after proxy handling (simulated with `X-Forwarded-Proto: https` and `TRUSTED_PROXY_COUNT=1`) |
| Student and teacher login, role pages, role boundaries, small-cohort suppression | 33 of 34 scripted checks passed; the 34th was a wrong expectation in my script (the session cookie has no `Expires`, see above), not an application fault |
| Start-up with: no `APP_ENV`, no/weak `SECRET_KEY`, no `DATABASE_URL`, no `sslmode`, debug on, SQLite URL, public teacher signup | each refused with a clear message; the database password was never printed; no traceback in the log |
| Worker memory after traffic | about 241 MB resident (one worker; measured locally, not on Render) |

**Not verified (only possible on real hosting):** Render build with these pins, Render's actual proxy chain and `TRUSTED_PROXY_COUNT`, Neon connectivity,
pooled-endpoint behaviour, cold-start timing, behaviour at 512 MB, TLS certificate behaviour, bandwidth and hour limits.

`create-teacher` was not run in the simulation because it (correctly) requires an interactive hidden-password prompt; synthetic users were inserted through the models instead.

## 14. Exact first-deployment sequence (all steps are yours and need your approval first)
1. **Owner decisions:** branch strategy (top of this guide), commit author e-mail (history contains a personal address), licence. These were deferred earlier.
2. **GitHub:** create an empty **private** repository (no README/licence/gitignore). Then:
   ```bash
   cd /path/to/project && git status --short                   # must print nothing
   git ls-files | grep -E "database.db|\.env$|\.db$"            # must print nothing (.env.example is expected and safe)
   git remote add origin https://github.com/YOUR-USER/YOUR-REPO.git
   git push -u origin main feature/neo-futuristic-ui
   ```
   Open a pull request `feature/neo-futuristic-ui` -> `main`; wait for the CI job to pass; review; merge. Enable branch protection afterwards.
3. **Neon:** create a project (pick a region near Render's, e.g. AWS us-west-2 for Oregon), note the **direct** connection string (keep it out of git, chat and screenshots).
4. **Migrate (your computer):** section 7, then section 8 (`create-teacher`). Optional content copy: `docs/DATA_MIGRATION.md`. Never run `seed.py`.
5. **Render:** *New -> Blueprint* -> select the repo -> paste `SECRET_KEY` and `DATABASE_URL` when prompted. For `ALLOWED_HOSTS` the service host name is only known after creation
   (it is shown on the service page and may carry a random suffix): if the form lets you leave it blank, do that and set it afterwards in *Environment*; otherwise enter your best guess and
   correct it. A wrong value is recoverable (requests get 400, `/health/live` still works). Press *Manual Deploy*.
6. **Verify:** section 9; set `ALLOWED_HOSTS`; log in as the teacher; check logs show no `ConfigError`.
7. **Proxy count:** section 9 procedure; keep `0` until evidence exists. With `0`, HSTS is not sent and per-IP login limits are shared by all users.
8. **Record** in `docs/PRODUCTION_CHECKLIST.md` what you actually observed.

## 15. Rollback
* **Application:** Render dashboard -> service -> *Events/Deploys* -> pick the previous successful deploy -> *Rollback* (or redeploy an earlier commit with Manual Deploy).
* **Configuration only:** edit *Environment*; Render redeploys. A bad `ALLOWED_HOSTS` is fixed the same way.
* **Database:** Phase 9/10 added no migrations, so an application rollback needs no schema change. Never downgrade a production migration without a fresh `pg_dump` (section 12).
* **Source:** `git revert` the offending commit on `main` (do not force-push); local safety references: `checkpoint/pre-phase10-6990b64` and the earlier `checkpoint/*` branches.
* **Go offline quickly:** Render *Suspend* the service. Student data stays in Neon.
