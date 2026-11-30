# Phase 9 — Final security, privacy and deployment-readiness audit

Scope: a code-and-configuration audit performed locally. **Nothing was deployed, pushed, or connected to Render, Neon or GitHub.** "Verified" below means verified by tests or tools run on a development machine with a disposable local PostgreSQL 16; it does not mean verified on hosting.

## Findings by severity

| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | High (by advisory count; Medium by exposure) | Flask 3.0.3 / Werkzeug 3.0.3 had 13 published advisories (mostly Windows-only `safe_join` device names, a `Vary: Cookie` caching issue, multipart resource exhaustion). Linux/Render exposure is low. | **Fixed**: pins raised to Flask 3.1.3 and Werkzeug 3.1.9 (existing dependencies, version bump only). `pip-audit` now reports none. Full PostgreSQL-required suite passed on these versions (only the pin-consistency test differed until the pins were updated). |
| 2 | Medium | No request-body size limit; no length caps on doubts/passwords (hashing cost, storage abuse). | **Fixed**: `MAX_CONTENT_LENGTH` (default 256 KB, 413 page), 2,000-char doubt cap, password length cap. |
| 3 | Medium | No rate limit on authenticated row-creating endpoints (doubt and quiz submission). | **Fixed**: per-user limits (`RATELIMIT_DOUBT_USER`, `RATELIMIT_QUIZ_USER`). |
| 4 | Medium (privacy) | In a class under the minimum cohort, doubt timestamps and time ordering let a teacher link a doubt to the student who was just seen asking or leaving. Wording can also identify a student. | **Mitigated, not eliminated**: below 5 students the date filter, dates and time ordering are hidden; above, dates are shown only as week. Personal-identifier warning for emails/phone-like numbers. "Anonymous" claims removed everywhere; see [PRIVACY.md](PRIVACY.md). Wording-based re-identification remains possible and is documented. |
| 5 | Low | Session cookie lifetime was Flask's default 31 days; session not cleared at login. | **Fixed**: 12 h default (configurable, 1–168), `session.clear()` before login/signup. |
| 6 | Low | No Host header validation. | **Added** optional `ALLOWED_HOSTS` (health/live exempt); production startup warns when unset. Not enforced by default because the Render host name is unknown until deployment. |
| 7 | Low | Signup minimum password length is 6. | **Open** (kept to avoid breaking existing accounts/tests). Recommend 10+. |
| 8 | Low | Doubt status URL uses sequential integer id. | **Open**; authorization is checked server-side (tested), so it is not an IDOR, but ids are enumerable. |
| 9 | Low | Rate limiter is in-memory, per process. | **Open**; correct for the single-worker config, ineffective if workers or instances are added. Needs Redis for scale-out. |
| 10 | Low | Missing indexes on several foreign keys (`quiz_attempts.student_id/topic_id`, `doubts.student_id/topic_id/created_at`, `quiz_answers.attempt_id`, `quiz_questions.topic_id`). | **Open, no migration added.** No measurement was made at realistic scale, so no performance claim is made either way. PostgreSQL does not index FK columns automatically. Reconsider if data grows. |
| 11 | Informational | No email verification, password reset, account deletion, or retention policy. | Open; documented in README and PRIVACY. |
| 12 | Informational | Teacher accounts cannot be self-registered in production (by design); first teacher must be provisioned via CLI. | Documented in DEPLOYMENT. |
| 13 | Informational | `X-Forwarded-*` trust is controlled by `TRUSTED_PROXY_COUNT` (default 0). If Render's proxy is not trusted, client IP-based limits see the proxy address. | Documented; set after verifying on hosting. |

No Critical findings were identified. This is the absence of findings from this review, not a proof of absence.

