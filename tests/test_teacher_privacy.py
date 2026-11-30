"""Phase 5: privacy of every teacher analytics surface (minimum cohort of 5), enforced on the server.

Cohorts of 0, 1, 4, 5 and 6+ students; subtraction, filter-combination and repeated-query disclosure; HTML, JSON
payloads and hidden attributes; exports limited to the approved CSV routes (Phase 7); authorization."""
import json
import re
from datetime import datetime, timedelta

import pytest

from models import db
from models.models import Doubt, QuizAnswer, QuizAttempt, QuizQuestion, Topic, User
from services import analytics
from tests.test_security import PW, add_topic, add_user, client_as, make_app

PAGES = ["/teacher/dashboard", "/teacher/analytics", "/intelligence/teacher"]
APIS = ["/intelligence/api/at-risk", "/intelligence/api/ml-insights", "/intelligence/api/topics",
        "/intelligence/api/doubts", "/intelligence/api/data-quality"]
SECRET_NAMES = ["Student Number", "private.example"]


def build(n, *, attempts=None, doubts=None, topics=1):
    """n students; ``attempts`` = per topic index, number of distinct students with one attempt each."""
    app = make_app()
    with app.app_context():
        for i in range(n):
            u = User(id=i + 1, name=f"Student Number{i}", email=f"stu{i}@private.example", role="student")
            u.set_password(PW)
            db.session.add(u)
        db.session.commit()
    add_user(app, "Terry", "terry@school.org", "teacher")
    tids = [add_topic(app, f"Topic {i}") for i in range(topics)]
    with app.app_context():
        qs = {t: [q.id for q in QuizQuestion.query.filter_by(topic_id=t).all()] for t in tids}
        for ti, k in (attempts or {}).items():
            for s in range(k):
                pct = 30.0 + 10 * (s % 5)
                a = QuizAttempt(student_id=s + 1, topic_id=tids[ti], score=int(pct / 10), total_questions=10, percentage=pct,
                                completed_at=datetime.utcnow() - timedelta(days=1))
                db.session.add(a)
                db.session.flush()
                for j, qid in enumerate(qs[tids[ti]]):
                    db.session.add(QuizAnswer(attempt_id=a.id, question_id=qid, selected_answer="A" if j < pct / 10 else "B",
                                              is_correct=j < pct / 10))
        for (sid, ti, cat) in (doubts or []):
            db.session.add(Doubt(student_id=sid, topic_id=tids[ti], question="why?", category=cat, difficulty="Easy"))
        db.session.commit()
    return app, client_as(app, "terry@school.org", "teacher"), tids


def norm(html):
    """Drop the per-response nonce and CSRF tokens, which legitimately differ between requests."""
    return re.sub(r'nonce="[^"]+"|name="csrf-token" content="[^"]+"|name="csrf_token" value="[^"]+"', "", html)


def everything(client, tid):
    out = {}
    for p in PAGES + APIS + [f"/teacher/analytics/topic/{tid}", "/teacher/doubts", "/teacher/topics"]:
        out[p] = client.get(p).get_data(as_text=True)
    return out


# ------------------------------------------------------------------ cohort sizes 0, 1, 4

@pytest.mark.parametrize("n", [0, 1, 4])
def test_small_cohorts_expose_no_student_derived_figure(n):
    app, t, (tid,) = build(n, attempts={0: n}, doubts=[(1, 0, "Conceptual")] if n else [])
    with app.app_context():
        ov = analytics.overview()
    assert ov["suppressed"] is True
    for k in ("students", "attempts", "average_score", "active_students", "active_share"):
        assert ov[k] is None
    assert ov["topics"] == [] and ov["weekly"] == [] and ov["distribution"]["groups"] == [] and ov["categories"]["rows"] == []
    assert ov["weakest"] == [] and ov["hidden_topics"] == []


