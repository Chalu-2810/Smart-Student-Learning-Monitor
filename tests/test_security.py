"""Phase 2 / Step 7: security regression tests (CSRF, HTTP methods, rate limits, headers/CSP, privacy,
URL safety, authorization). Everything runs on in-memory SQLite; model training is always mocked."""
import json
import re
from pathlib import Path

import pytest

from app import create_app
from config import ConfigError, build_config
from models import db
from models.models import Doubt, QuizAnswer, QuizAttempt, QuizQuestion, Topic, User
from services.security import build_csp, limiter, safe_url, url_problem

ROOT = Path(__file__).resolve().parent.parent
PW = "Corr3ct-Horse-Battery"
BASE_ENV = {"APP_ENV": "testing", "DATABASE_URL": "sqlite:///:memory:", "CSRF_ENABLED": "true"}


# ------------------------------------------------------------------ helpers

def make_app(**env):
    app = create_app({**BASE_ENV, **env})
    app.config["TESTING"] = True
    with app.app_context():
        db.create_all()
    if limiter.enabled:
        limiter.reset()
    return app


def add_user(app, name, email, role, pw=PW):
    with app.app_context():
        u = User(name=name, email=email, role=role)
        u.set_password(pw)
        db.session.add(u)
        db.session.commit()
        return u.id


def add_topic(app, title="Algebra", active=True, questions=10, video=None, resource=None):
    with app.app_context():
        t = Topic(title=title, description="d", objectives="o", is_active=active, video_url=video, resource_url=resource)
        db.session.add(t)
        db.session.flush()
        for i in range(questions):
            db.session.add(QuizQuestion(topic_id=t.id, question=f"Q{i}?", option_a="a", option_b="b", option_c="c",
                                        option_d="d", correct_answer="A"))
        db.session.commit()
        return t.id


def token(client):
    """A CSRF token for this client's session (the 404 page renders base.html, which carries the meta tag)."""
    html = client.get("/__token").get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html)[1]


def post(client, path, data=None, **kw):
    data = dict(data or {})
    data.setdefault("csrf_token", token(client))
    return client.post(path, data=data, **kw)


def login(client, email, role, pw=PW):
    return post(client, "/login", {"email": email, "password": pw, "role": role})


@pytest.fixture
def app():
    return make_app()


@pytest.fixture
def world(app):
    return seed_world(app)


def seed_world(app):
    """teacher, two students (one with data), one topic with 10 questions."""
    ids = {"teacher": add_user(app, "Terry Teacher", "terry@school.org", "teacher"),
           "s1": add_user(app, "Sally Secretname", "sally@home.org", "student"),
           "s2": add_user(app, "Sam Othername", "sam@home.org", "student"),
           "topic": add_topic(app)}
    with app.app_context():
        a = QuizAttempt(student_id=ids["s1"], topic_id=ids["topic"], score=2, total_questions=10, percentage=20.0)
        db.session.add(a)
        db.session.flush()
        ids["attempt"] = a.id
        db.session.add(Doubt(student_id=ids["s1"], topic_id=ids["topic"], question="I do not get x", category="Concept",
                             difficulty="Hard", status="New"))
        db.session.commit()
        ids["doubt"] = Doubt.query.first().id
        ids["question"] = QuizQuestion.query.first().id
    return ids


def client_as(app, email, role):
    c = app.test_client()
    assert login(c, email, role).status_code == 302
    return c


@pytest.fixture
def teacher(app, world):
    return client_as(app, "terry@school.org", "teacher")


@pytest.fixture
def student(app, world):
    return client_as(app, "sally@home.org", "student")


def counts(app):
    with app.app_context():
        return {m.__tablename__: m.query.count() for m in (User, Topic, QuizQuestion, QuizAttempt, QuizAnswer, Doubt)}


def rules(app, methods=None):
    for r in app.url_map.iter_rules():
        if r.endpoint == "static":
            continue
        ms = (r.methods or set()) - {"HEAD", "OPTIONS"}
        if methods is None or ms & set(methods):
            yield r, ms


def fill(rule):
    return re.sub(r"<(?:int:)?\w+>", "1", rule.rule)


# ================================================================== A. CSRF

def test_csrf_is_on_by_default_everywhere_except_testing_and_cannot_be_disabled():
    base = {"DATABASE_URL": "sqlite:///:memory:"}
    assert build_config({**base, "APP_ENV": "development"})["WTF_CSRF_ENABLED"] is True
    assert build_config({"APP_ENV": "testing", **base})["WTF_CSRF_ENABLED"] is False  # tests opt in explicitly
    with pytest.raises(ConfigError, match="CSRF_ENABLED=false is only allowed"):
        build_config({**base, "APP_ENV": "development", "CSRF_ENABLED": "false"})
    with pytest.raises(ConfigError, match="RATELIMIT_ENABLED=false is only allowed"):
        build_config({**base, "APP_ENV": "development", "RATELIMIT_ENABLED": "false"})


def test_there_are_state_changing_endpoints_to_protect(app):
    paths = {r.rule for r, _ in rules(app, {"POST", "PUT", "PATCH", "DELETE"})}
    assert len(paths) >= 12 and "/logout" in paths and "/intelligence/retrain" in paths and "/login" in paths


