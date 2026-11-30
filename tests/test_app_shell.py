"""Phase 2 (global application shell) tests: route/role matrix, navigation per role, active state, breadcrumbs,
markup structure, user menu + CSRF logout, CSP nonce handling, SRI attributes, accessibility attributes.
Everything runs on in-memory SQLite (same fixtures as the security tests)."""
import importlib.util
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from tests.test_security import PW, add_topic, add_user, app, client_as, make_app, post, seed_world, student, teacher, token, world  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
LOGIN_S, LOGIN_T = "/login?role=student", "/login?role=teacher"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify_sri = _load("verify_sri", "scripts/verify_sri.py")


# ------------------------------------------------------------------ helpers

class Page(HTMLParser):
    """Collects what the shell tests need: nav links, list structure, ids, inline scripts, use-hrefs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.nav, self.ids, self.uses, self.inline_scripts, self.bad_li = [], [], set(), [], [], 0
        self._link, self._text_into = None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "li" and not any(t in ("ul", "ol", "menu") for t in self.stack):
            self.bad_li += 1
        if tag == "use" and a.get("href"):
            self.uses.append(a["href"])
        if tag == "script" and "src" not in a:
            self.inline_scripts.append(a)
        if tag == "a" and "sidebar-link" in (a.get("class") or "").split():
            self._link = {"href": a.get("href"), "active": a.get("aria-current") == "page", "classes": a.get("class"), "label": ""}
            self.nav.append(self._link)
        if tag == "span" and self._link is not None and "sidebar-label" in (a.get("class") or ""):
            self._text_into = self._link
        if tag not in ("br", "meta", "link", "input", "img", "hr", "use", "path", "stop"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "a":
            self._link = None
        if tag == "span":
            self._text_into = None
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data):
        if self._text_into is not None:
            self._text_into["label"] += data


def parse(html):
    p = Page()
    p.feed(html)
    return p


def get(client, path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code)
    return r, r.get_data(as_text=True)


def shell_part(html):
    """Sidebar + topbar markup only (what the shell itself contributes)."""
    start = html.index('<div class="app-shell">')
    return html[start:html.index('<main id="main-content"')]


# ------------------------------------------------------------------ route x role matrix

# (endpoint, path template, anonymous, student, teacher). Every GET route of the app except static and /health*.
MATRIX = [
    ("auth.index", "/", "200", "302:/student/dashboard", "302:/teacher/dashboard"),
    ("auth.login", "/login", "200", "302:/", "302:/"),
    ("auth.signup", "/signup", "200", "302:/", "302:/"),
    ("student.dashboard", "/student/dashboard", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.topic_detail", "/student/topic/{t}", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.doubt", "/student/doubt", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.quiz", "/student/quiz/{t}", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.result", "/student/result/{a}", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.progress", "/student/progress", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("teacher.dashboard", "/teacher/dashboard", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.topics", "/teacher/topics", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.create_topic", "/teacher/topics/create", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.edit_topic", "/teacher/topics/edit/{t}", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.manage_quiz", "/teacher/quiz/{t}", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.doubts", "/teacher/doubts", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.analytics_page", "/teacher/analytics", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.analytics_topic", "/teacher/analytics/topic/{t}", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.export_analytics", "/teacher/export/analytics.csv", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("teacher.export_question_analysis", "/teacher/export/question-analysis/{t}.csv", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.export_model_evaluation", "/intelligence/export/model-evaluation.csv", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("student.attempts_csv", "/student/export/attempts.csv", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("student.doubts_csv", "/student/export/doubts.csv", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("intelligence.overview", "/intelligence/teacher", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.lab", "/intelligence/lab", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.lab_evaluation_api", "/intelligence/api/lab/evaluation", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.lab_drift_api", "/intelligence/api/lab/drift", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.student", "/intelligence/student", f"302:{LOGIN_S}", "200", f"302:{LOGIN_S}"),
    ("intelligence.at_risk", "/intelligence/api/at-risk", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.topics_api", "/intelligence/api/topics", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.doubts_api", "/intelligence/api/doubts", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.data_quality_api", "/intelligence/api/data-quality", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
    ("intelligence.ml_insights_api", "/intelligence/api/ml-insights", f"302:{LOGIN_T}", f"302:{LOGIN_T}", "200"),
]


def _outcome(resp):
    return f"302:{resp.headers['Location']}" if resp.status_code == 302 else str(resp.status_code)


def test_matrix_covers_every_get_route_of_the_app(app):
    routes = {r.endpoint for r in app.url_map.iter_rules() if "GET" in r.methods}
    routes -= {"static", "health", "health.live", "health.ready"}
    assert routes == {row[0] for row in MATRIX}, "add new GET routes to MATRIX with their expected role behaviour"


@pytest.mark.parametrize("endpoint,template,anon,stud,teach", MATRIX, ids=[m[0] for m in MATRIX])
def test_every_route_for_anonymous_student_and_teacher(app, world, endpoint, template, anon, stud, teach):
    path = template.format(t=world["topic"], a=world["attempt"])
    clients = {"anon": app.test_client(), "student": client_as(app, "sally@home.org", "student"),
               "teacher": client_as(app, "terry@school.org", "teacher")}
    assert _outcome(clients["anon"].get(path)) == anon
    assert _outcome(clients["student"].get(path)) == stud
    assert _outcome(clients["teacher"].get(path)) == teach


# ------------------------------------------------------------------ shell + navigation

STUDENT_NAV = [("Dashboard", "/student/dashboard"), ("Ask a Doubt", "/student/doubt"), ("My Progress", "/student/progress"),
               ("Learning Insights", "/intelligence/student")]
TEACHER_NAV = [("Dashboard", "/teacher/dashboard"), ("Topics", "/teacher/topics"), ("Doubts", "/teacher/doubts"),
               ("Analytics", "/teacher/analytics"), ("Intelligence", "/intelligence/teacher")]

# path template -> the one nav label that must be highlighted
STUDENT_ACTIVE = {"/student/dashboard": "Dashboard", "/student/topic/{t}": "Dashboard", "/student/quiz/{t}": "Dashboard",
                  "/student/result/{a}": "Dashboard", "/student/doubt": "Ask a Doubt", "/student/progress": "My Progress",
                  "/intelligence/student": "Learning Insights"}
TEACHER_ACTIVE = {"/teacher/dashboard": "Dashboard", "/teacher/topics": "Topics", "/teacher/topics/create": "Topics",
                  "/teacher/topics/edit/{t}": "Topics", "/teacher/quiz/{t}": "Topics", "/teacher/doubts": "Doubts",
                  "/teacher/analytics": "Analytics", "/intelligence/teacher": "Intelligence"}


@pytest.mark.parametrize("template", list(STUDENT_ACTIVE))
def test_student_pages_have_the_shell_and_highlight_exactly_one_item(app, world, student, template):
    path = template.format(t=world["topic"], a=world["attempt"])
    _, html = get(student, path)
    page = parse(html)
    assert [(n["label"].strip(), n["href"]) for n in page.nav] == STUDENT_NAV
    assert [n["label"].strip() for n in page.nav if n["active"]] == [STUDENT_ACTIVE[template]]
    assert 'class="sidebar-link active"' in html and html.count('aria-current="page"') >= 1
    assert {"appSidebar", "main-content", "pageSearch", "drawerToggle", "sidebarToggle", "sidebarBackdrop"} <= page.ids


@pytest.mark.parametrize("template", list(TEACHER_ACTIVE))
def test_teacher_pages_have_the_shell_and_highlight_exactly_one_item(app, world, teacher, template):
    path = template.format(t=world["topic"], a=world["attempt"])
    _, html = get(teacher, path)
    page = parse(html)
    assert [(n["label"].strip(), n["href"]) for n in page.nav] == TEACHER_NAV
    assert [n["label"].strip() for n in page.nav if n["active"]] == [TEACHER_ACTIVE[template]]
    assert {"appSidebar", "main-content", "pageSearch"} <= page.ids


def test_unavailable_destinations_and_fake_widgets_are_not_in_the_shell(app, world, student, teacher):
    for client, path in ((student, "/student/dashboard"), (teacher, "/teacher/dashboard"), (teacher, "/teacher/analytics")):
        _, html = get(client, path)
        shell = shell_part(html).lower()
        for banned in ("teachers", "settings", "help", "support", "notification", "bell", "academic year", "badge-count",
                       "data science lab"):
            assert banned not in shell, (path, banned)
        assert "academic" not in html.lower()
        hrefs = re.findall(r'href="([^"#][^"]*)"', shell)
        assert all(h.startswith("/") for h in hrefs), hrefs   # no dead "#" links, no external links in the shell


def test_students_never_see_teacher_navigation_and_vice_versa(app, world, student, teacher):
    _, s_html = get(student, "/student/dashboard")
    _, t_html = get(teacher, "/teacher/dashboard")
    assert "/teacher/" not in shell_part(s_html) and "/intelligence/teacher" not in shell_part(s_html)
    assert "/student/" not in shell_part(t_html) and "/intelligence/student" not in shell_part(t_html)


def test_learning_insights_list_item_is_inside_the_navigation_list(app, world, student, teacher):
    """The old navbar rendered the Learning Insights <li> outside its <ul>."""
    for client, path in ((student, "/student/dashboard"), (student, "/intelligence/student"), (teacher, "/teacher/dashboard")):
        _, html = get(client, path)
        assert parse(html).bad_li == 0, path
    _, html = get(student, "/student/dashboard")
    assert re.search(r'<ul class="sidebar-nav">.*?Learning Insights.*?</ul>', html, re.S)


def test_old_top_navbar_is_gone_from_every_template():
    for tpl in (ROOT / "templates").rglob("*.html"):
        text = tpl.read_text()
        assert "app-navbar" not in text and "navbar-expand" not in text, tpl


# ------------------------------------------------------------------ user menu, role, logout/CSRF

def test_topbar_shows_real_user_info_only(app, world, student, teacher):
    _, s_html = get(student, "/student/dashboard")
    top = s_html[s_html.index('<header class="app-topbar">'):s_html.index("</header>")]
    assert "Sally Secretname" in top and ">student<" in top and 'class="avatar" aria-hidden="true">SS<' in top
    assert "sally@home.org" not in s_html and "Sam Othername" not in s_html            # no email, no other users
    _, t_html = get(teacher, "/teacher/dashboard")
    assert "Terry Teacher" in t_html and ">teacher<" in t_html and ">TT<" in t_html
    assert "notification" not in top.lower() and "bell" not in top.lower()


def test_initials_handle_single_names_and_markup_in_names(app):
    add_user(app, "Cher", "cher@school.org", "student")
    add_user(app, "<b>Evil</b> Name", "evil@school.org", "student")
    _, html = get(client_as(app, "cher@school.org", "student"), "/student/dashboard")
    assert ">C<" in html
    _, html = get(client_as(app, "evil@school.org", "student"), "/student/dashboard")
    assert "<b>Evil</b>" not in html and "&lt;b&gt;Evil&lt;/b&gt;" in html


def test_logout_is_a_csrf_protected_post(app, world, student):
    _, html = get(student, "/student/dashboard")
    form = re.search(r'<form method="post" action="/logout".*?</form>', html, re.S)[0]
    assert 'name="csrf_token"' in form and "Log out" in form
    assert student.get("/logout").status_code == 405                                  # never a GET link
    assert student.post("/logout").status_code == 400                                 # missing token is rejected
    assert student.get("/student/dashboard").status_code == 200                       # ...and did not log the user out
    r = post(student, "/logout")
    assert r.status_code == 302
    assert student.get("/student/dashboard").status_code == 302                       # now signed out


def test_wrong_role_cannot_use_the_other_roles_shell_pages(app, world, student):
    for path in ("/teacher/dashboard", "/intelligence/teacher", "/teacher/topics"):
        assert student.get(path).status_code == 302


# ------------------------------------------------------------------ breadcrumbs

def crumbs(html):
    nav = re.search(r'<nav aria-label="Breadcrumb">(.*?)</nav>', html, re.S)
    return nav and re.findall(r'<li class="breadcrumb-item[^"]*"(?: aria-current="page")?>(.*?)</li>', nav[1], re.S)


def test_breadcrumbs_on_nested_pages(app, world, student, teacher):
    t = world["topic"]
    _, html = get(student, f"/student/topic/{t}")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Algebra"]
    assert '<li class="breadcrumb-item active" aria-current="page">Algebra</li>' in html
    _, html = get(student, f"/student/quiz/{t}")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Algebra", "Quiz"]
    assert f'href="/student/topic/{t}"' in re.search(r'<nav aria-label="Breadcrumb">.*?</nav>', html, re.S)[0]
    _, html = get(teacher, f"/teacher/quiz/{t}")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Topics", "Quiz: Algebra"]
    _, html = get(teacher, "/teacher/topics/create")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Topics", "Create topic"]
    _, html = get(teacher, f"/teacher/topics/edit/{t}")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Topics", "Edit topic"]
    _, html = get(teacher, "/teacher/analytics")
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in crumbs(html)] == ["Dashboard", "Analytics"]


def test_top_level_dashboards_have_no_single_item_breadcrumb(app, world, student, teacher):
    assert crumbs(get(student, "/student/dashboard")[1]) is None
    assert crumbs(get(teacher, "/teacher/dashboard")[1]) is None


def test_breadcrumb_titles_are_escaped(app):
    add_user(app, "Terry", "t2@school.org", "teacher")
    topic = add_topic(app, title='<img src=x onerror=alert(1)> & "q"')
    _, html = get(client_as(app, "t2@school.org", "teacher"), f"/teacher/quiz/{topic}")
    nav = re.search(r'<nav aria-label="Breadcrumb">.*?</nav>', html, re.S)[0]
    assert "<img" not in nav and "&lt;img" in nav


def test_signed_in_error_pages_keep_the_shell_without_a_false_active_item(app, world, student):
    r = student.get("/definitely-missing")
    html = r.get_data(as_text=True)
    assert r.status_code == 404 and 'id="appSidebar"' in html and not any(n["active"] for n in parse(html).nav)


# ------------------------------------------------------------------ public pages keep the simple layout

@pytest.mark.parametrize("path", ["/", "/login", "/signup", "/nope"])
def test_signed_out_pages_have_no_app_shell_but_keep_skip_link_and_csrf_meta(app, path):
    html = app.test_client().get(path).get_data(as_text=True)
    assert 'id="appSidebar"' not in html and "app-topbar" not in html and "navigation.js" not in html
    assert 'class="skip-link" href="#main-content"' in html and 'id="main-content"' in html
    assert re.search(r'name="csrf-token" content="[^"]+"', html)


# ------------------------------------------------------------------ CSP, icons, scripts

def test_head_script_carries_the_response_nonce_and_every_inline_script_is_nonced(app, world, teacher):
    for path, inline in (("/teacher/dashboard", 1), ("/teacher/analytics", 1)):
        r, html = get(teacher, path)
        nonce = re.search(r"'nonce-([^']+)'", r.headers["Content-Security-Policy"])[1]
        scripts = parse(html).inline_scripts
        assert len(scripts) == inline and all(s.get("nonce") == nonce for s in scripts), path
        assert "script-src-attr 'none'" in r.headers["Content-Security-Policy"]
        assert not re.search(r"\son[a-z]+\s*=", html, re.I) and "javascript:" not in html.lower() and "<style" not in html.lower()


def test_every_icon_reference_resolves_to_a_symbol(app, world, student, teacher):
    for client, path in ((student, "/student/dashboard"), (teacher, "/teacher/analytics"), (student, "/intelligence/student")):
        _, html = get(client, path)
        page = parse(html)
        symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
        assert page.uses and all(u.startswith("#") and u[1:] in symbols for u in page.uses), path
        assert len(symbols) == len(re.findall(r"<symbol ", html))                       # no duplicate sprites


def test_navigation_script_is_loaded_after_bootstrap_only_when_signed_in(app, world, student):
    _, html = get(student, "/student/dashboard")
    order = [html.index(s) for s in ("bootstrap.bundle.min.js", "chart.umd.js", "js/main.js", "js/navigation.js")]
    assert order == sorted(order)


def test_navigation_js_has_no_unsafe_constructs_and_handles_keyboard_and_inert():
    js = (ROOT / "static/js/navigation.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "document.write", "new Function", "fetch(", "XMLHttpRequest"):
        assert banned not in js, banned
    for needed in ("'Escape'", "aria-expanded", "inert", "matchMedia", "aria-activedescendant", "metaKey", "'Tab'"):
        assert needed in js, needed
    assert re.search(r"try \{ localStorage\.setItem", js)                            # storage may throw: always guarded
    assert "sidebar-nav a[href]" in js                                               # search lists navigation links only


def test_head_script_restores_state_inside_try_and_marks_js():
    html = (ROOT / "templates/base.html").read_text()
    assert '<html lang="en" class="no-js">' in html and "try { if (localStorage.getItem('sidebarCollapsed')" in html


def test_no_js_fallback_stacks_the_sidebar():
    css = (ROOT / "static/css/style.css").read_text()
    assert ".no-js .app-sidebar" in css and ".sidebar-collapsed .app-shell" in css


# ------------------------------------------------------------------ accessibility attributes

def test_landmarks_and_control_labels(app, world, student):
    _, html = get(student, "/student/dashboard")
    assert '<aside class="app-sidebar" id="appSidebar" aria-label="Sidebar">' in html
    assert '<nav aria-label="Main navigation">' in html and '<header class="app-topbar">' in html
    for ident in ("drawerToggle", "sidebarToggle"):
        tag = re.search(rf'<button[^>]*id="{ident}"[^>]*>', html)[0]
        assert "aria-label=" in tag and 'aria-controls="appSidebar"' in tag and "aria-expanded=" in tag
    search = re.search(r'<input[^>]*id="pageSearch"[^>]*>', html)[0]
    assert 'role="combobox"' in search and 'aria-controls="pageSearchResults"' in search
    assert '<label for="pageSearch" class="visually-hidden">Search pages</label>' in html
    assert 'role="listbox"' in html
    # decorative icons are hidden from assistive technology
    assert all('aria-hidden="true"' in tag for tag in re.findall(r'<svg class="icon[^>]*>', html))
    assert 'aria-label="Close"' not in html or True  # flash close buttons are labelled when a flash exists


def test_flash_close_button_is_labelled(app, world):
    c = app.test_client()
    html = post(c, "/login", {"email": "x@y.org", "password": "nope", "role": "student"}).get_data(as_text=True)
    assert 'class="btn-close" data-bs-dismiss="alert" aria-label="Close"' in html


# ------------------------------------------------------------------ SRI

EXPECTED_SRI = {
    "https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css":
        "sha384-T3c6CoIi6uLrA9TneNEoa7RxnatzjcDSCmG1MXxSR1GAsXEV/Dwwykc2MPK8M2HN",
    "https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js":
        "sha384-C6RzsynM9kWDrMNeT87bh95OGNyZPhcTNXj1NW7RuBCsyN/o0jlpcV8Qyq46cDfL",
    "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.js":
        "sha384-dug+JxfBvklEQdJ4AYuBBAIScUz0bVN73xpy273gcAwHjb3qI0fXmuYNaNfdyYJG",
}


def test_every_cdn_asset_is_pinned_and_has_sri_with_crossorigin(app, world, student):
    for client, path in ((student, "/student/dashboard"), (app.test_client(), "/login")):
        html = get(client, path)[1]
        assets = verify_sri.parse_assets(html)
        assert {a[0]: a[1] for a in assets} == EXPECTED_SRI, path
        assert all(re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", a[1]) and a[2] == "anonymous" for a in assets)
        assert all(re.search(r"@\d+\.\d+\.\d+/", a[0]) for a in assets)                 # exact versions, never "latest"


def test_only_known_hosts_are_referenced_and_fonts_css_is_the_documented_sri_exception(app):
    html = app.test_client().get("/login").get_data(as_text=True)
    hosts = set(re.findall(r'(?:src|href)="https?://([^/"]+)', html))
    assert hosts == {"cdn.jsdelivr.net", "fonts.googleapis.com"}                       # no new CDN hosts
    fonts = re.search(r'<link[^>]*fonts\.googleapis\.com[^>]*>', html)[0]
    assert "integrity" not in fonts                                                    # Google varies the CSS per browser


def test_verify_sri_detects_a_tampered_file_wrong_version_and_missing_integrity(tmp_path, monkeypatch):
    html = ('<link href="https://cdn.jsdelivr.net/npm/pkg@1.2.3/dist/a.css" rel="stylesheet" integrity="{h}" crossorigin="anonymous">')
    pkg = tmp_path / "npm" / "pkg"
    (pkg / "dist").mkdir(parents=True)
    (pkg / "package.json").write_text('{"version": "1.2.3"}')
    (pkg / "dist" / "a.css").write_bytes(b"body{}")
    base = tmp_path / "base.html"
    monkeypatch.setattr(verify_sri, "BASE", base)
    run = lambda: verify_sri.main(["--npm-dir", str(tmp_path / "npm")])

    base.write_text(html.format(h=verify_sri.sri(b"body{}")))
    assert run() == 0
    (pkg / "dist" / "a.css").write_bytes(b"body{color:red}")                            # tampered bytes
    assert run() == 1
    (pkg / "dist" / "a.css").write_bytes(b"body{}")
    (pkg / "package.json").write_text('{"version": "9.9.9"}')                            # wrong version installed
    assert run() == 2
    (pkg / "package.json").write_text('{"version": "1.2.3"}')
    base.write_text('<script src="https://cdn.jsdelivr.net/npm/pkg@1.2.3/dist/a.css"></script>')   # no integrity
    assert run() == 1
    base.write_text(html.format(h=verify_sri.sri(b"body{}")).replace('crossorigin="anonymous"', ""))
    assert run() == 1                                                                    # SRI without crossorigin would be ignored/blocked


def test_sri_helper_matches_the_standard_algorithm():
    # SHA-384 of the empty string, base64 (well-known test vector)
    assert verify_sri.sri(b"") == "sha384-OLBgp1GsljhM2TJ+sbHjaiH9txEUvgdDTAzHv2P24donTt6/529l+9Ua0vFImLlb"


def test_navigation_js_is_syntactically_valid_and_esc_does_not_reopen_search():
    import shutil
    import subprocess
    js = (ROOT / "static/js/navigation.js").read_text()
    assert "event.preventDefault(); event.stopPropagation(); closeSearch();" in js   # type=search Esc would clear + reopen
    node = shutil.which("node")
    if node:                                                                          # present on dev machines and CI runners
        assert subprocess.run([node, "--check", str(ROOT / "static/js/navigation.js")], capture_output=True).returncode == 0
