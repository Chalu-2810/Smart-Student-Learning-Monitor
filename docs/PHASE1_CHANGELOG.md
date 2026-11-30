# Phase 1 checkpoint — deployment foundation

## Changes
- `config.py`: environment-aware settings; SQLite local default; PostgreSQL URL normalization to `postgresql+psycopg://`; production secure-cookie settings; production defaults disable auto schema creation and public teacher signup.
- `app.py`: production secret validation, `/health` database probe, configurable host/port/debug, and optional local-only automatic table creation.
- `routes/auth.py`: public teacher signup can be disabled through configuration; development behaviour remains unchanged.
- `requirements.txt`: Gunicorn for Linux hosts and Psycopg 3 binary driver.
- `tests/test_app.py`: database health and production teacher-signup guard regression tests.
- `.gitignore`, `.env.example`, `Procfile`, and deployment/upgrade documentation.

## Verification
- Python `compileall`: passed.
- PostgreSQL URL normalization checks: passed for `postgres://` and `postgresql://`.
- SQLite URL pass-through check: passed.
- Production configuration defaults check: passed.
- Full pytest suite: not executable in the packaging environment because Flask and Flask-SQLAlchemy are not installed and package repository access is unavailable. Run `pip install -r requirements.txt` and `pytest -q` locally before proceeding.

## Important deployment gate
Production automatic schema creation is disabled. Do not deploy against an empty Neon database until Phase 2 creates and applies the Alembic baseline migration. The existing `seed.py` drops all tables and must never be run against production.