def test_cohorts_0_1_and_4_render_identical_dashboard_and_analytics():
    pages = []
    for n in (0, 1, 4):
        app, t, _ = build(n, attempts={0: n})
        pages.append(tuple(norm(t.get(p).get_data(as_text=True)) for p in ("/teacher/dashboard", "/teacher/analytics")))
    # The page body differs only by data-independent content (pending doubts etc. are 0 in all three).
    assert len(set(pages)) == 1


@pytest.mark.parametrize("n", [0, 1, 4])
def test_small_cohort_api_and_html_leak_nothing(n):
    app, t, (tid,) = build(n, attempts={0: n})
    for path, body in everything(t, tid).items():
        for secret in SECRET_NAMES:
            assert secret not in body, path
    d = t.get(f"/teacher/analytics/topic/{tid}").get_data(as_text=True)
    assert "Not shown (too few students)" in d and "Exact share withheld" not in d and "%</span>" not in d


# ------------------------------------------------------------------ exactly 5, and more than 5

def test_exactly_five_students_with_five_attempts_are_reported():
    app, t, (tid,) = build(5, attempts={0: 5})
    with app.app_context():
        ov = analytics.overview()
    assert ov["suppressed"] is False and ov["students"] == 5 and ov["attempts"] == 5
    assert [x["students"] for x in ov["topics"]] == [5]
    assert ov["topics"][0]["participation"] is None          # complement (0 students) is not describable (R4)
    assert ov["active_share"] is None
    html = t.get("/teacher/dashboard").get_data(as_text=True)
    assert "Not shown" in html


def test_four_participants_in_a_class_of_ten_are_withheld_and_unrecoverable():
    app, t, (tid,) = build(10, attempts={0: 4})
    with app.app_context():
        ov = analytics.overview()
    assert ov["topics"] == [] and ov["attempts"] is None and ov["average_score"] is None
    assert ov["hidden_topics"] == ["Topic 0"]
    for path in ("/teacher/dashboard", "/teacher/analytics"):
        html = t.get(path).get_data(as_text=True)
        assert "No topic has enough participants yet" in html
        assert not re.search(r"\b(30|40|50|60|70)(\.0)?%</span>", html)
    assert t.get("/intelligence/api/topics").get_json() == [{"topic": "Topic 0", "attempts": None, "average_score": None}]


def test_more_than_five_students_show_topic_results_and_participation():
    app, t, (tid,) = build(12, attempts={0: 6})
    with app.app_context():
        ov = analytics.overview()
    row = ov["topics"][0]
    assert row["students"] == 6 and row["attempts"] == 6 and row["participation"] == 50
    assert ov["active_share"] == 50 and ov["students"] == 12
    assert 'data-chart=' in t.get("/teacher/analytics").get_data(as_text=True)


def test_participation_is_hidden_when_the_complement_is_small():
    app, t, _ = build(8, attempts={0: 6})       # 6 took it, 2 did not: 2 < 5, so neither share may be shown
    with app.app_context():
        ov = analytics.overview()
    assert ov["topics"][0]["participation"] is None and ov["active_share"] is None


# ------------------------------------------------------------------ indirect disclosure

def test_distribution_groups_always_add_up_to_whole_class_and_are_each_large_enough():
    for n, k in ((5, 5), (9, 6), (12, 7), (30, 11)):
        app, t, _ = build(n, attempts={0: k})
        with app.app_context():
            g = analytics.overview()["distribution"]["groups"]
        assert sum(x["count"] for x in g) == n and all(x["count"] >= 5 for x in g), (n, k, g)


def test_totals_are_sums_of_displayed_segments_only():
    app, t, _ = build(20, attempts={0: 8, 1: 3}, topics=2)    # topic 1 has 3 students: hidden
    with app.app_context():
        ov = analytics.overview()
        dq = analytics.__dict__ and __import__("services.intelligence", fromlist=["x"]).data_quality()
    assert ov["attempts"] == 8 == sum(r["attempts"] for r in ov["topics"])
    assert dq["attempts"] == 8                                 # not 11: the hidden topic cannot be found by subtraction
    assert ov["hidden_topics"] == ["Topic 1"]


