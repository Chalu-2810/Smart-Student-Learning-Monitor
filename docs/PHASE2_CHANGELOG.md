# Phase 2 changelog (enterprise upgrade)

Rules: no rebuild, no feature removal, SQLite keeps working locally, `database.db`,
`models_ml/*`, `data/*` and training scripts are never modified, nothing is deployed
without explicit approval.

## Step 1 - Safety net (dependencies, tests, Python pin, gitignore)
- `requirements.txt`: every runtime dependency pinned exactly (adds an explicit `SQLAlchemy==2.1.8`).
- `requirements-dev.txt`: runtime + `pytest==9.2.0`.
- `constraints.txt`: full transitive pin set from a clean install (Python 3.13).
- `.python-version`: `3.13` (Render reads this file; a partial version is accepted there).
- `pytest.ini`, `conftest.py`: standard test config plus a session guard that fails the run if
  `database.db`, `models_ml/` or `data/` change.
- `tests/test_repo_hygiene.py`: pin, installed-version, Python-pin and `.gitignore` checks.
- `.gitignore`: local databases, backups/dumps, key material, build output; ML artifacts and
  datasets deliberately stay tracked.

## Step 2 - Fail-closed configuration
- `config.py` rewritten as a pure `build_config(environ)`; `ConfigError` on any unsafe/missing setting.
- `APP_ENV` required (`development|testing|production`); no default, typo hints, never falls back to dev.
- Production: strong `SECRET_KEY`, PostgreSQL `DATABASE_URL` with TLS, no debug / auto-create / public teacher signup.
- Environment-aware pool options (PostgreSQL only); SQLite keeps `pool_pre_ping` only.
- `TRUSTED_PROXY_COUNT` -> ProxyFix on `X-Forwarded-For/-Proto` only (default 0).
- `create_app(environ=None)` stays backward compatible. `conftest.py` forces `APP_ENV=testing` + in-memory DB.
- Behaviour change: starting the app without `APP_ENV` now fails (documented in README and docs/CONFIGURATION.md).

## Step 3 - Flask-Migrate foundation
- Added `Flask-Migrate==4.1.0` (Alembic 1.20.1, Mako 1.4.3 pinned in constraints.txt).
- `models/__init__.py`: metadata naming convention (existing index names unchanged) and `migrate` object.
- `app.py`: `migrate.init_app(app, db, render_as_batch=True)` inside `create_app()`.
- `config.py`: `AUTO_CREATE_DB` now defaults to off in every environment (opt-in for local dev only).
- `migrations/`: Flask-Migrate scaffold (env.py: `disable_existing_loggers=False`), `0001` baseline, `0002` indexes.
- Finding: the shipped database.db's `learning_activities` was hand-created without its three model indexes
  (and with AUTOINCREMENT). Baseline mirrors the shipped schema; `0002` adds the indexes idempotently.
  This corrects the Phase 2 audit statement that the schema was identical to the models.
- `tests/test_migrations.py` (44 tests), all on temporary databases.

## Step 4 - Foreign-key correctness and student topic validation
- Deletion policy (docs/DELETION_POLICY.md): questions with answers and topics with student history are
  protected; unused content can be deleted; deactivation is the archival path. No migration change needed.
- `models.Topic`: `doubts`/`attempts` relationships no longer cascade deletes (no schema change).
- SQLite foreign keys enforced by default (`SQLITE_FOREIGN_KEYS`); global `IntegrityError` -> 409 safety net.
- Student topic page/quiz/doubt require an existing, active topic; results of inactive topics stay readable.
- Bounded `<int:>` URL converter (fixes SQLite OverflowError 500s); A-D answer and max-length validation (PostgreSQL parity).
- New: `services/integrity.py`, `services/validation.py`, `templates/errors/409.html`, `tests/test_fk_integrity.py` (52 tests).

## Step 5 - Secure teacher creation and guarded seeding
- `cli.py`: `flask create-teacher` (hidden prompted password, strict policy, case-insensitive unique email,
  explicit teacher role, one transaction, no plaintext anywhere, never creates tables) and `flask seed-demo`
  (development/testing + SQLite only, refuses populated databases, `--reset` with typed confirmation + backup).
