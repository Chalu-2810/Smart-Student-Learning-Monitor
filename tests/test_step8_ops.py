"""Phase 2 / Step 8: small-group privacy, liveness/readiness, logging redaction, Gunicorn configuration."""
import hashlib
import io
import json
import logging
import os
import re
import runpy
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import flask_migrate
import pytest
import sqlalchemy as sa

import services.intelligence as intel
from app import create_app
from config import ConfigError, build_config
from models import db
from models.models import Doubt, QuizAttempt, Topic, User
from services.intelligence import merge_small_groups
from services.logging_config import REDACTED, Redactor, configure_logging
from tests.test_data_migration import pg, pg_template  # noqa: F401  (disposable PostgreSQL fixtures)
from tests.test_security import PW, add_topic, add_user, client_as, make_app

ROOT = Path(__file__).resolve().parent.parent
STRONG = secrets.token_urlsafe(48)  # development with a PostgreSQL URL demands a production-grade secret


# ================================================================== A. small-group privacy

def test_threshold_defaults_to_five_and_is_configurable_and_validated():
    base = {"APP_ENV": "development", "DATABASE_URL": "sqlite:///:memory:"}
    assert build_config(base)["MIN_COHORT_SIZE"] == 5
    assert build_config({**base, "MIN_COHORT_SIZE": "8"})["MIN_COHORT_SIZE"] == 8
    for bad in ("1", "0", "-3", "abc", "1001", "5.5"):
        with pytest.raises(ConfigError):
            build_config({**base, "MIN_COHORT_SIZE": bad})


def fake_predictions(monkeypatch, levels, signals=None):
    """levels: list of risk levels, assigned to students in id order; signals: label lists per student."""
    def fake(student_id):
        i = student_id - 1
        labels = (signals[i] if signals else [])
        return {"student_id": student_id, "risk_level": levels[i], "risk_probability": .5, "features": {"avg_score": 1},
                "explanations": [{"label": l} for l in labels], "recommendations": [], "model": "fake"}
    monkeypatch.setattr(intel, "predict_student_risk", fake)


def cohort(n, *, topics=True):
    """An app with exactly n students (ids 1..n) and one teacher (id n+1)."""
    app = make_app()
    with app.app_context():
        for i in range(n):
            u = User(id=i + 1, name=f"Student Number{i}", email=f"stu{i}@private.example", role="student")
            u.set_password(PW)
            db.session.add(u)
        db.session.commit()
    add_user(app, "Terry", "terry@school.org", "teacher")
    return app, client_as(app, "terry@school.org", "teacher")


SUPPRESSED = {"suppressed": True, "min_cohort_size": 5, "student_count": None, "high_risk_count": None,
              "risk_groups": [], "signals": []}


@pytest.mark.parametrize("n", [0, 1, 4])
def test_cohorts_below_the_threshold_expose_nothing(n, monkeypatch):
    app, t = cohort(n)
    fake_predictions(monkeypatch, ["High"] * max(n, 1), [["Low quiz scores"]] * max(n, 1))
    d = t.get("/intelligence/api/at-risk").get_json()
    assert {k: d[k] for k in SUPPRESSED} == SUPPRESSED
    ml = t.get("/intelligence/api/ml-insights").get_json()
    assert ml["suppressed"] is True and ml["student_count"] is None and ml["risk_groups"] == [] and ml["signals"] == []
    dq = t.get("/intelligence/api/data-quality").get_json()
    assert dq["students"] is None and dq["attempts"] is None and dq["doubts"] is None
    assert t.get("/intelligence/api/doubts").get_json() == []
    assert all(r["attempts"] is None and r["average_score"] is None for r in t.get("/intelligence/api/topics").get_json())


def test_responses_for_0_1_and_4_students_are_identical_so_the_size_cannot_be_inferred(monkeypatch):
    seen = []
    for n in (0, 1, 4):
        app, t = cohort(n)
        fake_predictions(monkeypatch, ["High"] * 5, [["Low quiz scores"]] * 5)
        seen.append([t.get(p).get_json() for p in ("/intelligence/api/at-risk", "/intelligence/api/ml-insights",
                                                   "/intelligence/api/data-quality", "/intelligence/api/doubts")])
    assert seen[0] == seen[1] == seen[2]