## What the audit covered and how
- **Every route** is exercised by systematic tests: anonymous access, role boundaries (student vs teacher on every route), CSRF on every POST, IDOR on student records and doubts, error pages free of stack traces and secrets, security headers.
- Existing controls re-confirmed: CSRF, nonce CSP, SRI on both CDN files, Werkzeug password hashing (library default), HttpOnly/Secure/SameSite cookies in production, redirect validation (`url_problem`), parameterised SQLAlchemy queries, CSV formula-injection guard, redacting logs, fail-closed config.
- **Not performed:** penetration testing, fuzzing, third-party code review, or scanning of the hosted service.

## Database
- Same migrations (0001, 0002); none added. No destructive operations; the original `database.db` was never touched (checksum verified).
- Suite passes on SQLite and PostgreSQL 16. Production requires `sslmode=require`.
- Pooling: SQLAlchemy defaults with pre-ping as configured; Neon free-tier connection limits and cold-start behaviour are **not verified**.
- Backups: Neon-side; see PRODUCTION_CHECKLIST. Restore has never been exercised.

## Production configuration
Fail-closed startup (`APP_ENV` required), debug off, secrets only from environment, no secrets printed (tested), safe error pages, proxy and host handling documented. Locally verified by `tests/test_config*.py`, `tests/test_deployment_config.py`, `tests/test_phase9_security.py`. **Hosting behaviour (Render start, health check, env injection, cold starts) is not verified.**

## Deployment readiness
Configuration is prepared (`Procfile`, `gunicorn.conf.py`, `render.yaml`, CI). Blueprint was never applied. Free-tier limits (sleep after inactivity, cold start delay, 0.1 CPU/512 MB) apply and have not been measured. See [DEPLOYMENT.md](DEPLOYMENT.md) and [PRODUCTION_CHECKLIST.md](PRODUCTION_CHECKLIST.md).

## Accessibility
Automated axe-core runs at five widths in Phase 8 and again on the changed doubt pages. Automated tools find only a subset of issues. **No real NVDA/JAWS/VoiceOver or real-device testing was done.** Owner checklist: [ACCESSIBILITY_CHECKLIST.md](ACCESSIBILITY_CHECKLIST.md).

## Performance and reliability
Evidence limited to existing query-count tests (no N+1 on the audited pages) and the `DOUBT_LIMIT=200` cap. **No load test, benchmark, or capacity claim is made.** One Gunicorn worker × 4 threads is a configuration choice, not a measured capacity.

## ML integrity
Models, artifacts, dataset, generator, training code and stored metrics are unchanged (artifact SHA-256s and metrics pinned by `tests/test_ml_integrity_phase9.py`). The app continues to disclose synthetic data and evaluation, label leakage, train-serve mismatch, no real-world validation, rule-based (not SHAP) explanations. See [ML_AUDIT.md](ML_AUDIT.md).

## Readiness rating
**Suitable for a supervised demo or coursework deployment with synthetic/demo data once the owner completes the production checklist. Not ready for real student data**: it lacks a legal/privacy review, password reset, email verification, retention/deletion tooling, and hosted-environment verification. Rating: *Ready for a controlled demo deployment; not production-ready for real personal data.*

## Rollback
- Code: `git checkout checkpoint/pre-phase9-e61a943` (or `git revert` the Phase 9 commit). `main` is untouched at `710207b`.
- Dependencies: revert the Flask/Werkzeug pins to 3.0.3 only if a regression is found (this reintroduces known advisories).
- Database: no migrations were added in Phase 9, so no schema rollback is needed.
- Hosting: Render "Rollback" to the previous deploy; see PRODUCTION_CHECKLIST.

## Recommended next steps
1. Owner review of this report, then explicit approval before any push or deployment.
2. Raise the signup password minimum; consider rotating doubt ids to opaque tokens.
3. Run the manual accessibility checklist with a real screen reader.
4. After deployment to a free tier, verify health checks, cold starts and cookie flags over HTTPS, and set `ALLOWED_HOSTS` and `TRUSTED_PROXY_COUNT`.
5. Measure FK-index effect on real data volumes before adding a migration.
6. Obtain a data-protection review before any real student data is used.
