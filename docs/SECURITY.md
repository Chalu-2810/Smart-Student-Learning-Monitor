# Security (Phase 2, Step 7; Phase 9 additions at the end)

## CSRF protection (Flask-WTF 1.2.2)
* `CSRFProtect` is initialised in the app factory (`services/security.py::init_security`), so **every** POST/PUT/PATCH/DELETE
  is checked globally; a missing or invalid token gives a friendly HTTP 400 page.
* Every HTML form that uses POST contains `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`
  (login, signup, topic create/edit/delete, quiz question add/delete, doubt status, student doubt, student quiz,
  logout, retrain). A test scans all templates and another posts to every state-changing route without a token.
* `base.html` exposes the token as `<meta name="csrf-token">`. `static/js/main.js` wraps `fetch()` so same-origin
  requests with an unsafe method automatically send `X-CSRFToken`. (The app has no `fetch()` calls today.)
* Tokens are valid for 8 hours (`WTF_CSRF_TIME_LIMIT`). Over HTTPS the Referer must match the host (`WTF_CSRF_SSL_STRICT`).
* Cannot be disabled in development or production (`CSRF_ENABLED=false` is only honoured when `APP_ENV=testing`;
  the test environment defaults it off so older tests keep working, and the security tests switch it on).

## HTTP methods
| Endpoint | Before | Now |
|---|---|---|
| `/logout` | GET | **POST** (navbar button is a form) |
| `/intelligence/retrain` | GET (teacher) | **POST** (teacher, CSRF) and only when `ALLOW_WEB_RETRAIN` is true; **404 in production** |
| `flask train-risk-model` | n/a | new CLI command: the only way to retrain in production |
| `/intelligence/api/at-risk` | list of high-risk students with names | class-level aggregate (see Privacy) |
| `/intelligence/api/at-risk/<id>` | per-student result including name | **removed** (404) |
| `/student/result/<id>` | 403 for someone else's attempt, 404 if absent | 404 in both cases (existence not revealed) |
| `/teacher/topics/create`, `/edit/<id>` | any URL accepted | http(s) only, validated (400 otherwise) |

All other state-changing routes were already POST-only; a test asserts that no GET request changes stored data.
`ALLOW_WEB_RETRAIN` defaults to true in development/testing, false in production, and enabling it in production is a startup error.

## Rate limiting (Flask-Limiter 3.12, in-memory)
| Limit | Default | Key |
|---|---|---|
| Login (POST) per client IP | `10 per minute;100 per hour` | `RATELIMIT_LOGIN_IP` |
| Login (POST) per account | `5 per minute;30 per hour` | `RATELIMIT_LOGIN_ACCOUNT` (hash of the lower-cased email, whether or not it exists) |
| Signup (POST) per client IP | `10 per minute;60 per hour` | `RATELIMIT_SIGNUP_IP` |

* Exceeding a limit returns HTTP 429 with `Retry-After` and a friendly page. GET requests are not limited.
* Invalid limit strings fail at startup; limiting cannot be disabled outside `APP_ENV=testing`.
* The per-account limit stops password guessing from many IPs without penalising a classroom behind one NAT address.
* Storage is **in memory** (`memory://`), which is free and needs no service. Consequences:
  * counters live per process: with N Gunicorn workers the effective limit is roughly N times higher, so run **one worker** on
    the free tier (Step 8 sets this) or add a shared store later;
  * counters reset on every restart/deploy and when Render spins a free instance down;
  * the client IP is only correct if `TRUSTED_PROXY_COUNT` matches the number of proxies in front of the app (Render: set it
    explicitly, and verify it after the first deploy). With 0 behind a proxy, every user shares the proxy's address and the
    per-IP limit would throttle everyone; with too many, clients can spoof their IP through `X-Forwarded-For`.
* Rate limiting reduces brute force and signup spam; it is not a CAPTCHA and does not stop a distributed attacker.

## Security headers
Sent on every response (HTML, JSON, errors, static files):

