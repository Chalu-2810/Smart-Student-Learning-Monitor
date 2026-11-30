# Redesign Phase 2 changelog: global application shell
Branch `feature/neo-futuristic-ui`, on top of Phase 1 (`4e84560`).

Added: `templates/components/{icons,sidebar,topbar,breadcrumbs}.html`, `static/js/navigation.js`, `scripts/verify_sri.py`, `tests/test_app_shell.py`.
Changed: `templates/base.html` (shell, SRI, skip link, nonced head script), `static/css/{layout,responsive,style}.css`,
`docs/{SECURITY,DESIGN_SYSTEM}.md`, `tests/test_security.py` (Chart.js URL; nonce-agnostic comparison; sturdier privacy-leak check), `tests/test_design_system.py` (retired navbar classes).
Fixed: Learning Insights `<li>` outside its `<ul>`; flash close button had no accessible name.
Unchanged: routes, views, models, migrations, ML code/models/data, security services, child templates, `database.db`.
Deviations: Chart.js URL is `chart.umd.js`; Google Fonts has no SRI; old `.app-navbar` CSS removed.
Rollback: `git revert <phase-2 commit>` or `git switch main` (main and `backup/pre-redesign-710207b` are untouched).
