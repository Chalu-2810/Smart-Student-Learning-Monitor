# Smart Student Learning Monitoring System — ML Edition

A Flask + SQLAlchemy learning platform with student and teacher workflows, a privacy-aware analytics layer, and an **experimental** ML risk screen trained on **synthetic** data.

> **Status.** This project has **not been deployed**, pushed to a remote, or connected to any hosting or database account. Everything below describes local behaviour that the test suite checks, plus deployment *configuration* that has never been exercised on Render or Neon. It has not been reviewed against any data-protection law and must not be used with real student data without that review (see [docs/PRIVACY.md](docs/PRIVACY.md)).

## What it does
- **Students**: topics, 10-question quizzes scored on the server, progress with filters and CSV export of their own records, doubts (name hidden from teachers), their own learning insights.
- **Teachers**: topic and quiz management, student doubts without names, class analytics and question analysis that hide or merge any group smaller than `MIN_COHORT_SIZE` (5 in production), aggregate CSV exports, an intelligence overview and a Data Science Lab.
- **UI**: dark-only "Neo-Futuristic" design system (`static/css/*.css` built into `style.css` by `scripts/build_css.py`), keyboard-accessible, responsive from 320 px.

## Architecture
```
app.py              application factory, error handlers, health route
config.py           fail-closed environment configuration (APP_ENV required)
models/             SQLAlchemy models (User, Topic, QuizQuestion/Attempt/Answer, Doubt, LearningActivity)
migrations/         Alembic revisions (0001 baseline, 0002 indexes); schema is never created at startup in production
routes/             auth, student, teacher, intelligence blueprints
services/           security (CSRF, CSP, headers, limits), privacy rules, analytics, filters, exports, doubt_privacy,
                    ml_eval (read-only model evaluation), health, logging (redacting), validation
services/ml/        feature engineering, training and prediction code (not modified after the Phase 6 audit)
models_ml/, data/   shipped model artifacts and the synthetic dataset (read-only at runtime)
templates/, static/ Jinja templates, CSS modules, small vanilla-JS files (no inline scripts; CSP with nonces)
tests/              ~1,220 tests (SQLite by default; PostgreSQL when TEST_POSTGRES_URL is set)
docs/               security, privacy, configuration, deployment, operations, ML audit, checklists, phase changelogs
```

## Quick start (local development, SQLite)
Requires Python 3.13 (`.python-version`).
```bash
python -m venv venv && source venv/bin/activate          # Windows: venv\Scripts\Activate.ps1
pip install -r requirements.txt -c constraints.txt
export APP_ENV=development                                # Windows PowerShell: $env:APP_ENV = "development"
flask --app app db upgrade                                # creates database.db from the migrations (new database only)
python seed.py                                            # optional demo data; refuses a database that already has data
python app.py                                             # http://127.0.0.1:5000
```
`APP_ENV` is mandatory; the app refuses to start without it. An existing `database.db` from an older version must be **stamped, not upgraded** (see [docs/MIGRATIONS.md](docs/MIGRATIONS.md)). Demo accounts (development only): `student@example.com` / `Student@123`, `teacher@example.com` / `Teacher@123`.

## Tests
```bash
pip install -r requirements-dev.txt -c constraints.txt
APP_ENV=testing pytest tests -q                           # SQLite only; PostgreSQL tests are skipped without a server
```
Full run with PostgreSQL required (what CI does; point `TEST_POSTGRES_URL` at a **throw-away** server, the tests create and drop their own databases):
```bash
APP_ENV=testing TEST_POSTGRES_URL=postgresql://postgres@127.0.0.1:5432/postgres REQUIRE_POSTGRES_TESTS=1 pytest tests -q -rs
```
With `REQUIRE_POSTGRES_TESTS=1` an unreachable server is a failure, not a skip. A clean checkout skips only the tests that need the git-ignored local `database.db`.

## Configuration
Environment variables only (no `.env` files are read). Key ones (full reference: [docs/CONFIGURATION.md](docs/CONFIGURATION.md)):

