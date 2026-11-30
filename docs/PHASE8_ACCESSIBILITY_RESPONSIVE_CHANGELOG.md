# Phase 8: Accessibility, responsive refinement and interaction consistency

Refinement only: no models, datasets, migrations, dependencies or CDN hosts changed. Rollback reference: `checkpoint/pre-phase8-11693e9`.

## Issues found (audit: axe-core 4.x, WCAG 2.0/2.1/2.2 A+AA and best-practice rules, 20 pages x 5 widths, plus manual keyboard review)
| # | Finding | Status |
|---|---|---|
| 1 | Lab histogram series toggles went stale after the feature selector redrew the chart (Phase 7 known issue) | Fixed |
| 2 | Teacher question form lost typed input after a validation error (redirect to an empty form) | Fixed |
| 3 | 11 scrollable `.table-responsive` regions were not keyboard-accessible (axe `scrollable-region-focusable`) | Fixed |
| 4 | Accessible names did not contain visible text (user menu, auth brand link; axe `label-content-name-mismatch`) | Fixed |
| 5 | Account-menu text was `display:none` on small screens, which would have left the button unnamed once the label was removed | Fixed (visually hidden) |
| 6 | Stand-alone links under 24 px (WCAG 2.2 target size 2.5.8) in cards, tables, breadcrumbs, footer | Fixed (min-height 24 px) |
| 7 | Destructive confirmation used `window.confirm` (not styleable, no consistent focus handling) | Replaced by a native modal `<dialog>` with Tab trap, Escape, focus return and safe default focus; `window.confirm` kept as fallback |
| 8 | No inline `style` on the progress "Breakdown" link | Fixed (class) |

## Changes
- `static/js/chart-a11y.js`: re-entrant `window.ChartA11y.enhance(canvas)`. Listeners attach once per canvas; the toggle group is rebuilt (never duplicated); hidden series are remembered by label across redraws; the live chart is looked up at event time; the last visible series cannot be hidden. `lab.js` calls it after each redraw.
- `routes/teacher.py` + `quiz_manage.html`: validation failures re-render the form (HTTP 400) with the typed values (escaped) and `aria-invalid` on empty fields. Business rules are unchanged; successful saves still redirect.
- `static/css/polish.css` (registered in `scripts/build_css.py`): target sizes, table scroll cues, dialog, disabled/busy states, forced-colours rules. Uses existing tokens.
- `static/js/ui.js`: scrollable tables become named, focusable regions and show a "scrolls sideways" hint only while they overflow.
- `static/js/main.js`: accessible confirmation dialog (built with `createElement`/`textContent`; no HTML strings).

## Remaining accessibility limitations
- Automated checks (axe, scripted keyboard tests) cannot establish full WCAG conformance; no screen-reader (NVDA/JAWS/VoiceOver) pass was performed.
- Colour contrast over gradient/glass backgrounds is reported by axe as "needs review", not as pass; token pairs were checked in Phase 1 only for solid backgrounds.
- Chart keyboard navigation announces values but Chart.js canvas content itself is not exposed to assistive technology; the equivalent data table is the accessible alternative.
- Native `<dialog>` is used; very old browsers fall back to `window.confirm`.

## Responsive findings
All audited pages (anonymous, student, teacher, intelligence) at 1440, 1024, 768, 390 and 320 px: no horizontal overflow, no console or page errors. Tables scroll inside their own region with an edge-shadow cue and a hint.

## Privacy observations (not changed; for your decision)
- The teacher doubts page shows doubt text without identity (Phase 5 policy). In very small classes the text itself, or the timing of a doubt, can identify its author. Cohort thresholds do not apply to free text. Options for a later phase: hide doubt timestamps below the cohort threshold, or show doubts only as category counts for small classes.
- Student CSV exports contain only the student's own records; teacher exports remain aggregate-only behind the cohort threshold.

## Testing evidence
- Full suite, PostgreSQL required (`REQUIRE_POSTGRES_TESTS=1`): 1163 passed, 0 skipped.
- New `tests/test_phase8_accessibility.py` (22 tests): page structure (one h1, one main, skip link, heading order, named controls), accessible names, question-form preservation, chart-toggle re-entrancy guards, dialog, table regions, CSS clean-ness.
- Browser (Playwright, 5 widths, both roles): axe-core run over 20 pages x 5 widths (100 page loads) reported 0 violations after the fixes (it reported `label-content-name-mismatch` and `scrollable-region-focusable` before); 0 horizontal overflow; 0 console/page errors; no controls under 24 px except visually hidden radio inputs whose labels are the real targets. 95 scripted interaction checks for the Lab toggle regression, form preservation, confirm dialog (Escape, Tab trap, focus return), table regions and skip link; the Phase 7 interaction script (97 checks) was re-run and still passes.
