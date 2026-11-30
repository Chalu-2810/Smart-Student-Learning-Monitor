# Production checklist

Tick each item before the first real deployment and after every configuration change. **Nothing here has been done for you: the project has not
been deployed, pushed, or connected to any hosting or database account.** "Verified locally" means a test or command in this repository checks it;
it does not mean it was observed on Render or Neon.

## A. Before deploying (your actions)
- [ ] Repository is private; `git ls-files | grep -E "database.db|\.env|\.db$"` prints nothing.
- [ ] CI is green on GitHub (not yet proven: it has only been run locally).
- [ ] `pip-audit -r requirements.txt` has been re-run on the day (see PHASE9_FINAL_AUDIT.md for the dependency finding).
- [ ] `SECRET_KEY` generated with `python -c "import secrets; print(secrets.token_urlsafe(48))"`, stored in a password manager, entered only in the host dashboard.
- [ ] Neon database created; `DATABASE_URL` copied with `?sslmode=require`; direct (non-pooled) URL used for migrations.
- [ ] `flask --app app db upgrade` run from your computer; `flask --app app db current` shows the head revision.
- [ ] First teacher created with `flask --app app create-teacher` (12+ character password).
- [ ] Optional content migration done per DATA_MIGRATION.md (backup first).

## B. Environment variables (Render dashboard)
| Variable | Required value |
|---|---|
| `APP_ENV` | `production` |
| `SECRET_KEY` | random, 48+ chars |
| `DATABASE_URL` | Neon URL, `sslmode=require` |
| `ALLOWED_HOSTS` | your service host name(s), e.g. `your-service.onrender.com` (recommended; not set = Host header not validated, startup logs a warning) |
| `TRUSTED_PROXY_COUNT` | `0` until verified (DEPLOYMENT.md "Proxy count") |
| `MIN_COHORT_SIZE` | leave unset (5); values below 5 are rejected in production |
| `SESSION_LIFETIME_HOURS` | optional, default 12 |
| `AUTO_CREATE_DB`, `ALLOW_WEB_RETRAIN`, `ALLOW_PUBLIC_TEACHER_SIGNUP`, `FLASK_DEBUG` | `false` / unset (true aborts startup) |

## C. After the first manual deploy (yours; record the evidence)
- [ ] `/health/live` returns `{"status":"alive"}`; `/health/ready` returns `ready/ok/current`.
- [ ] Site loads over HTTPS; response headers include HSTS, CSP, X-Frame-Options (browser dev tools, Network tab).
- [ ] Session cookie has `Secure`, `HttpOnly`, `SameSite=Lax`.
- [ ] A request with a different `Host` header is rejected with 400 (if `ALLOWED_HOSTS` is set).
- [ ] Proxy count verified (DEPLOYMENT.md section 9), then set.
- [ ] Teacher can log in; student can sign up; a student cannot open a teacher URL; logout works.
- [ ] Logs show JSON lines and no passwords, emails or tokens.
- [ ] Take a `pg_dump` and test a restore into a scratch database once.

## D. Verified locally (automated tests in this repository)
Fail-closed configuration, weak/placeholder secrets rejected, debug/auto-create/public-teacher/web-retrain refused in production, TLS required for remote
databases, secure cookie flags in production, security headers, CSRF on every POST, role boundaries on every route, CSV formula-injection guards,
privacy threshold, health endpoints, migration reliability on SQLite and PostgreSQL.

## E. Not verified anywhere
Real Render/Neon behaviour (cold starts, proxy chain, pooled endpoints, free-tier limits), real-browser screen-reader behaviour, load or capacity,
backup restore on Neon, legal/privacy compliance.

## Rollback
Render: redeploy the previous commit (Manual Deploy -> choose a previous deploy). Database: schema changes are migrations; this release adds none.
Code: `git revert <commit>` or `git reset --hard checkpoint/pre-phase9-e61a943` locally.
