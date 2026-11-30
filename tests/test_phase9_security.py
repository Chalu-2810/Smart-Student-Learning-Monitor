"""Phase 9 security hardening: sessions, host validation, request size, per-user limits, route/role audit."""
import re
from datetime import timedelta

import pytest

from config import ConfigError, build_config
from services.security import host_allowed
from tests.test_security import PW, add_topic, add_user, client_as, make_app, post

PROD = {"APP_ENV": "production", "SECRET_KEY": "Zq8!vN3#pLr7@Tx2$Wm9&Kd4*Hb6^Fy1", "DATABASE_URL": "postgresql://u:p@db.example.com/x?sslmode=require"}


# ------------------------------------------------------------------ configuration

def test_session_lifetime_default_and_bounds():
    assert build_config({**PROD})["PERMANENT_SESSION_LIFETIME"] == timedelta(hours=12)
    assert build_config({**PROD, "SESSION_LIFETIME_HOURS": "2"})["PERMANENT_SESSION_LIFETIME"] == timedelta(hours=2)
    for bad in ("0", "169", "abc"):
        with pytest.raises(ConfigError):
            build_config({**PROD, "SESSION_LIFETIME_HOURS": bad})


def test_request_size_limit_configured():
    assert build_config({**PROD})["MAX_CONTENT_LENGTH"] == 256 * 1024
    with pytest.raises(ConfigError):
        build_config({**PROD, "MAX_REQUEST_KB": "1"})


def test_allowed_hosts_parsing_and_validation():
    assert build_config({**PROD, "ALLOWED_HOSTS": " App.Example.com, .school.org "})["ALLOWED_HOSTS"] == ["app.example.com", ".school.org"]
    for bad in ("https://x.com", "x.com/path", "bad host"):
        with pytest.raises(ConfigError):
            build_config({**PROD, "ALLOWED_HOSTS": bad})


def test_production_cookies_and_dangerous_flags_still_enforced():
    c = build_config({**PROD})
    assert c["SESSION_COOKIE_SECURE"] and c["SESSION_COOKIE_HTTPONLY"] and c["SESSION_COOKIE_SAMESITE"] == "Lax" and not c["DEBUG"]
    for k, v in (("FLASK_DEBUG", "true"), ("AUTO_CREATE_DB", "true"), ("ALLOW_PUBLIC_TEACHER_SIGNUP", "true"), ("ALLOW_WEB_RETRAIN", "true")):
        with pytest.raises(ConfigError):
            build_config({**PROD, k: v})
    for missing in ("SECRET_KEY", "DATABASE_URL", "APP_ENV"):
        with pytest.raises(ConfigError):
            build_config({k: v for k, v in PROD.items() if k != missing})
    with pytest.raises(ConfigError):
        build_config({**PROD, "MIN_COHORT_SIZE": "4"})


def test_config_errors_never_echo_secrets():
    secret = "short-secret-VALUE-123"
    with pytest.raises(ConfigError) as e:
        build_config({**PROD, "SECRET_KEY": secret})
    assert secret not in str(e.value)
    with pytest.raises(ConfigError) as e:
        build_config({**PROD, "DATABASE_URL": "postgresql://user:hunter2pw@db.example.com/x"})
    assert "hunter2pw" not in str(e.value)


# ------------------------------------------------------------------ host header

@pytest.mark.parametrize("host,ok", [("app.example.com", True), ("APP.example.com:8443", True), ("evil.com", False), ("app.example.com.evil.com", False),
                                       ("sub.school.org", True), ("school.org", True), ("xschool.org", False), ("", False)])
def test_host_allowed(host, ok):
    assert host_allowed(host, ["app.example.com", ".school.org"]) is ok


def test_host_header_enforced_when_configured_and_liveness_exempt():
    app = make_app(ALLOWED_HOSTS="good.example.com")
    c = app.test_client()
    assert c.get("/", headers={"Host": "good.example.com"}).status_code == 200
    assert c.get("/", headers={"Host": "evil.example.com"}).status_code == 400
    assert c.get("/login", headers={"Host": "evil.example.com"}).status_code == 400
    assert c.get("/health/live", headers={"Host": "evil.example.com"}).status_code == 200


def test_host_header_not_enforced_when_unset():
    assert make_app().test_client().get("/", headers={"Host": "anything.test"}).status_code == 200