@pytest.mark.parametrize("n", [0, 1, 4])
def test_suppressed_json_contains_no_numbers_except_the_public_threshold(n, monkeypatch):
    app, t = cohort(n)
    fake_predictions(monkeypatch, ["High"] * 5)
    for path in ("/intelligence/api/at-risk", "/intelligence/api/ml-insights"):
        text = t.get(path).get_data(as_text=True)
        nums = re.findall(r"\d+", re.sub(r"fewer than \d+ students|with fewer than \d+ students", "", text))
        assert set(nums) <= {"5"}, (path, nums)  # 5 = min_cohort_size


@pytest.mark.parametrize("n", [0, 1, 4])
def test_dashboard_page_hides_everything_for_small_cohorts(n, monkeypatch):
    app, t = cohort(n)
    html = t.get("/intelligence/teacher").get_data(as_text=True)
    assert "Not enough students yet" in html and "Class risk screening" in html
    assert "Withheld" in html and f'<div class="kpi-value num">{n}</div>' not in html
    assert "<th>Risk level</th>" not in html and "Common warning signals" not in html
    assert "Number" not in html and "private.example" not in html


def test_exactly_five_students_are_shown_but_merged_when_a_group_is_small(monkeypatch):
    app, t = cohort(5)
    fake_predictions(monkeypatch, ["High", "Medium", "Medium", "Low", "Low"],
                     [["Low quiz scores"]] * 5)
    d = t.get("/intelligence/api/at-risk").get_json()
    assert d["suppressed"] is False and d["student_count"] == 5
    assert d["risk_groups"] == [{"label": "High + Medium + Low", "levels": ["High", "Medium", "Low"], "count": 5}]
    assert d["high_risk_count"] is None                       # High (1) is hidden, not derivable
    assert d["signals"] == [{"label": "Low quiz scores", "count": 5}]


def test_more_than_five_students_show_large_groups_and_hide_small_ones(monkeypatch):
    app, t = cohort(12)
    levels = ["High"] * 5 + ["Medium"] * 4 + ["Low"] * 3
    sig = [["Low quiz scores"]] * 7 + [["Many open doubts"]] * 3 + [[]] * 2
    fake_predictions(monkeypatch, levels, sig)
    d = t.get("/intelligence/api/at-risk").get_json()
    assert d["student_count"] == 12 and d["high_risk_count"] == 5
    assert d["risk_groups"] == [{"label": "High", "levels": ["High"], "count": 5},
                                {"label": "Medium + Low", "levels": ["Medium", "Low"], "count": 7}]
    assert d["signals"] == [{"label": "Low quiz scores", "count": 7}]     # 3 students: omitted entirely
    html = t.get("/intelligence/teacher").get_data(as_text=True)
    assert 'Medium + Low</th><td data-label="Students" class="num">7</td>' in html and "Low quiz scores<strong class=\"num\">7 students" in html
    assert "Many open doubts" not in html


def test_all_groups_large_enough_are_shown_individually(monkeypatch):
    app, t = cohort(18)
    fake_predictions(monkeypatch, ["High"] * 6 + ["Medium"] * 6 + ["Low"] * 6)
    d = t.get("/intelligence/api/at-risk").get_json()
    assert [(g["label"], g["count"]) for g in d["risk_groups"]] == [("High", 6), ("Medium", 6), ("Low", 6)]
    assert d["high_risk_count"] == 6


def test_threshold_is_configurable_per_app(monkeypatch):
    app = make_app(MIN_COHORT_SIZE="3")
    with app.app_context():
        for i in range(3):
            db.session.add(User(id=i + 1, name="s", email=f"s{i}@x.org", role="student", password_hash="x"))
        db.session.commit()
    add_user(app, "T", "t@school.org", "teacher")
    fake_predictions(monkeypatch, ["High", "Medium", "Low"])
    d = client_as(app, "t@school.org", "teacher").get("/intelligence/api/at-risk").get_json()
    assert d["min_cohort_size"] == 3 and d["suppressed"] is False and d["student_count"] == 3
    # an empty or tiny level never stands alone, not even an "all High" class showing zeros for the rest
    assert d["risk_groups"] == [{"label": "High + Medium + Low", "levels": ["High", "Medium", "Low"], "count": 3}]


