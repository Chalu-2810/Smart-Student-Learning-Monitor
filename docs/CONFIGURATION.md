# Configuration reference (Phase 2, Step 2)

The application is **fail-closed**. `config.py` validates the environment when the app is created
(including at `import app`, which is how Gunicorn loads it). If anything is missing or unsafe, startup
stops with a `ConfigError` that names the problem - never the secret or the database URL.

## APP_ENV (required)
`development`, `testing` or `production` (case-insensitive). Missing, empty or any other value
(e.g. `prod`, `prodction`) is an error; nothing falls back to development settings.

| Setting | development | testing | production |
|---|---|---|---|
| Database | SQLite file unless `DATABASE_URL` set | any | PostgreSQL only, required, TLS required for remote hosts |
| `SECRET_KEY` | optional (dev fallback)* | optional | required, strong |
| `DEBUG` | on (`FLASK_DEBUG` overrides) | off | must not be on |
| `AUTO_CREATE_DB` | off (opt-in `true`) | off (opt-in) | must not be on |
| `ALLOW_PUBLIC_TEACHER_SIGNUP` | on | on | must not be on |
| Secure cookies / https URLs | no | no | yes |

\* Development with a non-SQLite `DATABASE_URL` requires a strong `SECRET_KEY`.

`SQLITE_FOREIGN_KEYS` (default `true`) makes SQLite enforce foreign keys like PostgreSQL; `false` opts out.

Boolean variables accept `true/false/1/0/yes/no/on/off`; anything else is an error.

## Production SECRET_KEY rules
At least 32 characters; not the development default or the `.env.example` placeholder; no marker such
as `password`, `secret`, `changeme`, `replace`, `example`, `default`, `12345`; enough randomness
(>= 10 distinct characters, >= 3 bits/char). Generate one:
`python -c "import secrets; print(secrets.token_urlsafe(48))"`

## Reverse proxy (TRUSTED_PROXY_COUNT)
Default `0`: forwarded headers are ignored. With `N` (0-5) the app trusts the last `N` entries of
`X-Forwarded-For` and `X-Forwarded-Proto` (Werkzeug `ProxyFix`). `X-Forwarded-Host/-Port/-Prefix` are
never trusted. Set `N` to the exact number of proxies between the internet and Gunicorn. Render's proxy
chain has **not** been verified, so `render.yaml` keeps `0`; raise it only after the black-box check in
DEPLOYMENT.md ("Proxy count"). Too high a value lets clients spoof their IP; `0` behind a proxy makes every
user share one IP for the per-IP rate limits.

## Database pool (PostgreSQL only; SQLite always gets just `pool_pre_ping`)
| Variable | Default | Range |
|---|---|---|
| `DB_POOL_SIZE` | 5 | 1-50 |
| `DB_MAX_OVERFLOW` | 5 | 0-50 |
| `DB_POOL_TIMEOUT` (s) | 30 | 1-300 |
| `DB_POOL_RECYCLE` (s) | 280 (below Neon's 5-minute idle suspend) | 30-3600 |
| `DB_CONNECT_TIMEOUT` (s) | 15 | 1-120 |
| `DB_DISABLE_PREPARED_STATEMENTS` | false | bool; sets psycopg `prepare_threshold=None` for pooled endpoints if needed |

## Local Windows development
The app does not read `.env` files; set variables in the shell for that session.

PowerShell:
```powershell
cd path\to\project
venv\Scripts\Activate.ps1
$env:APP_ENV = "development"
python app.py            # http://127.0.0.1:5000 ; uses the existing database.db
```
Command Prompt: `set APP_ENV=development` then `python app.py`.
To keep it for future PowerShell sessions: `setx APP_ENV development` (then open a new terminal).
`python seed.py`, `flask --app app ...` and `pytest` follow the same rule (pytest sets `testing`
itself and always uses an in-memory database).

## Render production (set in the Render dashboard -> Environment; never commit these)
| Key | Value |
|---|---|
| `APP_ENV` | `production` |
| `SECRET_KEY` | random 48+ chars you generate yourself (`render.yaml` marks it `sync: false`; it is typed in the dashboard) |
| `DATABASE_URL` | Neon connection string incl. `?sslmode=require` (direct endpoint for migrations) |
| `TRUSTED_PROXY_COUNT` | `0` until verified (see above) |
| `PYTHON_VERSION` | do not set; Render reads `.python-version` (3.13) |

Do not set `FLASK_DEBUG`, `AUTO_CREATE_DB` or `ALLOW_PUBLIC_TEACHER_SIGNUP` to true; startup will fail.
`render.yaml` and the start command are in the repo; see DEPLOYMENT.md.

## Security settings (Step 7; details in SECURITY.md)
| Variable | Default | Notes |
|---|---|---|
| `CSRF_ENABLED` | true (dev/prod) | `false` only allowed with `APP_ENV=testing` |
| `RATELIMIT_ENABLED` | true (dev/prod) | `false` only allowed with `APP_ENV=testing` |
| `RATELIMIT_LOGIN_IP` | `10 per minute;100 per hour` | Flask-Limiter syntax; invalid values fail at startup |
| `RATELIMIT_LOGIN_ACCOUNT` | `5 per minute;30 per hour` | per submitted email |
| `RATELIMIT_SIGNUP_IP` | `10 per minute;60 per hour` | |
| `ALLOW_WEB_RETRAIN` | true in dev/testing, false in production | enabling it in production is a startup error; use `flask --app app train-risk-model` |

## Phase 9 settings
| Variable | Default | Notes |
|---|---|---|
| `ALLOWED_HOSTS` | empty (not enforced; production logs a warning) | comma-separated host names, e.g. `your-service.onrender.com,.example.org` (a leading dot also allows subdomains). Other `Host` headers get HTTP 400; `/health/live` is exempt. No scheme, path or port |
| `SESSION_LIFETIME_HOURS` | 12 | 1-168. Age after which a signed session cookie is refused |
| `MAX_REQUEST_KB` | 256 | 16-4096. Larger request bodies get HTTP 413 (the app has no uploads) |
| `RATELIMIT_DOUBT_USER` | `20 per hour` | per signed-in student, `POST /student/doubt` |
| `RATELIMIT_QUIZ_USER` | `60 per hour` | per signed-in student, `POST /student/quiz/<id>` |

## Operations and privacy settings (Step 8; details in OPERATIONS.md and SECURITY.md)
| Variable | Default | Notes |
|---|---|---|
| `MIN_COHORT_SIZE` | 5 | 2-1000. Smaller groups are hidden or merged in teacher statistics |
| `LOG_LEVEL` | `INFO` | DEBUG, INFO, WARNING, ERROR, CRITICAL |
| `LOG_FORMAT` | `json` in production, `text` elsewhere | |
| `PORT` / `HOST` | `8000` / `0.0.0.0` | read by `gunicorn.conf.py` |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` | 1 / 4 / 60 | bounded; invalid values abort startup |