| Header | Value |
|---|---|
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), payment=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Strict-Transport-Security` | `max-age=31536000`, **only** when `APP_ENV=production` **and** the request is HTTPS (after ProxyFix) |
| `Content-Security-Policy` | see below |

### Content-Security-Policy
```
default-src 'self';
script-src 'self' https://cdn.jsdelivr.net 'nonce-<per response>';
script-src-attr 'none';
style-src 'self' https://cdn.jsdelivr.net https://fonts.googleapis.com;
style-src-attr 'unsafe-inline';
font-src 'self' https://fonts.gstatic.com;
img-src 'self' data:; connect-src 'self'; object-src 'none';
base-uri 'self'; form-action 'self'; frame-ancestors 'none'
```
* Matches the real frontend: Bootstrap 5.3.2 and Chart.js 4.4.1 from jsDelivr, the Inter font from Google Fonts, local static files.
* The one inline `<script>` (analytics charts) carries the per-response nonce. Inline `onsubmit` handlers were replaced by
  `data-confirm` handled in `main.js`, so `script-src-attr 'none'` holds. There is no `unsafe-inline` or `unsafe-eval` for scripts.
* `style-src-attr 'unsafe-inline'` is needed only for `style="width: NN%"` on progress bars; style *blocks* are not allowed.
* A test renders every page and checks each script/link/inline script against the policy.
* Not done: Subresource Integrity hashes for the CDN files (see risks).

## Privacy of teacher-facing intelligence
* No teacher-facing page or API returns a name, email, id, feature vector or per-student row. `/api/at-risk/<id>` was removed in Step 7.
* **Small-group suppression (Step 8).** `MIN_COHORT_SIZE` (default **5**, allowed 2-1000) is the smallest group a statistic may describe.
  * **Cohort below the threshold** (0, 1, 2, 3 or 4 students by default): `/intelligence/api/at-risk`, `/api/ml-insights`, and the dashboard
    return `suppressed: true` with `student_count`, `high_risk_count`, `risk_groups` and `signals` empty/null. The response is identical for
    every size below the threshold, so the real size is not revealed either. `/api/data-quality` hides `students`, `attempts` and `doubts`;
    `/api/doubts` is empty; per-topic `attempts` and `average_score` are null.
  * **Cohort at or above the threshold:** risk levels are shown as `risk_groups`. Any group with fewer than the minimum is **merged with its
    smaller neighbouring level** (High, Medium, Low are ordinal), repeatedly, until every group is large enough, e.g. 12 students
    (High 5, Medium 4, Low 3) show `High: 5` and `Medium + Low: 7`. If everything merges, only the total is shown. A zero-count level is
    treated like any other small group. `high_risk_count` is null unless High stands alone. Because every displayed number is a whole group
    of at least the minimum and the groups partition the total, a hidden value cannot be recovered by subtraction (checked exhaustively
    for all splits of up to 40 students at thresholds 2, 3, 5 and 10).
  * **Warning signals** shared by fewer than the minimum number of students are omitted entirely, with no placeholder, so their existence is
    not revealed. The accompanying `notice` is static text that does not depend on the data.
  * **Topic averages / attempt counts** need at least the minimum number of *distinct* students who attempted that topic; **doubt categories**
    need that many distinct students who asked in that category.
  * Students still see their own insights at `/intelligence/student`.
* **Limitations.** This is threshold-based disclosure control, not differential privacy:
  * Repeated observation can still reveal changes: if the class grows from 12 to 13 students and one group's count goes up by one, the new
    student's level is inferred. Nothing here adds noise or rate-limits teachers.
  * Totals (`student_count`, quiz attempts, doubts) are shown once the cohort is large enough; a few very active students can dominate them.
  * A teacher who knows who is in the class can combine the aggregates with outside knowledge.
  * "Cohort" means all registered students in the system; there are no per-class groups, so one teacher's view covers everyone.
  * The threshold is a policy choice. 5 is a common minimum in education reporting, not a guarantee.

## URL validation (teacher-supplied video/resource links)
`services/security.py::url_problem`: absolute `https://` or `http://` URLs with a host only; at most 500 characters; no whitespace,
control characters or backslashes; no `user:pass@`; valid port; no empty/`..` hosts. `javascript:`, `data:`, `file:`, `vbscript:`,
`ftp:`, `mailto:`, `blob:`, scheme-less and `//host` URLs are rejected with a 400 and nothing is saved. Empty is allowed.
`http://` is allowed because these are outbound links opened in a new tab (not embedded content) and some school resources are http-only.
Templates additionally pass stored values through the `safe_url` filter, so a bad value that predates this validation is never
rendered as a link; links use `rel="noopener noreferrer"`.