@pytest.mark.parametrize("minimum", [2, 3, 5, 10])
def test_merge_invariant_no_displayed_number_is_below_the_minimum_and_totals_are_preserved(minimum):
    """Exhaustive check: for every possible (High, Medium, Low) split of up to 40 students."""
    for total in range(minimum, 41):
        for h in range(total + 1):
            for m in range(total - h + 1):
                l = total - h - m
                groups = merge_small_groups({"High": h, "Medium": m, "Low": l}, minimum)
                assert sum(g["count"] for g in groups) == total
                assert all(g["count"] >= minimum for g in groups), (h, m, l, groups)
                levels = [x for g in groups for x in g["levels"]]
                assert levels == ["High", "Medium", "Low"]                       # every level in exactly one group
                for g in groups:                                                  # a merged group's parts are unknown
                    if len(g["levels"]) == 1:
                        assert g["count"] == {"High": h, "Medium": m, "Low": l}[g["levels"][0]]


def test_no_single_hidden_cell_can_be_derived_by_subtraction():
    # 10 students: High 1, Medium 4, Low 5. If High were hidden but Medium and Low shown, High = 10 - 9.
    groups = merge_small_groups({"High": 1, "Medium": 4, "Low": 5}, 5)
    assert groups == [{"levels": ["High", "Medium"], "count": 5, "label": "High + Medium"},
                      {"levels": ["Low"], "count": 5, "label": "Low"}]


def test_signals_below_threshold_are_omitted_without_any_marker_of_their_existence(monkeypatch):
    app, t = cohort(6)
    fake_predictions(monkeypatch, ["Low"] * 6, [["A signal"], ["A signal"], ["A signal"], ["A signal"], ["A signal"], ["Rare signal"]])
    d = t.get("/intelligence/api/at-risk").get_json()
    assert d["signals"] == [{"label": "A signal", "count": 5}]
    assert "Rare" not in json.dumps(d)
    # the notice is static text and identical whether or not anything was hidden
    app2, t2 = cohort(6)
    fake_predictions(monkeypatch, ["Low"] * 6, [["A signal"]] * 6)
    assert t2.get("/intelligence/api/at-risk").get_json()["notice"] == d["notice"]


def test_topic_and_doubt_statistics_need_enough_distinct_students(monkeypatch):
    app, t = cohort(6)
    tid = add_topic(app, questions=0)
    with app.app_context():
        for sid in (1, 2):   # 2 students attempt the topic: below the threshold
            db.session.add(QuizAttempt(student_id=sid, topic_id=tid, score=1, total_questions=1, percentage=100.0))
        for sid in range(1, 6):  # 5 distinct students ask a Concept doubt
            db.session.add(Doubt(student_id=sid, topic_id=tid, question="q", category="Concept", difficulty="Easy", status="New"))
        for sid in (1, 1, 2):    # only 2 distinct students with Exam doubts, 3 rows
            db.session.add(Doubt(student_id=sid, topic_id=tid, question="q", category="Exam", difficulty="Easy", status="New"))
        db.session.commit()
    topics = t.get("/intelligence/api/topics").get_json()
    assert topics == [{"topic": "Algebra", "attempts": None, "average_score": None}]
    assert t.get("/intelligence/api/doubts").get_json() == [{"category": "Concept", "count": 5}]
    with app.app_context():
        for sid in (3, 4, 5):
            db.session.add(QuizAttempt(student_id=sid, topic_id=tid, score=0, total_questions=1, percentage=50.0))
        db.session.commit()
    assert t.get("/intelligence/api/topics").get_json() == [{"topic": "Algebra", "attempts": 5, "average_score": 70.0}]


@pytest.mark.parametrize("n", [0, 1, 4, 5, 6, 20])
def test_no_identifying_fields_at_any_cohort_size(n, monkeypatch):
    app, t = cohort(n)
    for path in ("/intelligence/api/at-risk", "/intelligence/api/ml-insights", "/intelligence/api/topics",
                 "/intelligence/api/doubts", "/intelligence/api/data-quality", "/intelligence/teacher"):
        body = t.get(path).get_data(as_text=True)
        assert "Number" not in body and "private.example" not in body, path
        if path.startswith("/intelligence/api"):
            keys = set()
            def walk(o):
                if isinstance(o, dict):
                    for k, v in o.items():
                        keys.add(k); walk(v)
                elif isinstance(o, list):
                    [walk(v) for v in o]
            walk(json.loads(body))
            assert not keys & {"name", "email", "student_id", "id", "features", "user_id"}, (path, keys)


# ================================================================== B. liveness / readiness