def test_every_state_changing_endpoint_rejects_a_missing_token(app, world):
    unprotected = []
    for r, ms in rules(app, {"POST", "PUT", "PATCH", "DELETE"}):
        for m in ms & {"POST", "PUT", "PATCH", "DELETE"}:
            c = app.test_client()
            resp = c.open(fill(r), method=m, data={"x": "y"})
            if resp.status_code != 400 or "Request rejected" not in resp.get_data(as_text=True):
                unprotected.append((m, r.rule, resp.status_code))
    assert not unprotected, unprotected


def test_every_state_changing_endpoint_rejects_an_invalid_token_even_when_logged_in(app, world, teacher):
    before = counts(app)
    for r, ms in rules(app, {"POST"}):
        resp = teacher.post(fill(r), data={"csrf_token": "forged.token.value"})
        assert resp.status_code == 400, (r.rule, resp.status_code)
    assert counts(app) == before


def test_a_token_from_another_session_is_rejected(app, world):
    attacker, victim = app.test_client(), client_as(app, "terry@school.org", "teacher")
    stolen = token(attacker)
    before = counts(app)
    r = victim.post("/teacher/topics/delete/%d" % world["topic"], data={"csrf_token": stolen})
    assert r.status_code == 400 and counts(app) == before


def test_cross_site_style_form_post_without_token_cannot_change_anything(app, world, teacher):
    before = counts(app)
    for path in (f"/teacher/topics/delete/{world['topic']}", f"/teacher/quiz/question/delete/{world['question']}",
                 f"/teacher/doubts/{world['doubt']}/status", "/logout", "/teacher/topics/create"):
        assert teacher.post(path, data={"title": "x", "description": "y", "status": "Resolved"}).status_code == 400
    assert counts(app) == before
    assert teacher.get("/teacher/dashboard").status_code == 200  # and the logout CSRF did not log them out


def test_every_post_form_template_contains_a_csrf_token():
    offenders = []
    for f in sorted((ROOT / "templates").rglob("*.html")):
        for m in re.finditer(r"<form\b[^>]*>.*?</form>", f.read_text(), re.S | re.I):
            if re.search(r'method="?post"?', m.group(0).split(">")[0], re.I) and "csrf_token" not in m.group(0):
                offenders.append(str(f.relative_to(ROOT)))
    assert not offenders, offenders


def test_no_form_posts_without_an_explicit_method_or_uses_get_for_mutations():
    for f in (ROOT / "templates").rglob("*.html"):
        for tag in re.findall(r"<form\b[^>]*>", f.read_text(), re.I):
            if "method=" not in tag.lower():
                assert "action=" not in tag.lower(), (f, tag)  # a bare <form> is a GET search form at most


def test_rendered_post_forms_carry_a_token_that_works(app, world, teacher, student):
    pages = {"teacher": ["/teacher/topics", f"/teacher/topics/create", f"/teacher/topics/edit/{world['topic']}",
                         f"/teacher/quiz/{world['topic']}", "/teacher/doubts", "/intelligence/teacher"]}
    for path in pages["teacher"]:
        html = teacher.get(path).get_data(as_text=True)
        assert 'name="csrf_token"' in html, path
    for path in ("/student/dashboard", "/student/doubt", f"/student/quiz/{world['topic']}"):
        assert 'name="csrf_token"' in student.get(path).get_data(as_text=True), path
    anon = app.test_client()
    for path in ("/login", "/signup"):
        assert 'name="csrf_token"' in anon.get(path).get_data(as_text=True), path


def test_ajax_requests_can_send_the_token_in_a_header(app, world, teacher):
    t = token(teacher)
    assert teacher.post("/logout", headers={"X-CSRFToken": t}).status_code == 302
    js = (ROOT / "static/js/main.js").read_text()
    assert "X-CSRFToken" in js and 'meta[name="csrf-token"]' in js


def test_base_template_exposes_the_token_for_scripts(app):
    assert re.search(r'<meta name="csrf-token" content="[^"]+">', app.test_client().get("/login").get_data(as_text=True))


def test_csrf_failure_page_is_friendly_and_leaks_nothing(app):
    r = app.test_client().post("/login", data={"email": "a@b.c", "password": "x"})
    body = r.get_data(as_text=True)
    assert r.status_code == 400 and "reload the page" in body and "Traceback" not in body and "CSRF" not in body


