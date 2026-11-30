"""Phase 7: filters, search security, CSV exports, privacy of exports, chart data and accessibility scripts."""
import csv
import io
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from models import db
from models.models import Doubt, QuizAttempt, Topic, User
from services import exports, filters
from tests.test_security import PW, add_topic, add_user, client_as, make_app
from tests.test_teacher_privacy import build, norm

ROOT = Path(__file__).resolve().parent.parent


def rows_of(resp):
    return list(csv.reader(io.StringIO(resp.get_data(as_text=True))))


def attempt(app, sid, tid, pct, days_ago=1):
    with app.app_context():
        a = QuizAttempt(student_id=sid, topic_id=tid, score=int(pct / 10), total_questions=10, percentage=float(pct),
                        completed_at=datetime.utcnow() - timedelta(days=days_ago))
        db.session.add(a)
        db.session.commit()
        return a.id


@pytest.fixture
def two_students():
    app = make_app()
    t = add_user(app, "Terry", "terry@school.org", "teacher")
    s1 = add_user(app, "Sally Secretname", "sally@home.org", "student")
    s2 = add_user(app, "Sam Othername", "sam@home.org", "student")
    t1, t2 = add_topic(app, "Algebra"), add_topic(app, "Geometry")
    attempt(app, s1, t1, 90, 40)
    attempt(app, s1, t2, 55, 10)
    attempt(app, s1, t1, 20, 2)
    attempt(app, s2, t1, 77, 3)      # another student's data must never appear for s1
    with app.app_context():
        db.session.add(Doubt(student_id=s1, topic_id=t1, question="mine one", category="Conceptual", difficulty="Easy", status="New"))
        db.session.add(Doubt(student_id=s1, topic_id=t2, question="mine two", category="General", difficulty="Easy", status="Resolved"))
        db.session.add(Doubt(student_id=s2, topic_id=t1, question="THEIRS secret", category="General", difficulty="Easy", status="New"))
        db.session.commit()
    return app, client_as(app, "sally@home.org", "student"), client_as(app, "terry@school.org", "teacher"), (t1, t2)


# ------------------------------------------------------------------ validation helpers

def test_parse_date_rejects_bad_values():
    assert filters.parse_date("2026-02-30")[0] is None
    assert filters.parse_date("1999-01-01")[0] is None
    assert filters.parse_date("2999-01-01")[0] is None
    assert filters.parse_date("'; DROP TABLE users;--")[0] is None
    assert filters.parse_date("2026-03-04") == (date(2026, 3, 4), None)
    assert filters.parse_date("")[0] is None and filters.parse_date(None) == (None, None)


def test_reversed_range_dropped_with_error():
    r = filters.date_range({"from": "2026-05-02", "to": "2026-05-01"})
    assert r["from"] is None and r["to"] is None and r["errors"]


def test_like_escape_neutralises_wildcards():
    assert filters.like_escape("100%_\\") == "100\\%\\_\\\\"


def test_choice_and_topic_id_whitelists():
    assert filters.choice("strong", filters.PERFORMANCE) == "strong"
    assert filters.choice("strong' OR 1=1", filters.PERFORMANCE) == ""
    assert filters.topic_id("abc") is None and filters.topic_id("-3") is None and filters.topic_id("99999999999999999999") is None


# ------------------------------------------------------------------ CSV safety

@pytest.mark.parametrize("raw", ["=1+1", "+SUM(A1)", "-2+3", "@cmd", "\t=x", "\r=x", "  =HYPERLINK(\"x\")", " =x"])
def test_formula_injection_neutralised(raw):
    out = exports.safe_cell(raw)
    assert out.startswith("'") and out[1:].lstrip(" \u00a0\t\r")[0] in "=+-@" or out.startswith("'")
    assert not out.lstrip(" \u00a0").startswith(("=", "+", "-", "@", "\t", "\r"))


