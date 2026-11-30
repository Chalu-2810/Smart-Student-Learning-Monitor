# Redesign Phase 3 changelog: public pages
Branch `feature/neo-futuristic-ui`, on top of Phase 2 (`c46f248`).

Redesigned: landing (`templates/index.html`), login, signup. Added `static/css/public.css`, `static/js/auth.js`, `templates/components/flashes.html`,
8 icons in the shared sprite, `tests/test_public_pages.py`. `base.html` gained a `{% block flashes %}` (markup unchanged).
Removed: the unconditional demo-credentials box and its CSS class.
Unchanged: routes, form field names, validation, status codes, redirects, models, migrations, ML, dashboards, security services.
Test edits: `tests/test_security.py` (login-enumeration test now masks the visitor's own echoed email), `tests/test_design_system.py` (retired `auth-demo`).
Rollback: `git revert <phase-3 commit>`; Phase 2 stays intact.
