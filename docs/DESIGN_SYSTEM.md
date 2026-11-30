# Design system (Phase 1 of the Neo-Futuristic redesign)

Dark-only theme based on the approved reference dashboard. Phase 1 changes **styles only**: no template, route,
database or ML change. Existing pages become dark through the same class names and Bootstrap's own CSS variables.

## Files
| File | Role |
|---|---|
| `static/css/tokens.css` | Palette, typography, spacing, radii, shadows, motion, layout sizes, chart series colours |
| `static/css/base.css` | Body background, typography, Bootstrap 5.3 dark bridge (`--bs-*` variables), focus, reduced motion |
| `static/css/layout.css` | Current navbar (dark), app shell (sidebar/topbar/breadcrumb, used from Phase 2), grid helpers |
| `static/css/components.css` | Buttons, cards, **KPI tile**, insight/promo cards, forms, tables, badges, alerts, pills, skeletons, states |
| `static/css/charts.css` | Chart card, doughnut centre, legends, loading/empty/error/suppressed states, accessible data table, heatmap |
| `static/css/dashboards.css` | Welcome banner and the existing page classes (landing, auth, quiz, result) restyled |
| `static/css/responsive.css` | Breakpoints 1200 / 992 / 768 / 480 px |
| `static/css/style.css` | **Generated** bundle that `base.html` links |

`base.html` links one stylesheet and the CSP forbids `@import`, so the modules are concatenated:

    python scripts/build_css.py          # rebuild style.css after editing a module
    python scripts/build_css.py --check  # exit 1 if style.css is stale (also enforced by tests/test_design_system.py)

Never edit `style.css` by hand.

## Tokens
Approved palette: `--bg-main #080D19`, `--bg-secondary #0D1525`, `--surface #111B2D`, `--surface-elevated #17243A`,
`--cyan #27C8F5`, `--violet #9875FF`, `--emerald #2DD4A7`, `--amber #F6B94A`, `--red #F36B83`, `--text #F1F5FC`,
`--text-secondary #A2B0C7`. Additions: `--blue #2B6DF0` / `--blue-2 #1A5EE0` (active navigation and primary buttons in
the reference; deepened from the first draft so white text reaches WCAG AA, 4.62:1) and `--text-on-accent #04121C`.

## Accessibility
- Text colours reach AA (4.5:1) on every surface; chart series reach 3:1 against the card surface (tests compute this).
- `prefers-reduced-motion` removes animation and transitions (and `main.js` disables Chart.js animation).
- `:focus-visible` rings on all interactive elements; `forced-colors` keeps borders; `.sr-only` and `.chart-data` give
  screen readers a table equivalent for every chart (to be filled in Phases 4-6).
- Colour is never the only carrier of meaning: values appear in legends and tables.

## Charts
Chart.js draws on a canvas, which CSS cannot style. `static/js/main.js` therefore sets global Chart.js defaults from
the CSS tokens (text, grid, tooltip, doughnut borders) when `window.Chart` exists. Per-chart options still win.
Existing inline palettes in `teacher/analytics.html` are unchanged until Phase 5.

## Privacy and data honesty (applies to every component built on this system)
KPI tiles, charts and insight cards must show only real values, pass the minimum-cohort threshold of 5, and use the
`.chart-state.is-suppressed` / `.badge-synthetic` patterns instead of inventing or showing small-group numbers.