def sqlite_app(tmp_path, *, migrate="head", **env):
    path = tmp_path / "health.db"
    sqlite3.connect(path).close()  # an existing, empty database file
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": f"sqlite:///{path}", **env})
    with app.app_context():
        if migrate == "head":
            flask_migrate.upgrade(directory=str(ROOT / "migrations"))
        elif migrate == "0001":
            flask_migrate.upgrade(directory=str(ROOT / "migrations"), revision="0001")
        elif migrate == "create_all":
            db.create_all()
    return app, path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tables(path):
    con = sqlite3.connect(path)
    try:
        return sorted(r[0] for r in con.execute("select name from sqlite_master"))
    finally:
        con.close()


def test_liveness_is_ok_and_needs_no_database(tmp_path):
    app = create_app({"APP_ENV": "development", "SECRET_KEY": STRONG, "DATABASE_URL": "postgresql://u:s3cr3t@127.0.0.1:1/nodb"})
    r = app.test_client().get("/health/live")
    assert r.status_code == 200 and r.get_json() == {"status": "alive"} and r.headers["Cache-Control"] == "no-store"


def test_liveness_executes_no_sql(tmp_path):
    app, path = sqlite_app(tmp_path)
    statements = []
    with app.app_context():
        sa.event.listen(db.engine, "before_cursor_execute", lambda c, cur, st, *a: statements.append(st))
    assert app.test_client().get("/health/live").status_code == 200
    assert statements == []


def test_readiness_is_ok_for_a_migrated_database(tmp_path):
    app, path = sqlite_app(tmp_path)
    r = app.test_client().get("/health/ready")
    assert r.status_code == 200 and r.get_json() == {"status": "ready", "database": "ok", "migrations": "current"}
    assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Content-Type-Options"] == "nosniff"


def test_readiness_reports_migrations_behind(tmp_path):
    app, path = sqlite_app(tmp_path, migrate="0001")
    r = app.test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json() == {"status": "not_ready", "database": "ok", "migrations": "mismatch"}


def test_readiness_reports_an_unstamped_database(tmp_path):
    app, path = sqlite_app(tmp_path, migrate="create_all")
    r = app.test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["migrations"] == "unstamped"


def test_readiness_reports_an_unknown_revision(tmp_path):
    app, path = sqlite_app(tmp_path)
    con = sqlite3.connect(path); con.execute("update alembic_version set version_num='deadbeef'"); con.commit(); con.close()
    r = app.test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["migrations"] == "mismatch"
    assert "deadbeef" not in r.get_data(as_text=True)


def test_readiness_unavailable_database_is_503_without_leaking_anything(caplog):
    app = create_app({"APP_ENV": "development", "SECRET_KEY": STRONG,
                      "DATABASE_URL": "postgresql://appuser:s3cr3t-PW-marker@127.0.0.1:1/nodb"})
    with caplog.at_level(logging.INFO):
        r = app.test_client().get("/health/ready")
    body = r.get_data(as_text=True)
    assert r.status_code == 503 and r.get_json() == {"status": "not_ready", "database": "unavailable", "migrations": "unknown"}
    for secret in ("s3cr3t-PW-marker", "appuser", "127.0.0.1", "nodb", "postgresql", "Traceback", "psycopg"):
        assert secret not in body
    assert "OperationalError" in caplog.text and "s3cr3t-PW-marker" not in caplog.text


def test_readiness_revision_read_failure_is_503_and_generic(tmp_path, monkeypatch):
    app, path = sqlite_app(tmp_path)
    import services.health as health

    def boom(*a, **k):
        raise RuntimeError("secret internal detail /srv/x")
    monkeypatch.setattr(health.MigrationContext, "configure", boom)
    r = app.test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["migrations"] == "unknown"
    assert "secret internal" not in r.get_data(as_text=True)


@pytest.mark.parametrize("state", ["head", "0001", "create_all", None])
def test_health_checks_never_create_tables_or_modify_data(tmp_path, state):
    app, path = sqlite_app(tmp_path, migrate=state)
    before_tables, before_hash = tables(path), sha(path)
    c = app.test_client()
    for _ in range(3):
        c.get("/health"); c.get("/health/live"); c.get("/health/ready")
    assert tables(path) == before_tables and sha(path) == before_hash
    if state is None:
        assert before_tables == []                       # an empty database stays empty