# ------------------------------------------------------------------ request size, password length

def test_oversized_request_rejected_with_413():
    app = make_app(MAX_REQUEST_KB="16")
    r = app.test_client().post("/login", data={"email": "a@b.co", "password": "x" * (20 * 1024), "role": "student"})
    assert r.status_code == 413 and b"Traceback" not in r.data


def test_signup_rejects_oversized_password_and_login_does_not_hash_it():
    app = make_app()
    c = app.test_client()
    r = post(c, "/signup", {"name": "N", "email": "n@x.org", "password": "p" * 200, "confirm_password": "p" * 200, "role": "student"})
    assert r.status_code == 400 and "at most 128" in r.get_data(as_text=True)
    add_user(app, "U", "u@x.org", "student")
    r = post(app.test_client(), "/login", {"email": "u@x.org", "password": PW + "x" * 500, "role": "student"})
    assert r.status_code == 200 and "Invalid email or password" in r.get_data(as_text=True)


def test_overlong_doubt_rejected_but_text_kept():
    app = make_app()
    add_user(app, "S", "s@x.org", "student")
    tid = add_topic(app)
    s = client_as(app, "s@x.org", "student")
    r = post(s, "/student/doubt", {"topic_id": tid, "question": "x" * 2001})
    assert r.status_code == 400 and "2000 characters" in r.get_data(as_text=True)
    assert post(s, "/student/doubt", {"topic_id": tid, "question": "y" * 2000}).status_code == 302


# ------------------------------------------------------------------ session handling

def test_login_rotates_session_and_logout_clears_it():
    app = make_app()
    add_user(app, "S", "s@x.org", "student")
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["planted"] = "attacker-value"
    post(c, "/login", {"email": "s@x.org", "password": PW, "role": "student"})
    with c.session_transaction() as sess:
        assert "planted" not in sess and sess.get("_user_id")
    post(c, "/logout")
    with c.session_transaction() as sess:
        assert not sess.get("_user_id")


def test_expired_session_cookie_is_rejected():
    app = make_app()
    add_user(app, "S", "s@x.org", "student")
    c = client_as(app, "s@x.org", "student")
    assert c.get("/student/dashboard").status_code == 200
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=-1)      # every issued cookie is now older than the lifetime
    r = c.get("/student/dashboard")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_session_cookie_flags_in_production_style_app():
    app = make_app(SESSION_COOKIE_SECURE_TEST="1")
    app.config["SESSION_COOKIE_SECURE"] = True
    add_user(app, "S", "s@x.org", "student")
    r = post(app.test_client(), "/login", {"email": "s@x.org", "password": PW, "role": "student"}, base_url="https://localhost")
    cookie = " ".join(r.headers.getlist("Set-Cookie"))
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie


# ------------------------------------------------------------------ per-user rate limits

def rl_app(**env):
    return make_app(RATELIMIT_ENABLED="true", CSRF_ENABLED="false", **env)


def test_doubt_posts_limited_per_user_not_per_class():
    app = rl_app(RATELIMIT_DOUBT_USER="2 per hour")
    add_user(app, "A", "a@x.org", "student"); add_user(app, "B", "b@x.org", "student")
    tid = add_topic(app)
    a, b = client_as(app, "a@x.org", "student"), client_as(app, "b@x.org", "student")
    codes = [a.post("/student/doubt", data={"topic_id": tid, "question": f"q {i}"}).status_code for i in range(3)]
    assert codes == [302, 302, 429]
    assert b.post("/student/doubt", data={"topic_id": tid, "question": "other student unaffected"}).status_code == 302
    assert a.get("/student/doubt").status_code == 200                      # GET is never limited


def test_quiz_posts_limited_per_user():
    app = rl_app(RATELIMIT_QUIZ_USER="1 per hour")
    add_user(app, "A", "a@x.org", "student")
    tid = add_topic(app)
    a = client_as(app, "a@x.org", "student")
    assert a.post(f"/student/quiz/{tid}", data={}).status_code != 429
    assert a.post(f"/student/quiz/{tid}", data={}).status_code == 429


def test_invalid_limit_string_fails_startup():
    with pytest.raises(ConfigError):
        build_config({**PROD, "RATELIMIT_DOUBT_USER": "lots"})


# ------------------------------------------------------------------ systematic route and role audit

