# Phase 7: Interactions, Filters and Exports

## Filters (all validated in `services/filters.py`, bound query parameters, invalid values dropped and reported inline)
- Student progress: topic, performance band (strong 80+, good 60-79, developing 40-59, review <40), date range. Narrows the attempt history table and trend chart; summary KPIs stay whole-history.
- Student dashboard: topic search + status. Student doubts: status + topic.
- Teacher doubts: existing filters + date range, preserved across status updates.
- Not added: date filters on aggregate analytics (would allow differencing), academic-year/class filters (no such data).

## CSV exports (`services/exports.py`: formula-injection guard, safe filenames, `no-store`, `nosniff`, rate-limited, max 5000 rows)
| Route | Who | Content |
|---|---|---|
| `/student/export/attempts.csv`, `/student/export/doubts.csv` | student | own records only, same filters as the page |
| `/teacher/export/analytics.csv` | teacher | on-screen analytics, suppressed values stay "Withheld" |
| `/teacher/export/question-analysis/<id>.csv` | teacher | per-question bands, cohort rules R1/R4/R6 |
| `/intelligence/export/model-evaluation.csv` | teacher | model metrics, every row labelled "Synthetic hold-out" |
No individual-student rows or doubt text are exported to teachers. No PDF/Excel dependency was added.

## Interaction/accessibility
`static/js/chart-a11y.js` (arrow-key tooltips + live region, `aria-pressed` series toggles on real datasets), `static/js/ui.js` (collapsible mobile filter panel, honest busy state), `static/css/interactions.css`. No infinite animations; reduced motion unchanged.

## Rollback
`git reset --hard checkpoint/pre-phase7-4eedfc4` (or `git revert <phase7 commit>`). No migration or data change.