def test_doubt_total_only_when_every_category_is_displayed():
    from services import intelligence
    d = [(s, 0, "Conceptual") for s in range(1, 7)] + [(7, 0, "Programming")]
    app, t, _ = build(10, doubts=d)
    with app.app_context():
        assert intelligence.data_quality()["doubts"] is None   # Programming (1 student) hidden: total would reveal it
        cats = analytics.doubt_categories()
        assert [c["category"] for c in cats["rows"]] == ["Conceptual"] and cats["rows"][0]["count"] == 6
    app, t, _ = build(10, doubts=[(s, 0, "Conceptual") for s in range(1, 7)])
    with app.app_context():
        assert intelligence.data_quality()["doubts"] == 6


def test_small_categories_are_pooled_only_when_the_pool_is_large_enough():
    d = [(s, 0, "Conceptual") for s in range(1, 7)] + [(7, 0, "Programming"), (8, 0, "Definition"), (9, 0, "Application"),
                                                        (10, 0, "General"), (11, 0, "Calculation")]
    app, t, _ = build(12, doubts=d)
    with app.app_context():
        rows = analytics.doubt_categories()["rows"]
    assert [(r["category"], r["count"]) for r in rows] == [("Conceptual", 6), ("Other categories", 5)]
    app, t, _ = build(12, doubts=d[:9])         # pool of only 3 distinct students: dropped entirely
    with app.app_context():
        assert [r["category"] for r in analytics.doubt_categories()["rows"]] == ["Conceptual"]


def test_week_buckets_below_the_minimum_are_indistinguishable_from_empty_weeks():
    app, t, _ = build(12, attempts={0: 6})
    with app.app_context():
        # one extra attempt, in an earlier week, by a single student
        a = QuizAttempt(student_id=1, topic_id=1, score=9, total_questions=10, percentage=90.0, completed_at=datetime.utcnow() - timedelta(days=20))
        db.session.add(a)
        db.session.commit()
        weeks = analytics.overview()["weekly"]
    thin = [w for w in weeks if w["students"] is None]
    assert thin and all(w["average_score"] is None for w in thin)
    assert all(set(w) == {"week", "label", "students", "average_score"} for w in weeks)   # no hint fields


def test_repeated_queries_and_filter_combinations_give_no_extra_information():
    app, t, (tid,) = build(10, attempts={0: 4})
    t.get("/teacher/analytics")                              # consume the one-off "Welcome back" flash
    base = norm(t.get("/teacher/analytics").get_data(as_text=True))
    for query in ("?topic_id=1", "?status=New&category=Conceptual", "?q=x&topic_id=1&from=2020-01-01", "?week=1&student=1"):
        assert norm(t.get("/teacher/analytics" + query).get_data(as_text=True)) == base      # analytics takes no filters
        assert t.get("/teacher/dashboard" + query).status_code == 200
    # Doubt filters only narrow the operational list; they never add a statistic.
    html = t.get("/teacher/doubts?topic_id=1&category=Conceptual").get_data(as_text=True)
    assert "data-chart" not in html and "average" not in html.lower()


def test_question_level_exact_percentages_need_both_sides_large_enough():
    app, t, (tid,) = build(20, attempts={0: 10})            # attempts have varied scores: some questions 100% / split
    with app.app_context():
        d = analytics.question_analysis(tid)
    assert d["suppressed"] is False
    for q in d["questions"]:
        if q["suppressed"]:
            continue
        assert q["band"]
        if q["percent_correct"] is not None:
            assert 0 < q["percent_correct"] < 100
    first = d["questions"][0]                                # everyone answers question 1 correctly: no exact value
    assert first["percent_correct"] is None and first["band"].startswith("Easy")


