# Operations (Phase 2, Step 8)

## Health endpoints
| Endpoint | Purpose | Database? | Success | Failure |
|---|---|---|---|---|
| `GET /health/live` | the process is up and answering | **no** | 200 `{"status":"alive"}` | n/a |
| `GET /health/ready` | safe to receive traffic | yes, read-only | 200 `{"status":"ready","database":"ok","migrations":"current"}` | **503** `{"status":"not_ready","database":"ok\|unavailable","migrations":"current\|mismatch\|unstamped\|unknown"}` |
| `GET /health` | legacy combined check, kept for compatibility (connectivity only) | yes | 200 `{"status":"ok","database":"connected"}` | 503 |

* Readiness runs `SELECT 1`, then reads the Alembic revision (`alembic_version`) and compares it with the application's **head**
  (`migrations/versions`). Anything other than an exact match is 503: behind, ahead, unknown, or unstamped.
* All three are read-only: no tables are created, nothing is seeded, stamped or upgraded (on PostgreSQL the readiness transaction is
  `READ ONLY`). Responses contain only the status words above: no URLs, credentials, revision ids, exception text or stack traces. Details
  go to the log (type of error only, never the message of a database driver error).
* Responses carry `Cache-Control: no-store`; the endpoints are public, GET-only, not rate-limited and need no CSRF token.
* **Which one to use as the platform health check:** use `/health/live`. Pointing a platform probe at `/health/ready` (or `/health`) makes a
  database query every few seconds, which would keep a scale-to-zero Neon compute awake and use up free-tier hours. Use `/health/ready` for
  deployment gates (for example a smoke test after a release) or a monitor with a long interval.

## Logging
* Standard library `logging` only. One handler on the root logger writes to **stderr**; Render, Docker and Gunicorn all collect it.
* `LOG_FORMAT=json` (default in production) writes one JSON object per line: `time`, `level`, `logger`, `message`, and for request-time
  records `request_id`, `method`, `path` (no query string), `endpoint`, plus `exception` (full traceback) for errors. `LOG_FORMAT=text`
  (default elsewhere) is human readable. `LOG_LEVEL` (default `INFO`) accepts DEBUG/INFO/WARNING/ERROR/CRITICAL.
* **Redaction** is applied to the final text of every record from every library (message, arguments and traceback):
  credentials inside URLs; the exact `SECRET_KEY` and database password/user; any `password`, `secret`, `token`, `csrf`, `session`,
  `api_key`, `authorization`, `credential` value (`key=value`, `key: value`, JSON/dict forms); bearer/basic tokens; `Cookie`/`Set-Cookie`
  values; and email addresses (`[email]`). Request bodies and query strings are never logged by the application (a test scans `routes/`).
  Redaction is a safety net, not permission to log secrets: do not add logging of request data.
* **Request id.** Every response has an `X-Request-ID` header, every request-time log line carries it, and the generic 500 page shows it as
  "Reference". A user can quote it and you can find the traceback.
* **User-facing errors are generic** (404, 403, 400, 409, 429 and 500 pages). Tracebacks only go to the log.
* Gunicorn's access log is enabled but omits the query string: `client "METHOD /path HTTP/1.1" status bytes ms`. Behind a proxy the client
  address is the proxy's until `TRUSTED_PROXY_COUNT` is configured (and Gunicorn is not told to trust forwarded headers).

### Inspecting logs on a host
* **Render:** dashboard -> the service -> **Logs** (live tail, search, filter by time); or `render logs` with the Render CLI. Search for
  `"level": "ERROR"` or a user's `Reference` id (`"request_id": "..."`). Render keeps logs for a limited time on the free plan: export what you need.
* **Local / container:** logs are on the terminal (stderr). `LOG_FORMAT=json python -m gunicorn ... 2>&1 | jq 'select(.level=="ERROR")'`.
* Each line is self-contained JSON, so any log tool (jq, Render search, Loki) can filter on fields.

## Gunicorn
`Procfile`: `web: gunicorn --config gunicorn.conf.py app:app`. `app:app` is the module-level app built by `create_app()`, which validates
configuration fail-closed: a bad `APP_ENV`, weak `SECRET_KEY` or missing/insecure `DATABASE_URL` stops the worker booting. Importing the app
never trains a model and never writes to `models_ml/` (predictions only read the stored model; training is the CLI command
`flask --app app train-risk-model`).

| Setting | Value | Why |
|---|---|---|
| `bind` | `HOST:PORT`, default `0.0.0.0:8000` (platform sets `PORT`) | listen on all container interfaces on the platform's port; invalid `PORT` aborts startup |
| `workers` | **1** (`GUNICORN_WORKERS`, 1-8) | the app loads scikit-learn/pandas (roughly 150-250 MB per process) and the free tier has 512 MB, so a second process risks an out-of-memory kill; one process also keeps the in-memory rate limiter correct (SECURITY.md) |
| `worker_class` / `threads` | `gthread` / **4** (`GUNICORN_THREADS`, 1-32) | threads share the single process's memory and overlap database waits, which are the usual blocking time here; SQLAlchemy sessions are per-thread (scoped) |
| `timeout` | **60 s** (`GUNICORN_TIMEOUT`, 10-300) | longer than any normal request (the slowest page scores every student, linear in class size) but shorter than the old 120 s, so a hung connection cannot pin the only worker for two minutes; DB `connect_timeout` is 15 s |
| `graceful_timeout` / `keepalive` | 30 s / 5 s | finish in-flight requests on restart; cheap connection reuse behind a proxy |
| `preload_app` / `reload` | off / off | each worker builds its own app so database connections are never forked; no dev reloader |
| `worker_tmp_dir` | `/dev/shm` if present | heartbeat files in memory, avoids false timeouts on slow container disks |
| `forwarded_allow_ips` | **not set** | proxy headers are trusted only via the app's `TRUSTED_PROXY_COUNT`, never assumed |

The previous Procfile used 2 workers x 4 threads, timeout 120. Whether one worker is fast enough is unmeasured: there is no load test.

### Proxy configuration (not verified)
`TRUSTED_PROXY_COUNT` defaults to 0 and production logs a warning at that value. What Render's proxy chain actually looks like has **not been
verified**, so no value is assumed. Before relying on client IPs (rate limits) or the HTTPS scheme (HSTS, secure redirects), deploy, call an
endpoint that echoes `request.remote_addr`/`X-Forwarded-For` from a known address, and set the count to what you observe.

### Startup behaviour
Gunicorn starts, imports `app`, creates the application, and serves. No migrations, seeding or training happen at startup; run migrations
as a separate release step (`flask --app app db upgrade`) and check `/health/ready` afterwards.
