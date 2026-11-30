# Phase 6: Intelligence dashboard and Data Science Lab

New: `services/ml_eval.py` (read-only evaluation, verification gate, diagnostics, drift, capability matrix), `/intelligence/lab`,
`/intelligence/api/lab/evaluation`, `/intelligence/api/lab/drift` (teacher-only, GET-only), `static/js/lab.js`, `static/css/lab.css`,
`templates/intelligence/lab.html`, redesigned `intelligence/overview.html`, `docs/ML_AUDIT.md`.
Changed: `config.py` (production rejects `MIN_COHORT_SIZE` below 5), `routes/intelligence.py` (additive), sidebar/breadcrumbs, route-matrix test.
Unchanged: models, migrations, `models_ml/`, `data/`, `services/ml/`, training, auth, CSRF, CSP, SRI. No new dependency.

Integrity: metrics are shown only if the recomputed hold-out metrics equal those stored at training time; otherwise they are withheld with a fixed reason.
Everything model-related is labelled synthetic. SHAP is not claimed; rule-based factors are labelled as rules.
Privacy: the Lab shows no student data except drift, which is withheld below 30 students and returns scalar per-feature PSI only.
Rollback: `git revert <phase6-commit>` or, before any push, `git reset --hard checkpoint/pre-phase6-4c6784a`.