## Authentication and authorization notes
* Unchanged: role-based access, students and teachers cannot use each other's routes (they are redirected to login), quiz
  results are visible only to the owner. Teachers deliberately cannot open an individual student's result (aggregate-only policy).
* Login: unknown email and wrong password give the same message and status; a hash is computed for unknown emails to avoid a
  timing difference; the "not registered as a <role>" message appears only after a correct password. The `role` parameter is
  restricted to student/teacher. Logout clears the whole session.
* Signup still says "An account with this email already exists." Hiding that would require email verification (not in scope);
  signup is rate limited.

## Unresolved risks
* In-memory rate limits (per process, reset on restart); IP accuracy depends on `TRUSTED_PROXY_COUNT`.
* Signup reveals whether an email is registered.
* No account lockout, MFA, password-reset flow or email verification; student passwords need only 6 characters (unchanged).
* CSP still allows the whole jsDelivr origin (SRI now pins the three assets; see "Subresource Integrity" below). The Google Fonts stylesheet has no SRI because Google serves different CSS per browser.
* `style-src-attr 'unsafe-inline'` is allowed for progress bars.
* `http://` links are allowed.
* Sessions are signed cookies (no server-side revocation); changing `SECRET_KEY` logs everybody out.
* Aggregates are threshold-protected but not noise-protected (see Limitations above).
* No audit log of teacher actions.