def test_health_checks_do_not_run_migrations_or_seed(tmp_path):
    app, path = sqlite_app(tmp_path, migrate="0001")
    app.test_client().get("/health/ready")
    con = sqlite3.connect(path)
    assert con.execute("select version_num from alembic_version").fetchone()[0] == "0001"
    assert con.execute("select count(*) from users").fetchone()[0] == 0
    con.close()


def test_legacy_health_endpoint_is_unchanged(tmp_path):
    app, path = sqlite_app(tmp_path)
    assert app.test_client().get("/health").get_json() == {"status": "ok", "database": "connected"}


def test_health_endpoints_are_public_and_not_rate_limited_or_csrf_gated(tmp_path):
    app, path = sqlite_app(tmp_path, RATELIMIT_ENABLED="true", CSRF_ENABLED="true")
    c = app.test_client()
    assert all(c.get("/health/live").status_code == 200 for _ in range(60))
    assert all(c.get("/health/ready").status_code == 200 for _ in range(20))


def test_health_endpoints_accept_only_get(tmp_path):
    app, path = sqlite_app(tmp_path, CSRF_ENABLED="false")
    for p in ("/health/live", "/health/ready"):
        assert app.test_client().post(p).status_code == 405


# --- real PostgreSQL (disposable server only)

def pg_app(url):
    return create_app({"APP_ENV": "development", "SECRET_KEY": STRONG, "DATABASE_URL": url})


def test_postgres_readiness_healthy_and_read_only(pg):
    url, engine = pg
    app = pg_app(url)
    with engine.connect() as c:
        before = (c.execute(sa.text("select version_num from alembic_version")).scalar(),
                  c.execute(sa.text("select last_value, is_called from topics_id_seq")).one())
    r = app.test_client().get("/health/ready")
    assert r.status_code == 200 and r.get_json()["migrations"] == "current"
    with engine.connect() as c:
        assert (c.execute(sa.text("select version_num from alembic_version")).scalar(),
                c.execute(sa.text("select last_value, is_called from topics_id_seq")).one()) == before
        assert c.execute(sa.text("select count(*) from users")).scalar() == 0


def test_postgres_readiness_detects_old_revision(pg):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("update alembic_version set version_num='0001'"))
    r = pg_app(url).test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["migrations"] == "mismatch"
    with engine.connect() as c:
        assert c.execute(sa.text("select version_num from alembic_version")).scalar() == "0001"  # not auto-upgraded


def test_postgres_readiness_unavailable_database(pg):
    url, engine = pg
    missing = url.rsplit("/", 1)[0] + "/does_not_exist_" + uuid.uuid4().hex[:6]
    r = pg_app(missing).test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["database"] == "unavailable"
    assert "does_not_exist" not in r.get_data(as_text=True)


def test_postgres_readiness_on_an_empty_database_creates_nothing(pg):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("drop schema public cascade")); c.execute(sa.text("create schema public"))
    r = pg_app(url).test_client().get("/health/ready")
    assert r.status_code == 503 and r.get_json()["migrations"] == "unstamped"
    assert sa.inspect(engine).get_table_names() == []


# ================================================================== C. logging and redaction

SECRET = "Sup3r-Secret-Key-Value-1234567890"


@pytest.mark.parametrize("raw", [
    "connect to postgresql://appuser:hunter2pass@db.example.com:5432/app?sslmode=require failed",
    "password=hunter2pass", "password: hunter2pass", '{"password": "hunter2pass"}', "{'password': 'hunter2pass'}",
    "new_password=hunter2pass&confirm_password=hunter2pass", "csrf_token=IjEyMzQ1Njc4OSI.abc.def", "X-CSRFToken: tok123456789",
    "Cookie: session=eyJhbGciOi.abc.def; other=1", "Set-Cookie: session=eyJhbGciOi.abc.def; HttpOnly",
    "Authorization: Bearer abcdefghijklmnop12345", "SECRET_KEY=hunter2pass", "api_key = 'hunter2pass'",
    "DATABASE_URL=postgresql://u:hunter2pass@h/d",
])
def test_redactor_removes_secrets_from_common_shapes(raw):
    out = Redactor()(raw)
    assert "hunter2pass" not in out and "IjEyMzQ1" not in out and "tok123456789" not in out
    assert "eyJhbGciOi" not in out and "abcdefghijklmnop12345" not in out and REDACTED in out