- `seed.py` is now a thin wrapper around `seed-demo`; the data moved verbatim to `services/demo_data.py`
  (flush instead of commit so the caller's transaction is atomic). The old `drop_all()`/`create_all()` is gone.
- `services/validation.py`: password/email policy helpers (signup's 6-character rule unchanged).
- `tests/test_cli.py` (58 tests); `docs/CLI.md`.
- Behaviour change: `python seed.py` no longer creates the schema - run `flask db upgrade` first.

## Step 6 - Data migration tooling (SQLite -> PostgreSQL, content only)
- `flask create-teacher` hardening (production only): refuses unless the database is **exactly** at the Alembic
  head (unstamped, behind, or unreadable = refusal, nothing created); refuses to read a password unless hidden
  terminal input is available (checked before any database access; getpass's silent visible-input fallback is
  converted into a refusal). Development/testing behaviour is unchanged. `tests/test_cli_hardening.py`.
- `scripts/sqlite_to_postgres.py` (+ `--dry-run`), `scripts/verify_migration.py`, `scripts/migration_common.py`.
  Copies ONLY `topics` and `quiz_questions`, preserving primary keys; one transaction; sequences reset; source
  opened read-only; destination must be PostgreSQL at head with empty content tables; backup + typed
  confirmation required; credentials only from an environment variable and never printed.
- `tests/test_data_migration.py` (57 tests) run against a real disposable PostgreSQL 16, not mocks.
- `docs/DATA_MIGRATION.md`.
- Test fix: `test_production_accepts_random_secrets` was flaky (~5% of runs) because the Step 2 randomness
  heuristic legitimately rejects about 1 in 10,000 random keys (fail-closed; operator generates another). The
  test now allows a tiny, specific rejection rate. No production code changed.

## Step 7 - Application security hardening
- Flask-WTF 1.2.2 (global CSRF, tokens in all 11 POST forms, `<meta>` token + fetch helper) and Flask-Limiter 3.12
  (login per IP and per account, signup per IP; in-memory). New `services/security.py`, `docs/SECURITY.md`.
- Logout is POST-only; `/intelligence/retrain` is POST-only, disabled in production; new `flask train-risk-model` CLI.
- Security headers and a nonce-based CSP (no inline handlers; HSTS in production over HTTPS only); `errors/400.html`, `429.html`.
- Privacy: class-level aggregates only in teacher intelligence; `/api/at-risk/<id>` removed.
- Teacher URLs restricted to valid http(s); `safe_url` template filter; `rel="noopener noreferrer"`.
- Authorization: other students' results are 404; login timing/role/param hardening; session cleared on logout.
- Existing tests adjusted for intended behaviour changes: logout via POST, foreign result 404, CSRF tokens in the production-config test.
- `tests/test_security.py` (163 tests).

## Step 8 - Operational readiness and small-group privacy
- Small-group suppression (`MIN_COHORT_SIZE`, default 5) for all teacher intelligence pages/APIs, with merging of small risk groups so
  hidden values cannot be derived; `/api/at-risk` now returns `risk_groups` (was `risk_distribution`) plus `suppressed`, `min_cohort_size`, `notice`.
- `/health/live` (no DB) and `/health/ready` (DB + exact Alembic head, read-only, generic responses); `/health` kept unchanged.
- Redacting JSON/text logging on the standard library (`services/logging_config.py`), request ids, generic 500 page with a reference.
- `gunicorn.conf.py`: 1 worker x 4 threads, 60 s timeout; Procfile now uses the config file. No proxy trust assumed.
- `tests/test_step8_ops.py` (90 tests); Step 7 tests adjusted for the new API shape. `docs/OPERATIONS.md`.
- Test fix: `test_production_accepts_random_secrets` also tolerates the "placeholder-like" rejection (a second, equally rare,
  fail-closed reason the secret heuristic can reject a genuinely random key); no production code changed.

## Step 9 - CI/CD and deployment configuration (configuration only; nothing pushed or deployed)
- `.github/workflows/ci.yml`: runs on PRs to `main` and pushes to `main`; Python from `.python-version`; installs
  `requirements-dev.txt` with `constraints.txt`; disposable `postgres:16` service (trust auth, test-only, no password);
  `REQUIRE_POSTGRES_TESTS=1` so an unreachable database fails instead of skipping; full pytest suite; a guard allowing only
  the 3 `database.db`-dependent skips; JUnit and log artifacts; read-only permissions; no secrets, no Neon, no deploy step.
- `render.yaml`: one free Python web service, Gunicorn via `gunicorn.conf.py`, health check `/health/live`, `autoDeploy: false`,
  `SECRET_KEY` and `DATABASE_URL` as `sync: false`, `AUTO_CREATE_DB`/`ALLOW_WEB_RETRAIN`/`ALLOW_PUBLIC_TEACHER_SIGNUP` false,
  `TRUSTED_PROXY_COUNT=0` until the Render proxy chain is verified. No database resource.
- `docs/DEPLOYMENT.md` (12 required topics) and a README section; `docs/CONFIGURATION.md` aligned.
- `tests/test_deployment_config.py` (38 tests). New dev-only dependency `PyYAML==6.0.3` (not in `requirements.txt`).
- `tests/test_data_migration.py`: PostgreSQL fixtures fail (not skip) when `REQUIRE_POSTGRES_TESTS=1`; default behaviour unchanged.