def test_legitimate_form_submissions_still_work(app, world):
    anon = app.test_client()
    r = post(anon, "/signup", {"name": "New Kid", "email": "kid@home.org", "password": "longenough1",
                               "confirm_password": "longenough1", "role": "student"})
    assert r.status_code == 302 and "/student/dashboard" in r.headers["Location"]
    t = client_as(app, "terry@school.org", "teacher")
    r = post(t, "/teacher/topics/create", {"title": "Geometry", "description": "shapes", "objectives": "a",
                                           "video_url": "https://v.example/1", "resource_url": "http://r.example/x"})
    assert r.status_code == 302
    with app.app_context():
        tid = Topic.query.filter_by(title="Geometry").one().id
    r = post(t, f"/teacher/quiz/{tid}", {"question": "2+2?", "option_a": "4", "option_b": "3", "option_c": "5",
                                         "option_d": "6", "correct_answer": "A"})
    assert r.status_code in (200, 302)
    with app.app_context():
        assert QuizQuestion.query.filter_by(topic_id=tid).count() == 1
        qid = QuizQuestion.query.filter_by(topic_id=tid).one().id
        did = Doubt.query.first().id
    assert post(t, f"/teacher/doubts/{did}/status", {"status": "Resolved"}).status_code == 302
    assert post(t, f"/teacher/quiz/question/delete/{qid}").status_code == 302
    assert post(t, f"/teacher/topics/edit/{tid}", {"title": "Geometry 2", "description": "shapes", "is_active": "on"}).status_code == 302
    assert post(t, f"/teacher/topics/delete/{tid}").status_code == 302
    s = client_as(app, "sam@home.org", "student")
    assert post(s, "/student/doubt", {"topic_id": world["topic"], "question": "What is a variable?"}).status_code == 302
    form = {f"question_{q}": "A" for q in range(1, 100)}
    with app.app_context():
        form = {f"question_{q.id}": "A" for q in QuizQuestion.query.filter_by(topic_id=world["topic"])}
    r = post(s, f"/student/quiz/{world['topic']}", form)
    assert r.status_code == 302 and "/student/result/" in r.headers["Location"]
    assert s.get(r.headers["Location"]).status_code == 200
    assert post(s, "/logout").status_code == 302


# ================================================================== B. HTTP method safety

MUTATING_ENDPOINTS = ["/logout", "/intelligence/retrain", "/teacher/topics/delete/1", "/teacher/quiz/question/delete/1",
                      "/teacher/doubts/1/status"]


@pytest.mark.parametrize("path", MUTATING_ENDPOINTS)
def test_state_changing_endpoints_reject_get(app, world, teacher, path):
    assert teacher.get(path).status_code == 405
    assert app.test_client().get(path).status_code == 405


def test_logout_get_does_not_log_out_and_post_does(app, world, teacher):
    assert teacher.get("/logout").status_code == 405
    assert teacher.get("/teacher/dashboard").status_code == 200
    assert post(teacher, "/logout").status_code == 302
    assert teacher.get("/teacher/dashboard").status_code == 302  # session is gone


def test_logout_clears_the_whole_session(app, world, teacher):
    post(teacher, "/logout")
    with teacher.session_transaction() as s:
        assert "_user_id" not in s


def test_navigation_logout_is_a_post_form_not_a_link(teacher):
    html = teacher.get("/teacher/dashboard").get_data(as_text=True)
    assert re.search(r'<form method="post" action="/logout"', html) and 'href="/logout"' not in html


def test_no_get_endpoint_changes_stored_data(app, world, teacher, student):
    before = counts(app)
    for who, c in (("teacher", teacher), ("student", student)):
        for r, ms in rules(app):
            if "GET" in ms and r.rule not in ("/logout",):
                c.get(fill(r))
    assert counts(app) == before
    with app.app_context():
        assert Topic.query.get(world["topic"]).is_active is True
        assert Doubt.query.first().status == "New"


def test_state_changing_routes_do_not_accept_get_in_the_url_map(app):
    for r, ms in rules(app):
        if r.rule in MUTATING_ENDPOINTS or "delete" in r.rule or r.rule.endswith("/status") or r.rule.endswith("retrain"):
            assert ms == {"POST"}, (r.rule, ms)


def test_web_retrain_runs_training_via_post_in_development(app, world, teacher, monkeypatch):
    calls = []
    import services.ml.train_risk_model as trm
    monkeypatch.setattr(trm, "train", lambda: calls.append(1))
    assert app.config["ALLOW_WEB_RETRAIN"] is True
    r = post(teacher, "/intelligence/retrain")
    assert r.status_code == 302 and calls == [1]
    assert 'action="/intelligence/retrain"' in teacher.get("/intelligence/teacher").get_data(as_text=True)


def test_retrain_is_not_available_when_web_retraining_is_off(world, monkeypatch):
    app = make_app(ALLOW_WEB_RETRAIN="false")
    add_user(app, "T", "t@school.org", "teacher")
    c = client_as(app, "t@school.org", "teacher")
    calls = []
    import services.ml.train_risk_model as trm
    monkeypatch.setattr(trm, "train", lambda: calls.append(1))
    assert post(c, "/intelligence/retrain").status_code == 404 and calls == []
    page = c.get("/intelligence/teacher").get_data(as_text=True)
    assert "flask --app app train-risk-model" in page and 'action="/intelligence/retrain"' not in page


def test_retrain_requires_a_teacher(app, world, student, monkeypatch):
    import services.ml.train_risk_model as trm
    calls = []
    monkeypatch.setattr(trm, "train", lambda: calls.append(1))
    assert post(student, "/intelligence/retrain").status_code == 302
    assert post(app.test_client(), "/intelligence/retrain").status_code == 302
    assert calls == []