def test_redactor_removes_emails_and_exact_secret_values_anywhere():
    r = Redactor(["exact-db-password-9", SECRET])
    out = r(f"user kid.name@school.example failed; blob=xx{SECRET}yy and exact-db-password-9")
    assert "kid.name@school.example" not in out and "[email]" in out and SECRET not in out and "exact-db-password-9" not in out


def test_redactor_keeps_useful_diagnostics():
    assert Redactor()("Unhandled exception in /student/quiz/7: ValueError: bad value") == \
        "Unhandled exception in /student/quiz/7: ValueError: bad value"


def logged_app(stream, **env):
    app = create_app({"APP_ENV": "testing", "SECRET_KEY": SECRET, "DATABASE_URL": "sqlite:///:memory:",
                      "LOG_FORMAT": "json", "CSRF_ENABLED": "true", **env})
    configure_logging(app, stream)
    with app.app_context():
        db.create_all()

    @app.get("/boom")
    def boom():
        raise RuntimeError(f"db failed postgresql://u:dbpass-123456@h/d SECRET_KEY={SECRET} for kid@school.example")
    return app


def lines(stream):
    return [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]


def test_json_log_lines_are_structured(tmp_path):
    stream = io.StringIO()
    app = logged_app(stream)
    logging.getLogger("smart.test").warning("hello %s", "world")
    rec = [l for l in lines(stream) if l["logger"] == "smart.test"][0]
    assert rec["level"] == "WARNING" and rec["message"] == "hello world" and rec["time"].endswith("+00:00")


def test_unexpected_error_is_logged_with_context_but_the_user_sees_a_generic_page():
    stream = io.StringIO()
    app = logged_app(stream)
    r = app.test_client().get("/boom?token=querysecret&email=kid@school.example")
    body = r.get_data(as_text=True)
    assert r.status_code == 500 and "Something went wrong" in body
    for leak in ("RuntimeError", "Traceback", "dbpass", SECRET, "kid@school.example", "querysecret", "postgresql"):
        assert leak not in body
    rid = r.headers["X-Request-ID"]
    assert f"Reference: {rid}" in body
    recs = [l for l in lines(stream) if "exception" in l]
    assert recs, stream.getvalue()
    rec = recs[-1]
    assert rec["request_id"] == rid and rec["path"] == "/boom" and rec["method"] == "GET" and rec["endpoint"] == "boom"
    assert "RuntimeError" in rec["exception"] and "Traceback" in rec["exception"] and "in boom" in rec["exception"]
    raw = stream.getvalue()
    for secret in ("dbpass-123456", SECRET, "kid@school.example", "querysecret"):
        assert secret not in raw, secret


def test_passwords_and_csrf_tokens_in_request_bodies_never_reach_the_logs():
    stream = io.StringIO()
    app = logged_app(stream, RATELIMIT_ENABLED="true", RATELIMIT_LOGIN_IP="1 per minute")
    c = app.test_client()
    c.post("/login", data={"email": "kid@school.example", "password": "Hunter2-Body-Pass", "role": "student"})   # CSRF rejected
    c.post("/login", data={"email": "kid@school.example", "password": "Hunter2-Body-Pass", "csrf_token": "forged-token-value-123"})
    c.post("/login", data={"email": "kid@school.example", "password": "Hunter2-Body-Pass", "csrf_token": "forged-token-value-123"})
    raw = stream.getvalue()
    assert raw  # something was logged (CSRF / rate limit warnings)
    for leak in ("Hunter2-Body-Pass", "forged-token-value-123", "kid@school.example"):
        assert leak not in raw


def test_session_cookie_and_secret_key_never_appear_in_logs():
    stream = io.StringIO()
    app = logged_app(stream)
    add_user(app, "Terry", "terry@school.org", "teacher")
    c = client_as(app, "terry@school.org", "teacher")
    cookie = c.get_cookie("session").value
    c.get("/boom")
    logging.getLogger("x").error("config check SECRET_KEY=%s cookie=%s", SECRET, cookie)
    raw = stream.getvalue()
    assert SECRET not in raw and cookie not in raw and "terry@school.org" not in raw


def test_database_password_from_the_configured_url_is_redacted_everywhere():
    stream = io.StringIO()
    app = create_app({"APP_ENV": "development", "SECRET_KEY": STRONG, "LOG_FORMAT": "json",
                      "DATABASE_URL": "postgresql://appuser:Zx9-db-password@127.0.0.1:1/nodb"})
    configure_logging(app, stream)
    logging.getLogger("lib").error("driver said: authentication failed for Zx9-db-password (user appuser)")
    raw = stream.getvalue()
    assert "Zx9-db-password" not in raw and "appuser" not in raw