## Subresource Integrity (redesign Phase 2)
Every jsDelivr asset in `templates/base.html` carries `integrity="sha384-..."` and `crossorigin="anonymous"` and an exact pinned version:
Bootstrap 5.3.2 CSS + bundle JS and Chart.js 4.4.1. Hashes are SHA-384 of the exact files in the npm packages (Bootstrap's match its published hashes).
Chart.js 4.4.1 ships no `.min.js`, so the page now loads `dist/chart.umd.js` (same code, unminified).
No new CDN hosts. The Google Fonts stylesheet is the documented exception (dynamic content). Fonts failing to load only falls back to system fonts.
Verify: `python scripts/verify_sri.py` (downloads each asset from the CDN and compares) or `--npm-dir DIR` (offline, against `npm install` output).
Re-run it whenever a pinned version changes; tests pin the expected hashes (`tests/test_app_shell.py`).

## Public pages review (redesign Phase 3)
* **Demo credentials removed** from the login page (it showed `teacher@example.com / Teacher@123` and `student@example.com / Student@123` to every visitor). Nothing replaces them. Tests fail if any public page, failed-login/signup response or template mentions demo credentials.
* Residual risk (not changed): `seed-demo` / `seed.py` create accounts with those well-known passwords. `seed-demo` already refuses production and PostgreSQL; never run either against a real deployment, and never reuse those passwords.
* Login errors stay generic ("Invalid email or password."); an unknown email still costs one password-hash check. The form now re-displays the email the visitor typed (HTML-escaped) and never any password.
* "This account is not registered as a <role>" is only shown after a correct password, so it does not reveal whether an account exists.
* Signup still says "An account with this email already exists." (needed for usability; email verification would be required to hide it). Left as is, documented above under unresolved risks.
* CSRF, rate limits, role restrictions, nonce CSP and SRI are unchanged and covered by `tests/test_public_pages.py`.

## Student pages review (redesign Phase 4)
* Quiz scoring, question order, answer validation, CSRF and ownership checks are unchanged; `quiz()` is byte-identical and covered by regression tests (score, percentage, stored answers, rejected submissions create no attempt).
* `routes/student.py` gained read-only context for the new views, all scoped to `current_user`: own recent attempts/topic status (dashboard), own latest attempt (topic page), own doubts (doubt page), own answer breakdown and previous attempt (result), own score history (progress). Archived topics appear as "Archived topic" in the student's own history, never by title.
* The result page does not reveal correct options (a retake cannot be answered from it). Revealing them would be a policy change for you to decide.
* Student pages never contain another student's data; tests compare two students' pages. Teachers still see doubts as "Anonymous Student".
* Learning Insights: without data no probability is shown (the pipeline would otherwise score an empty history as high risk). The model name, an experimental label and the synthetic-training-data notice are always visible; rule-based signals are not presented as model explanations.
* Query counts on dashboard/progress/doubt pages are constant in the number of topics (tested); dashboard no longer issues per-topic queries.

## Phase 5: teacher analytics privacy (minimum cohort)

All student-derived figures on teacher pages and APIs come from `services/privacy.py` rules, applied on the server
before rendering. Threshold: `MIN_COHORT_SIZE` (default 5; configuration allows 2-1000, so production must keep it at 5 or more).

| Rule | Meaning |
|---|---|
| R1 | An aggregate needs at least the minimum number of distinct contributing students, otherwise it is withheld (`None`). With fewer than the minimum students in the class everything student-derived is withheld identically for 0..4 students. |
| R2 | Totals are sums of *displayed* segments only (attempts over displayed topics; doubt total only when every category is displayed). Hidden values cannot be found by subtraction. |
| R3 | Ordinal distributions merge neighbouring groups until every displayed group is large enough; groups always sum to the class. |
| R4 | A count and its complement are shown together only if both are large enough (participation %, exact question % correct). Otherwise a coarse band or nothing is shown. |
| R5 | Time series use fixed Monday-start calendar weeks, last 8 weeks, no custom ranges or filters; thin weeks are "not enough data", identical to empty weeks. |
| R6 | Withheld values carry no size, id or hint in HTML, hidden attributes or JSON; suppressed topics are absent from chart payloads. |

Also: no pass-rate metric, no exports or downloads, analytics endpoints take no filters (no overlapping-filter or repeated-query differencing),
doubts carry no student identifier and show the date only, and delete-protection messages no longer state how many attempts, doubts or answers exist.
The Doubts-awaiting-review KPI is the length of the operational queue (same as the doubts list) and is not a student statistic.
Tests: `tests/test_teacher_privacy.py`, `tests/test_teacher_pages.py`.

## Phase 6: intelligence and Data Science Lab

- Production refuses `MIN_COHORT_SIZE` below 5 at start-up (non-production keeps a floor of 2 for tests and demos).
- Lab routes are teacher-only and GET-only; model files are read, hashed and evaluated but never written; the artifact is loaded only from the repository path, with a size cap, and load errors are logged, never shown.
- Evaluation and chart payloads contain aggregates and bounded curves only. Drift returns scalar PSI per feature and is withheld below 30 students, with the same message for every smaller size.
- Residual risk: risk-level counts compared across time could reveal that one student moved between groups; no history is stored or shown, and groups smaller than 5 are merged.


## Phase 7: filters and exports
- Every filter is whitelisted/parsed server-side (`services/filters.py`); queries use bound parameters; LIKE wildcards are escaped; invalid input is never echoed.
- CSV exports require authentication and the correct role; student exports select `student_id = current_user.id` only.
- Teacher/institutional exports are built from the same suppressed aggregates as the pages (minimum cohort from `MIN_COHORT_SIZE`, 5 in production); no names, emails or per-student rows.
- Cells beginning with `=`, `+`, `-`, `@`, tab or CR (after optional spaces) are prefixed with `'`.
- Filenames come from a fixed whitelist pattern plus the date; `Content-Type: text/csv`, `Content-Disposition: attachment`, `Cache-Control: no-store`.


## Phase 9: final audit changes
Findings are classified and listed with the evidence in `docs/PHASE9_FINAL_AUDIT.md`. Controls added in this phase (each has tests in
`tests/test_phase9_security.py` or `tests/test_doubt_privacy.py`):
* **Session lifetime** `SESSION_LIFETIME_HOURS` (default 12): Flask refuses a signed session cookie older than this, including non-permanent ones
  (previously the 31-day default applied). **Session rotation**: `session.clear()` before `login_user` on login and signup.
* **Host-header allow-list** `ALLOWED_HOSTS` (optional; production logs a warning when unset); `/health/live` is exempt so platform probes keep working.
* **Request-size cap** `MAX_REQUEST_KB` (256 KB, HTTP 413); **password length cap** (128) enforced at signup and before hashing at login; **doubt length cap** (2,000).
* **Per-user rate limits** on the two student endpoints that create rows: doubt submission and quiz submission (the existing limits cover login and signup only).
* **Doubt privacy** (docs/PRIVACY.md): week-level timing, no timing and no time-ordering in classes below the threshold, e-mail/phone warnings, honest wording.
* **Route audit as a test**: every route is exercised anonymously, as a student and as a teacher; every POST route is CSRF-protected.