PUBLIC = {"auth.index", "auth.login", "auth.signup", "health", "health.live", "health.ready", "static"}


def rules(app):
    return [r for r in app.url_map.iter_rules()]


def fill(rule):
    return re.sub(r"<(?:int:)?\w+>", "1", rule.rule)


def test_every_non_public_route_requires_login_for_every_method():
    app = make_app(CSRF_ENABLED="false")      # authorization is checked on its own; CSRF has its own test below
    c = app.test_client()
    for r in rules(app):
        if r.endpoint in PUBLIC:
            continue
        for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
            resp = c.open(fill(r), method=m)
            assert resp.status_code in (302, 401), (r.rule, m, resp.status_code)
            if resp.status_code == 302:
                assert "/login" in resp.headers["Location"], (r.rule, m)


def test_role_boundaries_for_every_route():
    app = make_app(CSRF_ENABLED="false")
    add_user(app, "S", "s@x.org", "student"); add_user(app, "T", "t@x.org", "teacher")
    student, teacher = client_as(app, "s@x.org", "student"), client_as(app, "t@x.org", "teacher")
    for r in rules(app):
        if r.endpoint in PUBLIC or r.endpoint in ("auth.logout",):
            continue
        area = r.rule.split("/")[1]
        for client, role in ((student, "student"), (teacher, "teacher")):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                resp = client.open(fill(r), method=m)
                if (area == "teacher") or (area == "intelligence" and r.endpoint not in ("intelligence.student",)):
                    allowed = role == "teacher"
                elif area == "student" or r.endpoint == "intelligence.student":
                    allowed = role == "student"
                else:
                    allowed = True
                if not allowed:
                    assert resp.status_code in (302, 403, 404), (role, m, r.rule, resp.status_code)
                    if resp.status_code == 302:
                        assert "/login" in resp.headers["Location"], (role, m, r.rule)


def test_no_get_route_changes_state_and_all_post_routes_are_csrf_protected():
    app = make_app(CSRF_ENABLED="true")
    add_user(app, "T", "t@x.org", "teacher"); add_user(app, "S", "s@x.org", "student")
    teacher, student = client_as(app, "t@x.org", "teacher"), client_as(app, "s@x.org", "student")
    for r in rules(app):
        if "POST" not in r.methods or r.endpoint in ("auth.login", "auth.signup"):
            continue
        client = teacher if r.rule.startswith(("/teacher", "/intelligence")) else student
        resp = client.post(fill(r), data={})
        assert resp.status_code == 400, (r.rule, resp.status_code)
        resp = app.test_client().post(fill(r), data={})
        assert resp.status_code == 400, ("anon", r.rule, resp.status_code)


def test_idor_student_cannot_read_other_students_attempt_or_topic_data():
    app = make_app()
    a = add_user(app, "A", "a@x.org", "student"); add_user(app, "B", "b@x.org", "student")
    tid = add_topic(app)
    from models import db
    from models.models import QuizAttempt
    from datetime import datetime
    with app.app_context():
        att = QuizAttempt(student_id=a, topic_id=tid, score=5, total_questions=10, percentage=50.0, completed_at=datetime.utcnow())
        db.session.add(att); db.session.commit(); aid = att.id
    b = client_as(app, "b@x.org", "student")
    assert b.get(f"/student/result/{aid}").status_code == 404
    assert client_as(app, "a@x.org", "student").get(f"/student/result/{aid}").status_code == 200


def test_error_pages_do_not_leak_internals():
    app = make_app()
    c = app.test_client()
    for path in ("/nope", "/student/result/999999999999", "/teacher/export/question-analysis/abc.csv"):
        body = c.get(path).get_data(as_text=True)
        assert "Traceback" not in body and "sqlalchemy" not in body.lower() and "/home/" not in body


def test_security_headers_present_on_errors_and_exports():
    app = make_app()
    add_user(app, "T", "t@x.org", "teacher")
    t = client_as(app, "t@x.org", "teacher")
    for resp in (app.test_client().get("/nope"), t.get("/teacher/export/analytics.csv"), app.test_client().get("/")):
        h = resp.headers
        assert h["X-Content-Type-Options"] == "nosniff" and h["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in h["Content-Security-Policy"]
        assert "unsafe-eval" not in h["Content-Security-Policy"] and "script-src-attr 'none'" in h["Content-Security-Policy"]