def test_text_format_and_log_level_options():
    stream = io.StringIO()
    app = create_app({"APP_ENV": "testing", "SECRET_KEY": SECRET, "DATABASE_URL": "sqlite:///:memory:", "LOG_FORMAT": "text",
                      "LOG_LEVEL": "warning"})
    configure_logging(app, stream)
    logging.getLogger("t").info("quiet")
    logging.getLogger("t").warning("password=abc12345 and kid@school.example")
    out = stream.getvalue()
    assert "quiet" not in out and "WARNING t:" in out and "abc12345" not in out and "kid@school.example" not in out
    assert not out.lstrip().startswith("{")


def test_logging_defaults_and_validation():
    base = {"DATABASE_URL": "sqlite:///:memory:"}
    assert build_config({**base, "APP_ENV": "development"})["LOG_FORMAT"] == "text"
    assert build_config({**base, "APP_ENV": "development"})["LOG_LEVEL"] == "INFO"
    for bad in ({"LOG_LEVEL": "LOUD"}, {"LOG_FORMAT": "xml"}):
        with pytest.raises(ConfigError):
            build_config({**base, "APP_ENV": "development", **bad})
    prod = {"APP_ENV": "production", "SECRET_KEY": "Zq8!vLw3-Rt7pXn2_Jk5mBd9-Hc4yGf6Ue1sAo0", "TRUSTED_PROXY_COUNT": "1",
            "DATABASE_URL": "postgresql://u:p@db.example.com/x?sslmode=require"}
    assert build_config(prod)["LOG_FORMAT"] == "json"


def test_configure_logging_is_idempotent():
    for _ in range(3):
        create_app({"APP_ENV": "testing", "SECRET_KEY": SECRET, "DATABASE_URL": "sqlite:///:memory:"})
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_smart_student_handler", False)]
    assert len(ours) == 1


def test_routes_never_log_request_data():
    for f in (ROOT / "routes").glob("*.py"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"\b(logger|logging|log)\.\w+\(", line):
                assert "request." not in line and "password" not in line.lower(), (f.name, n, line)


def test_error_pages_stay_generic_for_integrity_and_404():
    stream = io.StringIO()
    app = logged_app(stream)
    r = app.test_client().get("/nope")
    assert r.status_code == 404 and "Traceback" not in r.get_data(as_text=True)


# ================================================================== D. Gunicorn

