# Enterprise Upgrade Roadmap

## Architecture decision
- Local development: preserve SQLite and the existing `database.db` workflow.
- Hosted production: use Neon PostgreSQL through `DATABASE_URL` and Psycopg 3.
- Application: preserve Flask, Jinja templates, existing student/teacher routes, and current ML modules.
- Hosting target: Render web service, GitHub source control, Neon PostgreSQL free tier.
- Cost caveat: free-tier quotas, sleeping, database compute and retention policies can change; verify provider limits before launch.

## Phase 0 — Baseline and preservation (completed)
- Inspect the existing ML Edition archive and current application structure.
- Preserve existing SQLite data, model artifacts, student/teacher flows and tests.
- Establish a clean checkpoint before feature work.

## Phase 1 — Deployment foundation (completed in this checkpoint)
- Environment-aware configuration for development and production.
- Keep SQLite as the local default; normalize PostgreSQL URLs for Psycopg 3.
- Require a strong production secret key.
- Add a database-aware `/health` endpoint.
- Add Gunicorn and Psycopg 3 deployment dependencies.
- Add a production Procfile, `.gitignore`, and `.env.example`.
- Disable automatic schema creation and public teacher self-registration by default in production.
- Add health and production teacher-signup regression tests.

## Phase 2 — Database portability and migrations (next)
- Add Flask-Migrate/Alembic and a reviewed baseline migration for all existing tables.
- Test migrations against a fresh PostgreSQL database and a copy of the SQLite database.
- Provide a one-time, repeatable SQLite-to-PostgreSQL data migration utility.
- Validate foreign keys, indexes, timestamps, booleans, and row counts after migration.
- Never run the destructive demo `seed.py` against production.

## Phase 3 — Application security
- Add CSRF protection to every state-changing form.
- Add login and signup rate limiting and safer password policy.
- Keep teacher account creation restricted to institution administrators in production.
- Add secure session settings, security headers, input validation, and audit events.
- Review authorization checks on every teacher/student route and record ownership.

## Phase 4 — Production operations
- Structured logging with request IDs and no sensitive student content in logs.
- Consistent error responses, database timeouts, and graceful startup/shutdown.
- Backup/export and restore procedures for student records.
- Dependency and secret scanning; CI tests and build checks.

## Phase 5 — Learning intelligence
- Integrate the trained NLP classifier into doubt submission behind a feature flag and fallback.
- Add model versioning, reproducible training, evaluation reports and model metadata.
- Add confidence/uncertainty messaging and human review for risk alerts.
- Keep synthetic-data metrics clearly separated from real-world validation.
- Add recommendation feedback and intervention outcome tracking.

## Phase 6 — Institutional features and UX
- Institution/class/section management and teacher assignment.
- Student roster imports with validation and duplicate handling.
- Attendance/engagement reporting, downloadable CSV/PDF reports and notifications.
- Accessibility, responsive layouts, pagination, search and filters.

## Phase 7 — CI, deployment and release
- Run the full test suite on supported Python versions.
- Build and verify a production artifact.
- Deploy Render only after Phase 2 migrations are ready.
- Configure Neon connection string and strong secrets in host environment settings.
- Run smoke tests for health, signup/login, student quiz, teacher analytics and ML endpoints.
- Document free-tier limitations, cold starts, backups and recovery.

## Release gates
- No phase may remove or silently alter existing student/teacher workflows.
- Every database change requires a migration and regression tests.
- No real student data may be used for model training without documented consent, governance and privacy review.
- ML risk scores are advisory only and must not determine grades, access, discipline or other consequential outcomes.
- Do not claim production readiness until PostgreSQL migration, security checks and hosted smoke tests pass.