## Application shell (Phase 2)
`templates/base.html` branches on `signed_in`: signed-in pages get `components/{icons,sidebar,topbar,breadcrumbs}.html` and `static/js/navigation.js`; public pages keep the plain layout. Child templates are unchanged.
* Sidebar items are role based (student: Dashboard, Ask a Doubt, My Progress, Learning Insights; teacher: Dashboard, Topics, Doubts, Analytics, Intelligence). The active item and breadcrumbs derive from `request.endpoint`. No Teachers/Settings/Help links, no notification bell, no academic-year selector.
* Desktop: collapsible (state in `localStorage`, guarded; applied by a nonced head script before first paint). Collapsed labels stay available to screen readers.
* Mobile (<=992px): off-canvas drawer with backdrop, `inert` when closed, focus trap, Esc, focus returned to the toggle. Without JavaScript the sidebar stacks above the page.
* Topbar search is client-side over the user's own sidebar links (ARIA combobox, arrows/Enter/Esc, Ctrl/Cmd+K). The user menu shows real name/role/initials only; logout is a CSRF-protected POST.
* Icons are an original inline SVG sprite (`components/icons.html`), so no icon library or extra request is needed.

## Public pages (Phase 3)
Landing (`templates/index.html`), login and signup are styled by `static/css/public.css` (module 7 of the bundle) and share `components/icons.html` and `components/flashes.html` (errors render inside the auth card).
`static/js/auth.js` (login/signup only) adds a password visibility toggle, an advisory strength meter and a confirm-match hint. It is progressive enhancement: without JavaScript the forms work and the toggle is hidden; the server remains the only validator (no `minlength`/`maxlength` attributes). The meter's minimum mirrors `MIN_PASSWORD_LENGTH` (a test pins them together).
The landing page carries no statistics, testimonials or performance claims; every statement maps to implemented behaviour (anonymous doubts, server-side quiz scoring, cohort threshold 5, advisory ML trained on synthetic data). The signup teacher option is shown only when `ALLOW_PUBLIC_TEACHER_SIGNUP` is on.

## Student pages (Phase 4)
`static/css/student.css` (module 8) and `templates/components/student_macros.html` (status chips, progress bars, KPI tiles; status is always icon + text).
* Dashboard: four KPI tiles from the student's own data, today's topic, recent quizzes, topic cards with learning status (Passed / Needs review / Ready for quiz / Quiz not ready), doubts count.
* Quiz: one fieldset + legend per question, large keyboard-friendly choices (native radios), live "n of 10 answered" progress (`static/js/student.js`), selections and "Not answered yet" markers kept when the server rejects an incomplete submit.
* Result: score ring, pass/needs-review status, per-question breakdown of the student's own answers, real change versus the previous attempt on that topic. The correct option is never shown.
* Progress: summary tiles, a single Chart.js score-trend line (only with two or more attempts) with a loading/error state and an equivalent data table, per-topic rows.
* Doubts: form that keeps typed text on errors, plus the student's own recent doubts with status (New / Reviewed / Resolved).
* Learning insights: shows nothing predictive until the student has a quiz attempt; always labelled experimental and based on synthetic training data; signals are described as fixed rules, never as SHAP or model attributions.

## Rollback
`git revert <phase 1 commit>` or `git checkout backup/pre-redesign-710207b -- static tests/test_design_system.py scripts/build_css.py docs/DESIGN_SYSTEM.md`.

## Phase 5: teacher pages

Module `static/css/teacher.css` (built into `style.css`) and `static/js/teacher.js` (charts from `data-chart` JSON, no inline scripts).
Macros in `templates/components/teacher_macros.html`: `difficulty`, `active_chip`, `withheld` (privacy explanation), `privacy_banner`, `chart`.
Tables use `.data-table` with `data-label` cells that stack as labelled cards below 768px; the status column is `nowrap` so it is never clipped.
Every chart has an equivalent `.sr-only` table; suppressed sections show a `.privacy-state` explanation instead of an empty chart.

## Phase 6: Data Science Lab

`static/css/lab.css`, `static/js/lab.js`. Components: `.lab-tabs`, `.synthetic-banner`, `.metric-card`/`.metric-grid`, `.cm-table`, `.cap-*` status chips (icon + text), `.spec-list`, `.glossary`.
Charts take server-built specs (`data-spec`), draw legends whenever there is more than one series, differentiate series by shape and dash as well as colour, and always sit beside a table.