def test_production_cannot_enable_web_retraining_and_defaults_to_cli_only():
    prod = {"APP_ENV": "production", "SECRET_KEY": "Zq8!vLw3-Rt7pXn2_Jk5mBd9-Hc4yGf6Ue1sAo0", "TRUSTED_PROXY_COUNT": "1",
            "DATABASE_URL": "postgresql://u:p@db.example.com/x?sslmode=require"}
    assert build_config(prod)["ALLOW_WEB_RETRAIN"] is False
    with pytest.raises(ConfigError, match="train-risk-model"):
        build_config({**prod, "ALLOW_WEB_RETRAIN": "true"})


def test_train_risk_model_cli_command(app, monkeypatch):
    import services.ml.train_risk_model as trm
    calls = []
    monkeypatch.setattr(trm, "train", lambda: calls.append(1))
    r = app.test_cli_runner().invoke(args=["train-risk-model"])
    assert r.exit_code == 0 and calls == [1] and "retrained" in r.output


# ================================================================== C. rate limiting

def rl_app(**env):
    return make_app(RATELIMIT_ENABLED="true", CSRF_ENABLED="false", **env)


def attempt(c, email="a@x.org", pw="wrong", ip="10.0.0.1"):
    return c.post("/login", data={"email": email, "password": pw, "role": "student"}, environ_base={"REMOTE_ADDR": ip})