| Variable | Development | Production |
|---|---|---|
| `APP_ENV` | `development` | `production` (required) |
| `SECRET_KEY` | optional dev fallback | required, random, 32+ chars; placeholders rejected |
| `DATABASE_URL` | SQLite file if unset | required, PostgreSQL with `sslmode=require` |
| `ALLOWED_HOSTS` | unset | your service host name (recommended; startup warns when unset) |
| `TRUSTED_PROXY_COUNT` | `0` | number of proxies in front of the app, set only after verifying |
| `MIN_COHORT_SIZE` | 5 (2 allowed) | 5 or more (lower values rejected) |
| `SESSION_LIFETIME_HOURS`, `MAX_REQUEST_KB`, `RATELIMIT_*` | defaults | defaults are production-safe |
| `AUTO_CREATE_DB`, `ALLOW_PUBLIC_TEACHER_SIGNUP`, `ALLOW_WEB_RETRAIN`, `FLASK_DEBUG` | off | must not be enabled (startup fails) |

## Security and privacy (summary)
CSRF on every POST, nonce-based CSP with Subresource Integrity for the two CDN files, secure/HttpOnly/SameSite cookies in production, per-IP and per-account login limits and per-user limits on doubt/quiz submissions, role checks on every route, student record isolation, CSV formula-injection guard, redacting logs, small-group suppression for teacher analytics. Details and limitations: [docs/SECURITY.md](docs/SECURITY.md), [docs/PRIVACY.md](docs/PRIVACY.md). Doubts are **not anonymous**: names are hidden, but wording can identify a student in a small class.

## Machine-learning limitations (read before showing any model output)
- The risk model was trained on **synthetic data**, not on real students. Its metrics (recall 0.923, F1 0.893, ROC-AUC 0.975 on a 280-row synthetic hold-out) measure how well it recovers the simulation. They are **not** real-world performance.
- The synthetic generator makes four top features (`doubt_count`, `open_doubt_count`, `days_since_last_attempt`, `score_std`) depend on the label (**label leakage**), so the scores are optimistic even for the synthetic data. The model was also selected using the test split.
- **Train-serve mismatch:** several simulated features take values the live definitions cannot produce, so live predictions are extrapolations and many students can be flagged High.
- The explanations are transparent threshold rules, **not SHAP**; `shap` is not installed. Risk bands are not calibrated. The doubt classifier is not used by any route and has no valid evaluation.
- There are no real outcome labels, so there is no validated student risk prediction. Never use the output to grade, rank, discipline or make consequential decisions. Full audit: [docs/ML_AUDIT.md](docs/ML_AUDIT.md). The Data Science Lab shows these limitations next to every figure.
- Retraining is a command-line operation only (`flask --app app train-risk-model`); the web retrain endpoint exists in development and is a 404 in production.

## Deployment (configuration only)
`Procfile`, `gunicorn.conf.py`, `render.yaml` and `.github/workflows/ci.yml` prepare a free Render web service with an external Neon PostgreSQL database; nothing has been applied. Follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) (branch choice, first-deployment sequence, local simulation results, rollback) and tick [docs/PRODUCTION_CHECKLIST.md](docs/PRODUCTION_CHECKLIST.md). Health checks: `/health/live` (process) and `/health/ready` (database and migration revision). Rollback: [docs/PRODUCTION_CHECKLIST.md](docs/PRODUCTION_CHECKLIST.md) and the per-phase changelogs.

## Documentation index
[CONFIGURATION](docs/CONFIGURATION.md) · [SECURITY](docs/SECURITY.md) · [PRIVACY](docs/PRIVACY.md) · [MIGRATIONS](docs/MIGRATIONS.md) · [DEPLOYMENT](docs/DEPLOYMENT.md) · [OPERATIONS](docs/OPERATIONS.md) · [PRODUCTION_CHECKLIST](docs/PRODUCTION_CHECKLIST.md) · [ACCESSIBILITY_CHECKLIST](docs/ACCESSIBILITY_CHECKLIST.md) · [ML_AUDIT](docs/ML_AUDIT.md) · [DESIGN_SYSTEM](docs/DESIGN_SYSTEM.md) · [DELETION_POLICY](docs/DELETION_POLICY.md) · [DATA_MIGRATION](docs/DATA_MIGRATION.md) · [CLI](docs/CLI.md) · [PHASE9_FINAL_AUDIT](docs/PHASE9_FINAL_AUDIT.md)

## Known limitations
No real-device or screen-reader testing; no load testing; in-memory rate limiting (one Gunicorn worker); no email verification or password reset; signup password minimum is 6 characters; no automatic data retention or self-service deletion; deployment never exercised on real hosting. See [docs/PHASE9_FINAL_AUDIT.md](docs/PHASE9_FINAL_AUDIT.md).