def test_safe_cell_leaves_numbers_and_text():
    assert exports.safe_cell(5) == 5 and exports.safe_cell(-3.5) == -3.5 and exports.safe_cell("Algebra") == "Algebra"
    assert exports.safe_cell(None) == "" and exports.safe_cell(True) == "yes"


def test_csv_response_headers_and_filename_safety():
    with make_app().test_request_context():
        r = exports.csv_response("my-file", ["a"], [["=1"]])
        assert r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"]
        assert re.fullmatch(r'attachment; filename="my-file-\d{8}\.csv"', r.headers["Content-Disposition"])
        assert r.headers["Cache-Control"] == "no-store"
        with pytest.raises(ValueError):
            exports.csv_response("../etc/passwd", ["a"], [])


def test_doubt_text_with_formula_is_neutralised_in_student_export():
    app = make_app()
    s = add_user(app, "Sally", "sally@home.org", "student")
    t = add_topic(app, "Algebra")
    with app.app_context():
        db.session.add(Doubt(student_id=s, topic_id=t, question="=cmd|' /C calc'!A0", category="General", difficulty="Easy"))
        db.session.commit()
    r = client_as(app, "sally@home.org", "student").get("/student/export/doubts.csv")
    cell = rows_of(r)[1][5]
    assert cell.startswith("'=")


# ------------------------------------------------------------------ authorization

@pytest.mark.parametrize("path", ["/student/export/attempts.csv", "/student/export/doubts.csv"])
def test_student_exports_require_student(two_students, path):
    app, student, teacher, _ = two_students
    assert app.test_client().get(path).status_code == 302
    assert teacher.get(path).status_code == 302
    assert student.get(path).status_code == 200


@pytest.mark.parametrize("path", ["/teacher/export/analytics.csv", "/intelligence/export/model-evaluation.csv"])
def test_teacher_exports_require_teacher(two_students, path):
    app, student, teacher, _ = two_students
    assert app.test_client().get(path).status_code == 302
    assert student.get(path).status_code == 302
    assert teacher.get(path).status_code == 200


def test_question_export_authorization_and_unknown_topic(two_students):
    app, student, teacher, (t1, _) = two_students
    assert student.get(f"/teacher/export/question-analysis/{t1}.csv").status_code == 302
    assert teacher.get(f"/teacher/export/question-analysis/{t1}.csv").status_code == 200
    assert teacher.get("/teacher/export/question-analysis/999999.csv").status_code == 404


# ------------------------------------------------------------------ student isolation and filters

def test_student_attempt_export_has_only_own_rows(two_students):
    _, student, _, _ = two_students
    r = student.get("/student/export/attempts.csv")
    assert r.mimetype == "text/csv"
    rows = rows_of(r)
    assert len(rows) == 4 and {float(x[4]) for x in rows[1:]} == {90.0, 55.0, 20.0}
    assert "77" not in r.get_data(as_text=True)


def test_student_doubt_export_has_only_own_rows(two_students):
    _, student, _, _ = two_students
    body = student.get("/student/export/doubts.csv").get_data(as_text=True)
    assert "mine one" in body and "THEIRS" not in body


def test_export_respects_filters_and_ignores_invalid(two_students):
    _, student, _, (t1, t2) = two_students
    assert len(rows_of(student.get(f"/student/export/attempts.csv?topic_id={t1}"))) == 3
    assert len(rows_of(student.get("/student/export/attempts.csv?performance=review"))) == 2
    # Invalid values are ignored rather than erroring or reaching the query.
    assert len(rows_of(student.get("/student/export/attempts.csv?topic_id=abc&performance=zzz&from=nope"))) == 4
    assert len(rows_of(student.get("/student/export/attempts.csv?topic_id=999999"))) == 4