def test_login_is_rate_limited_per_ip_without_slowing_other_routes():
    app = rl_app(RATELIMIT_LOGIN_IP="3 per minute", RATELIMIT_LOGIN_ACCOUNT="100 per minute")
    c = app.test_client()
    codes = [attempt(c, email=f"u{i}@x.org").status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = attempt(c, email="u9@x.org")
    assert "Too many attempts" in r.get_data(as_text=True) and int(r.headers["Retry-After"]) > 0
    assert c.get("/login").status_code == 200 and c.get("/").status_code == 200  # GETs are not limited
    assert attempt(c, email="u9@x.org", ip="10.0.0.2").status_code == 200  # another client IP is unaffected


def test_login_is_rate_limited_per_account_across_many_ips():
    app = rl_app(RATELIMIT_LOGIN_IP="1000 per minute", RATELIMIT_LOGIN_ACCOUNT="3 per minute")
    c = app.test_client()
    codes = [attempt(c, email="victim@x.org", ip=f"10.1.0.{i}").status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert attempt(c, email="Victim@X.org", ip="10.9.9.9").status_code == 429  # case-insensitive key
    assert attempt(c, email="someone-else@x.org", ip="10.9.9.9").status_code == 200


def test_successful_logins_also_count_and_limits_do_not_leak_whether_an_account_exists():
    app = rl_app(RATELIMIT_LOGIN_IP="1000 per minute", RATELIMIT_LOGIN_ACCOUNT="2 per minute")
    add_user(app, "Real", "real@x.org", "student")
    c = app.test_client()
    real = [attempt(c, email="real@x.org", pw="bad", ip=f"10.2.0.{i}").status_code for i in range(3)]
    ghost = [attempt(c, email="ghost@x.org", pw="bad", ip=f"10.3.0.{i}").status_code for i in range(3)]
    assert real == ghost == [200, 200, 429]


def test_signup_is_rate_limited():
    app = rl_app(RATELIMIT_SIGNUP_IP="2 per minute")
    c = app.test_client()
    codes = []
    for i in range(4):
        codes.append(c.post("/signup", data={"name": "N", "email": f"n{i}@x.org", "password": "longenough1",
                                              "confirm_password": "longenough1", "role": "student"}).status_code)
        c.post("/logout")
    assert codes[:2] == [302, 302] and codes[2:] == [429, 429]


def test_rate_limit_state_resets_between_apps_so_tests_are_independent():
    app = rl_app(RATELIMIT_LOGIN_IP="1 per minute", RATELIMIT_LOGIN_ACCOUNT="100 per minute")
    assert attempt(app.test_client()).status_code == 200


def test_rate_limits_are_disabled_in_the_default_test_app_so_the_suite_stays_fast(app):
    c = app.test_client()
    assert all(c.post("/login", data={"email": "a@b.c", "password": "x"}, follow_redirects=False).status_code == 400
               for _ in range(30))  # (400: CSRF token missing; point is: never 429)


def test_rate_limit_configuration_is_validated_and_cannot_be_disabled_in_production():
    base = {"APP_ENV": "development", "DATABASE_URL": "sqlite:///:memory:"}
    with pytest.raises(ConfigError, match="RATELIMIT_LOGIN_IP is not a valid rate limit"):
        build_config({**base, "RATELIMIT_LOGIN_IP": "lots please"})
    cfg = build_config(base)
    assert cfg["RATELIMIT_STORAGE_URI"] == "memory://" and cfg["RATELIMIT_ENABLED"] is True
    assert cfg["RATELIMIT_LOGIN_IP"] == "10 per minute;100 per hour"
    assert cfg["RATELIMIT_LOGIN_ACCOUNT"] == "5 per minute;30 per hour"
    assert cfg["RATELIMIT_SIGNUP_IP"] == "10 per minute;60 per hour"


# ================================================================== D. security headers and CSP

def test_security_headers_on_html_json_errors_and_redirects(app, world, teacher):
    for resp in (app.test_client().get("/login"), app.test_client().get("/health"), app.test_client().get("/missing"),
                 app.test_client().get("/teacher/dashboard"), teacher.get("/teacher/analytics"),
                 teacher.get("/intelligence/api/topics")):
        h = resp.headers
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["X-Frame-Options"] == "DENY"
        assert h["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
        assert "camera=()" in h["Permissions-Policy"]


def test_static_files_get_the_headers_too(app):
    r = app.test_client().get("/static/css/style.css")
    assert r.status_code == 200 and r.headers["X-Content-Type-Options"] == "nosniff"


def test_hsts_only_in_production_over_https(app):
    c = app.test_client()
    assert "Strict-Transport-Security" not in c.get("/login", base_url="https://localhost").headers  # testing env
    app.config["ENVIRONMENT"] = "production"
    assert "Strict-Transport-Security" not in c.get("/login").headers                                # production over http
    hsts = c.get("/login", base_url="https://localhost").headers["Strict-Transport-Security"]
    assert hsts == "max-age=31536000"


def parse_csp(value):
    out = {}
    for part in value.split(";"):
        bits = part.split()
        if bits:
            out[bits[0]] = bits[1:]
    return out


def test_csp_directives_are_restrictive_and_match_the_frontend(app):
    csp = parse_csp(app.test_client().get("/login").headers["Content-Security-Policy"])
    assert csp["default-src"] == ["'self'"] and csp["object-src"] == ["'none'"] and csp["base-uri"] == ["'self'"]
    assert csp["form-action"] == ["'self'"] and csp["frame-ancestors"] == ["'none'"]
    assert "'unsafe-inline'" not in csp["script-src"] and "'unsafe-eval'" not in csp["script-src"]
    assert "'unsafe-inline'" not in csp["style-src"] and csp["script-src-attr"] == ["'none'"]
    assert csp["style-src-attr"] == ["'unsafe-inline'"]
    assert "https://cdn.jsdelivr.net" in csp["script-src"] and "https://fonts.googleapis.com" in csp["style-src"]
    assert "https://fonts.gstatic.com" in csp["font-src"]


def _all_pages(app, world, teacher, student):
    t, s = world["topic"], world["attempt"]
    for path in ("/", "/login", "/signup", "/missing", "/teacher/dashboard", "/teacher/topics", "/teacher/topics/create",
                 f"/teacher/topics/edit/{t}", f"/teacher/quiz/{t}", "/teacher/doubts", "/teacher/analytics",
                 "/intelligence/teacher"):
        yield path, teacher if path.startswith(("/teacher", "/intelligence")) else app.test_client()
    for path in ("/student/dashboard", f"/student/topic/{t}", "/student/doubt", f"/student/quiz/{t}",
                 f"/student/result/{s}", "/student/progress", "/intelligence/student"):
        yield path, student


def source_allowed(csp, directive, url):
    origin = re.match(r"https?://[^/]+", url)
    origin = origin[0] if origin else None
    return origin is None or origin in csp[directive]


def test_every_page_only_loads_resources_the_csp_allows(app, world, teacher, student):
    seen_cdn = set()
    for path, c in _all_pages(app, world, teacher, student):
        resp = c.get(path)
        assert resp.status_code in (200, 404), (path, resp.status_code)
        html, csp = resp.get_data(as_text=True), parse_csp(resp.headers["Content-Security-Policy"])
        nonce = re.search(r"'nonce-([^']+)'", resp.headers["Content-Security-Policy"])[1]
        for src in re.findall(r'<script[^>]+src="([^"]+)"', html):
            assert source_allowed(csp, "script-src", src), (path, src)
            seen_cdn.add(src) if src.startswith("http") else None
        for href in re.findall(r'<link[^>]+href="([^"]+)"', html):
            assert source_allowed(csp, "style-src", href), (path, href)
        for tag in re.findall(r"<script\b[^>]*>", html):
            if "src=" not in tag:
                assert f'nonce="{nonce}"' in tag, (path, tag)  # inline scripts must carry this response's nonce
        assert not re.search(r"\son[a-z]+\s*=", html, re.I), path          # no inline event handlers
        assert "<style" not in html.lower(), path                           # no <style> blocks
        assert not re.search(r"javascript:", html, re.I), path
    assert {"https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js",
            "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.js"} <= seen_cdn


def test_analytics_inline_chart_script_is_nonced_and_nonce_is_fresh_per_response(app, world, teacher):
    a, b = teacher.get("/teacher/analytics"), teacher.get("/teacher/analytics")
    na = re.search(r"'nonce-([^']+)'", a.headers["Content-Security-Policy"])[1]
    nb = re.search(r"'nonce-([^']+)'", b.headers["Content-Security-Policy"])[1]
    html = a.get_data(as_text=True)
    # Phase 5: charts are drawn by static/js/teacher.js from data attributes, so no page needs an inline chart script.
    assert na != nb and f'<script nonce="{na}">' in html and "new Chart(" not in html and "js/teacher.js" in html


def test_csp_builder_and_static_assets_do_not_use_remote_urls_or_inline_handlers():
    assert "'nonce-abc'" in build_csp("abc")
    css = (ROOT / "static/css/style.css").read_text()
    assert "@import" not in css and "url(http" not in css
    assert "eval(" not in (ROOT / "static/js/main.js").read_text()


def test_delete_confirmations_use_data_attributes_handled_by_main_js(teacher, world):
    html = teacher.get("/teacher/topics").get_data(as_text=True)
    assert "data-confirm=" in html and "onsubmit" not in html
    assert "data-confirm" in (ROOT / "static/js/main.js").read_text()


# ================================================================== E. privacy

FORBIDDEN_KEYS = {"name", "email", "student_id", "id", "user_id", "features", "password", "password_hash", "role"}


def walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_keys(v)


INTELLIGENCE_APIS = ["/intelligence/api/at-risk", "/intelligence/api/topics", "/intelligence/api/doubts",
                     "/intelligence/api/data-quality", "/intelligence/api/ml-insights"]


@pytest.mark.parametrize("path", INTELLIGENCE_APIS)
def test_teacher_apis_expose_no_identifiable_student_data(app, world, teacher, path):
    r = teacher.get(path)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    for secret in ("Secretname", "Sally", "sally@home.org", "Othername", "sam@home.org", "I do not get x"):
        assert secret not in body, (path, secret)
    assert not (set(walk_keys(r.get_json())) & FORBIDDEN_KEYS), (path, set(walk_keys(r.get_json())))


def test_at_risk_api_returns_only_class_level_aggregates():
    app = make_app(MIN_COHORT_SIZE="2")  # the privacy threshold is covered in tests/test_ops_privacy.py
    seed_world(app)
    data = client_as(app, "terry@school.org", "teacher").get("/intelligence/api/at-risk").get_json()
    assert set(data) == {"suppressed", "min_cohort_size", "notice", "student_count", "high_risk_count", "risk_groups",
                         "signals"}
    assert data["student_count"] == 2 and sum(g["count"] for g in data["risk_groups"]) == 2
    assert all(set(g) == {"label", "levels", "count"} for g in data["risk_groups"])
    assert all(set(s) == {"label", "count"} for s in data["signals"])


def test_per_student_lookup_endpoint_no_longer_exists(app, world, teacher):
    for sid in (world["s1"], world["s2"], 999):
        assert teacher.get(f"/intelligence/api/at-risk/{sid}").status_code == 404


def test_intelligence_dashboard_page_shows_aggregates_not_individuals():
    app = make_app(MIN_COHORT_SIZE="2")
    seed_world(app)
    html = client_as(app, "terry@school.org", "teacher").get("/intelligence/teacher").get_data(as_text=True)
    assert "Class risk screening" in html and "Common warning signals" in html
    assert "Student ID" not in html and "Sally" not in html and "sally@home.org" not in html
    assert "Topic performance" in html and "Doubt categories" in html


def test_other_teacher_pages_stay_anonymous(app, world, teacher):
    for path in ("/teacher/doubts", "/teacher/analytics", "/teacher/dashboard", "/intelligence/teacher"):
        html = teacher.get(path).get_data(as_text=True)
        assert "Sally" not in html and "sally@home.org" not in html and "Sam Othername" not in html, path


def test_student_still_sees_their_own_insights(app, world, student):
    html = student.get("/intelligence/student").get_data(as_text=True)
    assert "support priority" in html and "Signals to review" in html


def test_teacher_dashboards_still_work_with_no_students_at_all():
    app = make_app()
    add_user(app, "T", "t@school.org", "teacher")
    c = client_as(app, "t@school.org", "teacher")
    assert c.get("/intelligence/api/at-risk").get_json()["student_count"] is None  # suppressed, not 0
    assert c.get("/intelligence/teacher").status_code == 200


# ================================================================== F. URL validation

SAFE_URLS = ["https://www.youtube.com/watch?v=abc123", "http://school.example.org/notes.pdf", "https://a.example/path?q=1#frag",
             "HTTPS://EXAMPLE.COM/x", "https://example.com:8443/x", "https://192.168.1.10/lesson", "https://[2001:db8::1]/x",
             "https://sub.domain.example.co.uk/a%20b", "", None]
UNSAFE_URLS = ["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "data:text/html,<script>alert(1)</script>",
               "file:///etc/passwd", "vbscript:msgbox(1)", "ftp://example.com/x", "mailto:a@b.c", "blob:https://a.b/c",
               "//evil.example/x", "/relative/path", "example.com/no-scheme", "https://", "https:///nohost", "http://",
               "https://user:pass@example.com/", "https://user@example.com/", "https://exa mple.com", "https://example.com/a b",
               "https://example.com/\n", "https://example.com/\x00", "https://example.com\\@evil.com", "https:\\\\example.com",
               "https://example.com:99999/x", "https://example.com:abc/x", "https://example.com:0/", "https://.example.com/",
               "https://exa..mple.com/", "https://example.com/" + "a" * 500, "javascript://example.com/%0aalert(1)",
               "https://[::1/x"]


@pytest.mark.parametrize("url", SAFE_URLS)
def test_safe_urls_are_accepted(url):
    assert url_problem(url) is None


@pytest.mark.parametrize("url", UNSAFE_URLS)
def test_unsafe_or_malformed_urls_are_rejected(url):
    assert url_problem(url, "Video URL"), repr(url)


def test_length_limit_is_exactly_the_column_size():
    ok = "https://e.com/" + "a" * (500 - len("https://e.com/"))
    assert len(ok) == 500 and url_problem(ok) is None and url_problem(ok + "a")


@pytest.mark.parametrize("field", ["video_url", "resource_url"])
@pytest.mark.parametrize("bad", ["javascript:alert(1)", "data:text/html;base64,PHNjcmlwdD4=", "file:///etc/passwd",
                                 "https://example.com/" + "a" * 600, "https://exa mple.com", "not a url"])
def test_teacher_cannot_save_unsafe_urls_on_create_or_edit(app, world, teacher, field, bad):
    form = {"title": "Evil", "description": "d", "objectives": "", "video_url": "", "resource_url": "", field: bad}
    before = counts(app)
    r = post(teacher, "/teacher/topics/create", form)
    assert r.status_code == 400 and counts(app) == before
    r = post(teacher, f"/teacher/topics/edit/{world['topic']}", {**form, "title": "Algebra", "is_active": "on"})
    assert r.status_code == 400
    with app.app_context():
        t = Topic.query.get(world["topic"])
        assert not t.video_url and not t.resource_url and t.title == "Algebra"


def test_teacher_can_save_safe_urls_and_empty_ones(app, world, teacher):
    r = post(teacher, f"/teacher/topics/edit/{world['topic']}",
             {"title": "Algebra", "description": "d", "video_url": "https://youtu.be/x", "resource_url": "http://school.example/n.pdf",
              "is_active": "on"})
    assert r.status_code == 302
    r = post(teacher, "/teacher/topics/create", {"title": "No links", "description": "d", "video_url": "", "resource_url": ""})
    assert r.status_code == 302
    with app.app_context():
        assert Topic.query.get(world["topic"]).video_url == "https://youtu.be/x"


def test_templates_render_links_safely_even_for_legacy_bad_values(app):
    tid = add_topic(app, video="javascript:alert(1)", resource='https://ok.example/"onmouseover="alert(1)')
    add_user(app, "S", "s@home.org", "student")
    c = client_as(app, "s@home.org", "student")
    html = c.get(f"/student/topic/{tid}").get_data(as_text=True)
    assert "javascript:" not in html and "Watch Lesson" not in html                 # unsafe stored scheme: no link at all
    assert '"onmouseover' not in html and "&#34;onmouseover" in html or "View Material" not in html  # quote is escaped
    tid2 = add_topic(app, title="Good", video="https://youtu.be/abc", resource="http://x.example/y")
    html = c.get(f"/student/topic/{tid2}").get_data(as_text=True)
    assert re.search(r'<a href="https://youtu.be/abc" target="_blank" rel="noopener noreferrer"', html)
    assert 'href="http://x.example/y"' in html


def test_safe_url_filter():
    assert safe_url("https://a.example/") == "https://a.example/" and safe_url("javascript:x") is None and safe_url(None) is None


# ================================================================== G. authentication / authorization

TEACHER_GET = ["/teacher/dashboard", "/teacher/topics", "/teacher/topics/create", "/teacher/topics/edit/1", "/teacher/quiz/1",
               "/teacher/doubts", "/teacher/analytics", "/intelligence/teacher"] + INTELLIGENCE_APIS
STUDENT_GET = ["/student/dashboard", "/student/topic/1", "/student/doubt", "/student/quiz/1", "/student/result/1",
               "/student/progress", "/intelligence/student"]


@pytest.mark.parametrize("path", TEACHER_GET + STUDENT_GET)
def test_anonymous_users_are_sent_to_login(app, world, path):
    r = app.test_client().get(path)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


@pytest.mark.parametrize("path", TEACHER_GET)
def test_students_cannot_use_teacher_functions(app, world, student, path):
    r = student.get(path)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert "Sally" not in r.get_data(as_text=True)


@pytest.mark.parametrize("path", STUDENT_GET)
def test_teachers_cannot_use_student_only_functions(app, world, teacher, path):
    r = teacher.get(path)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_students_cannot_change_teacher_data_with_valid_tokens(app, world, student):
    before = counts(app)
    for path, data in ((f"/teacher/topics/delete/{world['topic']}", {}), ("/teacher/topics/create", {"title": "x", "description": "y"}),
                       (f"/teacher/topics/edit/{world['topic']}", {"title": "Hacked", "description": "y"}),
                       (f"/teacher/quiz/question/delete/{world['question']}", {}),
                       (f"/teacher/doubts/{world['doubt']}/status", {"status": "Resolved"}),
                       (f"/teacher/quiz/{world['topic']}", {"question": "q", "option_a": "a", "option_b": "b", "option_c": "c",
                                                           "option_d": "d", "correct_answer": "A"}),
                       ("/intelligence/retrain", {})):
        assert post(student, path, data).status_code == 302, path
    assert counts(app) == before
    with app.app_context():
        assert Topic.query.get(world["topic"]).title == "Algebra" and Doubt.query.first().status == "New"


def test_teachers_cannot_submit_student_actions(app, world, teacher):
    before = counts(app)
    form = {f"question_{i}": "A" for i in range(1, 200)}
    assert post(teacher, f"/student/quiz/{world['topic']}", form).status_code == 302
    assert post(teacher, "/student/doubt", {"topic_id": world["topic"], "question": "hi"}).status_code == 302
    assert counts(app) == before


LEAK_PATTERN = r"20(\.0)?\s*%|\b2\s*/\s*10\b|Sally"


def test_quiz_results_are_visible_only_to_their_owner(app, world, student):
    owner = student.get(f"/student/result/{world['attempt']}")
    assert owner.status_code == 200
    assert re.search(LEAK_PATTERN, owner.get_data(as_text=True))       # positive control: the pattern does detect the data
    other = client_as(app, "sam@home.org", "student")
    other.get("/student/dashboard")  # consume the one-time "Welcome back" flash so the pages are comparable
    stranger = other.get(f"/student/result/{world['attempt']}")
    missing = other.get("/student/result/987654")
    assert stranger.status_code == missing.status_code == 404           # existence is not revealed
    norm = lambda r: re.sub(r'name="csrf-token" content="[^"]+"|<script nonce="[^"]+">', "", r.get_data(as_text=True))  # per-response values
    assert norm(stranger) == norm(missing)
    page = stranger.get_data(as_text=True)
    # The owner's score (2 of 10 = 20.0%) must not appear in any rendered form. (A bare "20" substring is not a
    # usable check: the shell's icon sprite contains path coordinates.)
    assert not re.search(LEAK_PATTERN, page)


def test_teachers_do_not_get_individual_quiz_results(app, world, teacher):
    r = teacher.get(f"/student/result/{world['attempt']}")
    assert r.status_code == 302 and "/login" in r.headers["Location"]  # by design: teachers see aggregates only


def test_student_dashboard_and_progress_only_show_the_students_own_data(app, world):
    sam = client_as(app, "sam@home.org", "student")
    assert "20.0" not in sam.get("/student/progress").get_data(as_text=True)


def test_login_does_not_reveal_whether_an_email_exists(app, world):
    c1, c2 = app.test_client(), app.test_client()
    wrong_pw = post(c1, "/login", {"email": "sally@home.org", "password": "nope-nope", "role": "student"})
    no_user = post(c2, "/login", {"email": "ghost@home.org", "password": "nope-nope", "role": "student"})
    strip = lambda r: re.sub(r'name="csrf-token" content="[^"]+"|name="csrf_token" value="[^"]+"|<script nonce="[^"]+">|(?<=name="email" class="form-control" placeholder="you@example.com"\n               autocomplete="username" value=")[^"]*', "", r.get_data(as_text=True))  # per-response values + the user's own echoed email
    assert wrong_pw.status_code == no_user.status_code == 200
    assert strip(wrong_pw) == strip(no_user) and "Invalid email or password." in strip(no_user)
    # the only thing echoed back is what the visitor typed, so nothing depends on whether the account exists
    assert 'value="sally@home.org"' in wrong_pw.get_data(as_text=True) and 'value="ghost@home.org"' in no_user.get_data(as_text=True)


def test_login_for_an_unknown_email_still_performs_a_password_hash_check(app, world, monkeypatch):
    import routes.auth as auth
    calls = []
    real = auth.check_password_hash
    monkeypatch.setattr(auth, "check_password_hash", lambda *a: (calls.append(1), real(*a))[1])
    post(app.test_client(), "/login", {"email": "ghost@home.org", "password": "x", "role": "student"})
    assert calls == [1]


def test_wrong_role_is_only_reported_after_the_correct_password(app, world):
    c = app.test_client()
    r = post(c, "/login", {"email": "terry@school.org", "password": "wrong-password", "role": "student"})
    assert "Invalid email or password." in r.get_data(as_text=True)
    r = post(c, "/login", {"email": "terry@school.org", "password": PW, "role": "student"})
    assert r.status_code == 200 and "not registered as a student" in r.get_data(as_text=True)
    assert "_user_id" not in dict(c.get("/login").request.environ.get("flask.session", {}) or {})


def test_login_role_parameter_cannot_inject_markup(app):
    for url in ('/login?role="><script>alert(1)</script>', "/login?role=admin"):
        html = app.test_client().get(url).get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html and 'value="student"' in html
    c = app.test_client()
    html = post(c, "/login", {"email": "a@b.c", "password": "x", "role": '"><b>'}).get_data(as_text=True)
    assert "<b>" not in html


def test_signup_cannot_create_a_teacher_when_public_teacher_signup_is_off(world):
    app = make_app(ALLOW_PUBLIC_TEACHER_SIGNUP="false")
    c = app.test_client()
    r = post(c, "/signup", {"name": "Evil", "email": "evil@x.org", "password": "longenough1", "confirm_password": "longenough1",
                            "role": "teacher"})
    assert r.status_code == 403
    with app.app_context():
        assert User.query.filter_by(email="evil@x.org").count() == 0


def test_signup_ignores_unknown_roles_and_never_stores_plaintext_passwords(app):
    c = app.test_client()
    post(c, "/signup", {"name": "Z", "email": "z@x.org", "password": "longenough1", "confirm_password": "longenough1", "role": "admin"})
    with app.app_context():
        u = User.query.filter_by(email="z@x.org").one()
        assert u.role == "student" and "longenough1" not in u.password_hash and u.password_hash.startswith(("scrypt:", "pbkdf2:"))


def test_session_cookie_flags():
    app = make_app()
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True and app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    r = app.test_client().get("/login")
    cookie = r.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
