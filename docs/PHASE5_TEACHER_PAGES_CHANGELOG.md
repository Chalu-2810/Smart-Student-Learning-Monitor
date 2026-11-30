# Phase 5: teacher experience, analytics and privacy

Redesigned: dashboard, topics, topic form, quiz questions, doubts, analytics, new question-analysis page
(`/teacher/analytics/topic/<id>`, additive), intelligence overview. Existing routes and form fields are unchanged.

Backend changes (only): `routes/teacher.py` (search/filters, filter-preserving doubt redirect, generic delete messages, new route),
`services/analytics.py` (rewritten, privacy-safe; legacy unsuppressed functions removed), `services/privacy.py` (new),
`services/intelligence.py` (shared helpers; `data_quality` totals follow rule R2).

Behaviour changes to note: delete-protection messages no longer include counts; doubts show date without time and
"Doubt" rows have no "Anonymous #id" label; analytics no longer uses an inline script; correct/incorrect and participation shares are withheld when small.
Not changed: models, migrations, ML artifacts, training, datasets, authentication, CSRF, CSP, SRI.

Rollback: `git revert <phase5-commit>` or, before any push, `git reset --hard checkpoint/pre-phase5-490f6cb`.