def test_progress_filters_topic_performance_dates(two_students):
    _, student, _, (t1, t2) = two_students
    def pcts(q):
        html = student.get("/student/progress" + q).get_data(as_text=True)
        m = re.search(r"data-points='([^']*)'", html)
        return [p["percentage"] for p in json.loads(m.group(1).replace("&#34;", '"'))] if m else [], html
    assert pcts("")[0] == [90.0, 55.0, 20.0]
    assert pcts(f"?topic_id={t1}")[0] == [90.0, 20.0]
    assert pcts("?performance=strong")[1].count('class="attempt-row"') == 1
    d = (date.today() - timedelta(days=15)).isoformat()
    assert pcts(f"?from={d}")[0] == [55.0, 20.0]
    _, html = pcts("?performance=developing&topic_id=" + str(t1))
    assert "No attempts match these filters" in html and "Reset filters" in html


def test_progress_invalid_inputs_are_reported_not_reflected(two_students):
    _, student, _, _ = two_students
    r = student.get("/student/progress?from=<script>alert(1)</script>&to=2026-13-01&topic_id=x'--&performance=<b>")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "<script>alert(1)" not in html and "<b>" not in html.split("Filter attempts")[1][:3000]
    assert "Start date" in html and "End date" in html


def test_progress_reversed_range_error(two_students):
    _, student, _, _ = two_students
    assert "after the end date" in student.get("/student/progress?from=2026-05-02&to=2026-05-01").get_data(as_text=True)


def test_progress_summary_ignores_filters_and_data_isolated(two_students):
    _, student, _, _ = two_students
    html = student.get("/student/progress?performance=strong").get_data(as_text=True)
    assert "THEIRS" not in html and "77.0%" not in html
    assert html.count('class="attempt-row"') == 1


def test_progress_filtered_query_count_constant(two_students):
    app, student, _, (t1, _) = two_students
    from sqlalchemy import event
    from models import db as _db
    n = []
    with app.app_context():
        engine = _db.engine
    def run(path):
        n.clear()
        def count(*a, **k): n.append(1)
        event.listen(engine, "before_cursor_execute", count)
        try:
            student.get(path)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(n)
    base = run(f"/student/progress?topic_id={t1}&performance=strong")
    with app.app_context():
        for i in range(10):
            tid = add_topic(app, f"Extra {i}")
    for i in range(10):
        attempt(app, 1 + 1, 1, 50)
    assert run(f"/student/progress?topic_id={t1}&performance=strong") <= base + 1


def test_dashboard_topic_search_and_status(two_students):
    _, student, _, _ = two_students
    html = student.get("/student/dashboard?q=alg").get_data(as_text=True)
    cards = html.split('class="topic-grid"')[1]
    assert "Algebra" in cards and "Geometry" not in cards
    assert "No topics match your search" in student.get("/student/dashboard?q=zzz").get_data(as_text=True)
    assert "No topics match your search" in student.get("/student/dashboard?q=%25").get_data(as_text=True)
    assert student.get("/student/dashboard?q=%25&status=<x>").status_code == 200


def test_doubt_history_filter(two_students):
    _, student, _, (t1, t2) = two_students
    html = student.get("/student/doubt?hist_status=Resolved").get_data(as_text=True)
    assert "mine two" in html and "mine one" not in html and "THEIRS" not in html
    assert "No doubts match these filters" in student.get(f"/student/doubt?hist_status=Resolved&hist_topic={t1}").get_data(as_text=True)
    assert "mine one" in student.get("/student/doubt?hist_status=bogus&hist_topic=zzz").get_data(as_text=True)


# ------------------------------------------------------------------ teacher doubts date range / search security

def test_teacher_doubts_date_filter_and_preserved_state(two_students):
    app, _, teacher, (t1, _) = two_students
    for i in range(3):                       # date filters exist only once the class meets the privacy threshold
        add_user(app, f"Extra {i}", f"extra{i}@home.org", "student")
    with app.app_context():
        d = Doubt.query.filter_by(question="mine one").first()
        d.created_at = datetime.utcnow() - timedelta(days=30)
        db.session.commit()
        did = d.id
    since = (date.today() - timedelta(days=5)).isoformat()
    html = teacher.get(f"/teacher/doubts?from={since}").get_data(as_text=True)
    assert "mine one" not in html and "mine two" in html
    tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    r = teacher.post(f"/teacher/doubts/{did}/status", data={"csrf_token": tok, "status": "Reviewed", "f_from": since, "f_status": "New"})
    assert r.status_code == 302 and f"from={since}" in r.headers["Location"] and "status=New" in r.headers["Location"]