def test_question_level_hidden_when_the_topic_has_few_students():
    app, t, (tid,) = build(20, attempts={0: 4})
    with app.app_context():
        d = analytics.question_analysis(tid)
    assert d["suppressed"] is True and all(q["suppressed"] for q in d["questions"])
    assert all(set(q) == {"number", "question", "suppressed"} for q in d["questions"])


# ------------------------------------------------------------------ payloads, identifiers, exports

def test_chart_payloads_contain_only_displayed_values_and_no_identifiers():
    app, t, _ = build(20, attempts={0: 8, 1: 3}, topics=2)
    html = t.get("/teacher/analytics").get_data(as_text=True)
    payloads = [json.loads(__import__("html").unescape(m)) for m in re.findall(r"data-chart='([^']*)'", html)]
    assert payloads
    blob = json.dumps(payloads)
    assert "Topic 1" not in blob                 # the suppressed topic is not in any chart payload
    for secret in SECRET_NAMES + ["student_id", "email"]:
        assert secret not in blob


def test_withheld_values_leave_no_hidden_markup_or_hints():
    app, t, _ = build(10, attempts={0: 4})
    html = t.get("/teacher/dashboard").get_data(as_text=True)
    assert not re.search(r"hidden-count|data-count|data-suppressed|data-n=|data-students|display:\s*none", html)
    assert "<!--" not in html.replace("<!-- ", "<!-- ") or not re.search(r"<!--[^>]*\d", html)


def test_only_the_approved_phase7_export_endpoints_exist(app_with_teacher=None):
    app = make_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    found = {r for r in rules if re.search(r"export|download|csv|xlsx|report\.pdf", r, re.I)}
    # Phase 7 deliberately adds these CSV routes (aggregates behind the cohort rules, or a student's own records).
    assert found == {"/teacher/export/analytics.csv", "/teacher/export/question-analysis/<int:topic_id>.csv",
                     "/intelligence/export/model-evaluation.csv", "/student/export/attempts.csv", "/student/export/doubts.csv"}
    assert not [r for r in found if re.search(r"xlsx|pdf", r, re.I)]


@pytest.mark.parametrize("n", [0, 3, 8])
def test_no_page_or_api_carries_student_identifiers(n):
    app, t, (tid,) = build(max(n, 1) if n else 0, attempts={0: n}, doubts=[(1, 0, "Conceptual")] if n else [])
    for path, body in everything(t, tid).items():
        for secret in SECRET_NAMES:
            assert secret not in body, path
        if path.startswith("/intelligence/api"):
            assert not re.search(r'"(name|email|student_id|user_id)"', body), path


def test_doubt_rows_show_no_time_of_day_or_student_fields():
    app, t, _ = build(6, doubts=[(1, 0, "Conceptual")])
    html = t.get("/teacher/doubts").get_data(as_text=True)
    assert not re.search(r"\b\d{2}:\d{2}\b", html) and "student_id" not in html and "Student Number" not in html


# ------------------------------------------------------------------ authorization

@pytest.mark.parametrize("path", PAGES + APIS + ["/teacher/analytics/topic/1", "/teacher/doubts", "/teacher/topics", "/teacher/quiz/1"])
def test_only_teachers_can_reach_teacher_surfaces(path):
    app, t, _ = build(6, attempts={0: 6})
    anon = app.test_client().get(path)
    assert anon.status_code == 302 and "/login" in anon.headers["Location"]
    add_user(app, "Sally", "sally@home.org", "student")
    s = client_as(app, "sally@home.org", "student")
    r = s.get(path)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_unknown_topic_analysis_is_404_for_teachers():
    app, t, _ = build(6)
    assert t.get("/teacher/analytics/topic/9999").status_code == 404


def test_min_cohort_is_config_driven_and_applied_consistently(monkeypatch):
    app = make_app(MIN_COHORT_SIZE="8")
    with app.app_context():
        from services import privacy
        assert privacy.min_cohort() == 8 and privacy.enough(8) and not privacy.enough(7)
        assert privacy.both_sides_enough(8, 16) and not privacy.both_sides_enough(8, 15)