def load_conf(monkeypatch, **env):
    for k in ("PORT", "HOST", "GUNICORN_WORKERS", "GUNICORN_THREADS", "GUNICORN_TIMEOUT", "LOG_LEVEL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return runpy.run_path(str(ROOT / "gunicorn.conf.py"))


def test_procfile_uses_gunicorn_with_the_config_file_and_the_app_object():
    text = (ROOT / "Procfile").read_text().strip()
    assert text == "web: gunicorn --config gunicorn.conf.py app:app"
    for forbidden in ("flask run", "--reload", "debug", "train", "seed", "python app.py", "--workers"):
        assert forbidden not in text


def test_gunicorn_defaults_are_one_worker_with_threads_and_sane_timeouts(monkeypatch):
    c = load_conf(monkeypatch)
    assert c["workers"] == 1 and c["worker_class"] == "gthread" and c["threads"] == 4
    assert c["bind"] == "0.0.0.0:8000" and c["timeout"] == 60 and c["graceful_timeout"] == 30 and c["keepalive"] == 5
    assert c["preload_app"] is False and c["reload"] is False
    assert c["errorlog"] == "-" and c["accesslog"] == "-"
    assert "%(q)s" not in c["access_log_format"] and "%(r)s" not in c["access_log_format"]   # no query string
    assert "forwarded_allow_ips" not in c and "proxy_allow_ips" not in c     # proxy trust is NOT assumed


def test_gunicorn_binds_to_the_platform_port(monkeypatch):
    assert load_conf(monkeypatch, PORT="10000")["bind"] == "0.0.0.0:10000"
    assert load_conf(monkeypatch, PORT="9000", HOST="127.0.0.1")["bind"] == "127.0.0.1:9000"


@pytest.mark.parametrize("env", [{"PORT": "abc"}, {"PORT": "0"}, {"PORT": "70000"}, {"GUNICORN_WORKERS": "0"},
                                 {"GUNICORN_WORKERS": "many"}, {"GUNICORN_THREADS": "0"}, {"GUNICORN_TIMEOUT": "1"},
                                 {"GUNICORN_TIMEOUT": "9999"}])
def test_invalid_gunicorn_overrides_fail_loudly(monkeypatch, env):
    with pytest.raises(SystemExit):
        load_conf(monkeypatch, **env)


def test_gunicorn_overrides_within_bounds_are_honoured(monkeypatch):
    c = load_conf(monkeypatch, GUNICORN_WORKERS="2", GUNICORN_THREADS="8", GUNICORN_TIMEOUT="90")
    assert (c["workers"], c["threads"], c["timeout"]) == (2, 8, 90)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tree_hash(*dirs):
    h = hashlib.sha256()
    for d in dirs:
        for f in sorted(Path(d).rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                h.update(str(f).encode()); h.update(f.read_bytes())
    return h.hexdigest()


def test_importing_the_app_never_trains_or_writes_model_files():
    before = tree_hash(ROOT / "models_ml", ROOT / "data")
    code = ("import sys; import app; a = app.create_app(); "
            "print('trained' if 'services.ml.train_risk_model' in sys.modules or "
            "'services.ml.train_doubt_classifier' in sys.modules else 'clean')")
    env = {"PATH": os.environ["PATH"], "APP_ENV": "testing", "DATABASE_URL": "sqlite:///:memory:", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "clean", r.stderr
    assert tree_hash(ROOT / "models_ml", ROOT / "data") == before


def test_gunicorn_check_config_loads_the_application_factory(tmp_path):
    env = {"PATH": os.environ["PATH"], "APP_ENV": "development", "SECRET_KEY": "dev", "DATABASE_URL": f"sqlite:///{tmp_path}/x.db",
           "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "gunicorn", "--check-config", "--config", "gunicorn.conf.py", "app:app"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "x.db").exists() or not tables(tmp_path / "x.db")   # no tables created by loading the app


def test_gunicorn_refuses_to_boot_with_unsafe_production_configuration():
    env = {"PATH": os.environ["PATH"], "APP_ENV": "production", "SECRET_KEY": "short", "DATABASE_URL": "sqlite:///x.db",
           "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "gunicorn", "--check-config", "--config", "gunicorn.conf.py", "app:app"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    missing = subprocess.run([sys.executable, "-m", "gunicorn", "--check-config", "--config", "gunicorn.conf.py", "app:app"],
                             cwd=ROOT, env={"PATH": os.environ["PATH"]}, capture_output=True, text=True)
    assert missing.returncode != 0 and "APP_ENV" in (missing.stderr + missing.stdout)


def test_real_gunicorn_process_serves_liveness_and_readiness(tmp_path):
    db_path = tmp_path / "live.db"
    sqlite3.connect(db_path).close()
    port = free_port()
    env = {"PATH": os.environ["PATH"], "APP_ENV": "development", "SECRET_KEY": "dev", "DATABASE_URL": f"sqlite:///{db_path}",
           "PORT": str(port), "HOST": "127.0.0.1", "GUNICORN_THREADS": "2", "PYTHONDONTWRITEBYTECODE": "1", "LOG_FORMAT": "json"}
    models_before = tree_hash(ROOT / "models_ml")
    proc = subprocess.Popen([sys.executable, "-m", "gunicorn", "--config", "gunicorn.conf.py", "app:app"], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                with urllib.request.urlopen(url + "/health/live", timeout=2) as resp:
                    live = (resp.status, json.loads(resp.read()))
                break
            except Exception:
                time.sleep(0.25)
        else:
            pytest.fail("gunicorn did not start")
        assert live == (200, {"status": "alive"})
        try:
            urllib.request.urlopen(url + "/health/ready", timeout=5)
            pytest.fail("an unmigrated database must not be ready")
        except urllib.error.HTTPError as e:
            assert e.code == 503 and json.loads(e.read())["migrations"] == "unstamped"
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        out, _ = proc.communicate(timeout=20)
    assert tables(db_path) == []                      # serving requests created nothing
    assert tree_hash(ROOT / "models_ml") == models_before
    workers = re.findall(r"Booting worker", out)
    assert len(workers) == 1 and "gthread" in out     # exactly one worker, threaded
    assert "Traceback" not in out