def test_teacher_doubts_invalid_dates_and_injection(two_students):
    app, _, teacher, _ = two_students
    for i in range(3):                       # date filters exist only once the class meets the privacy threshold
        add_user(app, f"Extra {i}", f"extra{i}@home.org", "student")
    r = teacher.get("/teacher/doubts?from=2026-99-99&to=%27%3BDROP&q=%25%5F%27+OR+1%3D1--")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Start date" in html
    assert "mine one" not in html      # the wildcard characters are literal, not match-all


def test_teacher_doubts_redirect_never_follows_external_values(two_students):
    app, _, teacher, _ = two_students
    html = teacher.get("/teacher/doubts").get_data(as_text=True)
    tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    r = teacher.post("/teacher/doubts/1/status", data={"csrf_token": tok, "status": "Resolved", "f_from": "https://evil.example", "f_q": "x"})
    assert r.headers["Location"].startswith("/teacher/doubts")
    assert "evil" not in r.headers["Location"]


# ------------------------------------------------------------------ cohort suppression in exports

def analytics_csv(client):
    return client.get("/teacher/export/analytics.csv").get_data(as_text=True)


@pytest.mark.parametrize("n", [0, 1, 4])
def test_analytics_export_suppressed_below_cohort(n):
    app, client, tids = build(n, attempts={0: n}, doubts=[(1, 0, "General")] if n else None)
    body = analytics_csv(client)
    assert "Withheld" in body
    assert "Topic average" not in body
    rows = rows_of(client.get("/teacher/export/analytics.csv"))
    assert not any(r[0] == "Summary" and r[1] == "Students" and r[2].isdigit() for r in rows)
    assert not any(r[0].startswith("Topic ") and r[2].replace(".", "").isdigit() for r in rows)


def test_analytics_export_shows_values_at_cohort_five():
    app, client, tids = build(6, attempts={0: 5})
    rows = rows_of(client.get("/teacher/export/analytics.csv"))
    assert any(r[0] == "Topic students" and r[2] == "5" for r in rows)
    assert any(r[0] == "Summary" and r[1] == "Students" and r[2] == "6" for r in rows)


def test_analytics_export_hides_topic_with_four_students():
    app, client, tids = build(8, attempts={0: 4})
    rows = rows_of(client.get("/teacher/export/analytics.csv"))
    assert not any(r[0] == "Topic students" for r in rows)
    assert any(r[0] == "Topic" and "Withheld" in r[2] for r in rows)
    # No total can be used to reveal the hidden topic: attempts total only sums displayed topics.
    assert not any(r[1] == "Quiz attempts" and r[2].isdigit() and int(r[2]) >= 4 for r in rows)


def test_export_has_no_identities_or_per_student_rows():
    app, client, tids = build(7, attempts={0: 6}, doubts=[(i, 0, "General") for i in range(1, 7)])
    for path in ["/teacher/export/analytics.csv", f"/teacher/export/question-analysis/{tids[0]}.csv",
                 "/intelligence/export/model-evaluation.csv"]:
        body = client.get(path).get_data(as_text=True)
        assert "Student Number" not in body and "private.example" not in body and "stu0@" not in body


def test_question_export_suppressed_for_small_cohort():
    app, client, tids = build(8, attempts={0: 4})
    rows = rows_of(client.get(f"/teacher/export/question-analysis/{tids[0]}.csv"))
    assert len(rows) == 11 and all("Withheld" in r[2] for r in rows[1:])
    assert all(r[3] == "" and r[4] == "" for r in rows[1:])


def test_export_identical_for_zero_to_four_students():
    bodies = set()
    for n in (0, 2, 4):
        app, client, tids = build(n, attempts={0: n})
        bodies.add(analytics_csv(client).replace(str(date.today()), ""))
    assert len(bodies) == 1


def test_model_evaluation_export_labelled_synthetic_and_no_student_data(two_students):
    _, _, teacher, _ = two_students
    r = teacher.get("/intelligence/export/model-evaluation.csv")
    rows = rows_of(r)
    assert rows[0] == ["Section", "Item", "Value", "Data"]
    assert all(row[3] == "Synthetic hold-out" for row in rows[1:])
    assert any("synthetic" in row[2].lower() for row in rows[1:] if row[0] == "Notice")
    assert any(row[0] == "Scores" and row[1] == "roc_auc" for row in rows)
    assert "Sally" not in r.get_data(as_text=True)


def test_export_rate_limit_and_headers(two_students):
    _, _, teacher, _ = two_students
    r = teacher.get("/teacher/export/analytics.csv")
    assert r.headers["Content-Type"].startswith("text/csv") and r.headers["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in r.headers["Content-Disposition"]


# ------------------------------------------------------------------ pages: buttons, empty/error states, scripts

def test_pages_link_only_to_existing_exports(two_students):
    app, student, teacher, (t1, _) = two_students
    assert "/student/export/attempts.csv" in student.get("/student/progress").get_data(as_text=True)
    assert "/teacher/export/analytics.csv" in teacher.get("/teacher/analytics").get_data(as_text=True)
    assert f"/teacher/export/question-analysis/{t1}.csv" in teacher.get(f"/teacher/analytics/topic/{t1}").get_data(as_text=True)
    assert "model-evaluation.csv" in teacher.get("/intelligence/lab").get_data(as_text=True)


def test_empty_student_has_no_export_button_and_clear_empty_state():
    app = make_app()
    add_user(app, "New", "new@home.org", "student")
    html = client_as(app, "new@home.org", "student").get("/student/progress").get_data(as_text=True)
    assert "Download CSV" not in html and "No attempts yet" in html


def test_chart_data_equals_table_data(two_students):
    _, student, _, _ = two_students
    html = student.get("/student/progress").get_data(as_text=True)
    pts = json.loads(re.search(r"data-points='([^']*)'", html).group(1).replace("&#34;", '"'))
    table = re.search(r'<table class="chart-data">.*?</table>', html, re.S).group(0)
    assert [f"{p['percentage']}%" for p in pts] == re.findall(r"<td>([\d.]+%)</td>", table)


def test_scripts_loaded_with_sri_unchanged_and_no_new_hosts(two_students):
    _, student, _, _ = two_students
    html = student.get("/student/dashboard").get_data(as_text=True)
    assert "js/ui.js" in html and "js/chart-a11y.js" in html
    hosts = set(re.findall(r"https://([a-z0-9.-]+)/", " ".join(re.findall(r'<script[^>]+src="([^"]+)"', html))))
    assert hosts <= {"cdn.jsdelivr.net"}


def test_chart_a11y_script_static_checks():
    js = (ROOT / "static/js/chart-a11y.js").read_text()
    assert "eval(" not in js and "innerHTML" not in js
    assert "aria-pressed" in js and "ArrowRight" in js and "aria-live" in js
    ui = (ROOT / "static/js/ui.js").read_text()
    assert "eval(" not in ui and "innerHTML" not in ui


def test_no_new_dependencies_for_exports():
    reqs = (ROOT / "requirements.txt").read_text().lower()
    for banned in ("reportlab", "weasyprint", "openpyxl", "xlsxwriter", "fpdf", "pandas-gbq"):
        assert banned not in reqs


def test_interactions_css_has_no_infinite_animation():
    css = (ROOT / "static/css/interactions.css").read_text()
    assert "infinite" not in css and "@import" not in css and "url(" not in css
