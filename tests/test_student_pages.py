"""Phase 4 (student experience redesign): every student page, with real data, empty states, ownership and privacy.

Scoring, ordering and validation of the quiz are regression-pinned: the redesign must not change them."""
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

from models import db
from models.models import Doubt, QuizAnswer, QuizAttempt, QuizQuestion
from tests.test_app_shell import parse
from tests.test_security import add_topic, add_user, app, client_as, post, seed_world, student, teacher, world  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
STUDENT_PAGES = ["/student/dashboard", "/student/doubt", "/student/progress", "/intelligence/student"]


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def get(client, path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code)
    return r.get_data(as_text=True)


def add_attempt(app, student_id, topic_id, score, when=None):
    with app.app_context():
        a = QuizAttempt(student_id=student_id, topic_id=topic_id, score=score, total_questions=10, percentage=score * 10.0,
                        completed_at=when or datetime.utcnow())
        db.session.add(a)
        db.session.commit()
        return a.id


def answers_for(app, topic, picks):
    """form data for the quiz: picks is a list of 10 letters in question order."""
    with app.app_context():
        qs = QuizQuestion.query.filter_by(topic_id=topic).all()
    return {f"question_{q.id}": l for q, l in zip(qs, picks)}


@pytest.fixture
def fresh(app):
    """A student with no data at all, plus a topic."""
    topic = add_topic(app, title="Geometry")
    sid = add_user(app, "Newbie Student", "newbie@home.org", "student")
    return client_as(app, "newbie@home.org", "student"), sid, topic


# ------------------------------------------------------------------ quiz regression (logic must be untouched)

def test_quiz_scoring_is_server_side_and_unchanged(app, world, student):
    picks = ["A"] * 3 + ["B"] * 7                                   # correct answer is always A in the fixture
    r = post(student, f"/student/quiz/{world['topic']}", answers_for(app, world["topic"], picks))
    assert r.status_code == 302 and re.search(r"/student/result/\d+$", r.headers["Location"])
    with app.app_context():
        a = QuizAttempt.query.order_by(QuizAttempt.id.desc()).first()
        assert (a.score, a.total_questions, a.percentage, a.student_id) == (3, 10, 30.0, world["s1"])
        stored = QuizAnswer.query.filter_by(attempt_id=a.id).all()
        assert len(stored) == 10 and sum(x.is_correct for x in stored) == 3


def test_perfect_and_zero_scores(app, world, student):
    for picks, want in ((["A"] * 10, 100.0), (["D"] * 10, 0.0)):
        r = post(student, f"/student/quiz/{world['topic']}", answers_for(app, world["topic"], picks))
        html = get(student, r.headers["Location"])
        assert f"{want:g}%" in html or f"{want}%" in html


def test_quiz_rejects_missing_and_invalid_answers_without_saving_and_keeps_selections(app, world, student):
    data = answers_for(app, world["topic"], ["B", "C"] + ["A"] * 8)
    drop = sorted(data)[2:4]
    for k in drop:
        data.pop(k)
    r = post(student, f"/student/quiz/{world['topic']}", data)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Please answer all 10 questions before submitting." in html
    assert html.count("Not answered yet") == 2 and html.count("is-unanswered") >= 2
    assert html.count(" checked") == 8                                   # what the student already picked is kept
    bad = answers_for(app, world["topic"], ["Z"] * 10)
    assert "Please answer all 10 questions" in post(student, f"/student/quiz/{world['topic']}", bad).get_data(as_text=True)
    with app.app_context():
        assert QuizAttempt.query.count() == 1                            # only the seeded attempt


def test_quiz_page_markup_is_an_accessible_form_in_the_original_order(app, world, student):
    html = get(student, f"/student/quiz/{world['topic']}")
    assert html.count("<fieldset") == 10 and html.count("<legend>") == 10 and html.count('type="radio"') == 40
    assert html.count(" required") == 10                                  # one required radio per group (native validation)
    assert [int(n) for n in re.findall(r"Question (\d+) of 10", html)] == list(range(1, 11))
    with app.app_context():
        ids = [q.id for q in QuizQuestion.query.filter_by(topic_id=world["topic"]).all()]
    assert [int(i) for i in re.findall(r'name="question_(\d+)" value="A"', html)] == ids      # same order as the query always gave
    for must in ('name="csrf_token"', 'id="quizForm"', 'role="progressbar"', 'src="/static/js/student.js"'):
        assert must in html
    assert "correct_answer" not in html and re.search(r'is-correct|data-correct', html) is None   # answers never sent to the client


def test_quiz_csrf_and_ownership_rules_still_apply(app, world, student):
    c = student
    assert c.post(f"/student/quiz/{world['topic']}", data=answers_for(app, world["topic"], ["A"] * 10)).status_code == 400
    with app.app_context():
        assert QuizAttempt.query.count() == 1
    assert app.test_client().get(f"/student/quiz/{world['topic']}").status_code == 302


def test_quiz_with_fewer_than_ten_questions_redirects_to_the_topic(app, world, student):
    t = add_topic(app, title="Short", questions=4)
    r = student.get(f"/student/quiz/{t}")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/student/topic/{t}")


# ------------------------------------------------------------------ result page

def test_result_shows_score_status_and_question_breakdown(app, world, student):
    picks = ["A", "B"] * 5
    r = post(student, f"/student/quiz/{world['topic']}", answers_for(app, world["topic"], picks))
    html = get(student, r.headers["Location"])
    assert "50.0%" in html and "5 / 10" in html and "Passed" in html
    assert html.count('class="is-correct"') == 5 and html.count('class="is-wrong"') == 5
    assert re.search(r"Question 1, correct\.", html) and re.search(r"Question 2, incorrect\.", html)
    assert "Your answer: B. b" in html
    # the correct option of a wrong answer is never revealed
    assert not re.search(r"correct (answer|option)\s*(is|:)", html, re.I) and "Correct answers are not shown" in html
    assert 'role="img" aria-label="Score 5 out of 10, 50.0 percent"' in html


def test_result_needs_review_status_and_pass_boundary(app, world, student):
    assert "Needs review" in get(student, f"/student/result/{world['attempt']}")           # 20%
    ok = add_attempt(app, world["s1"], world["topic"], 4)
    assert "Passed" in get(student, f"/student/result/{ok}")                              # 40% is a pass (existing rule)


def test_result_progress_versus_previous_attempt_is_real_or_absent(app, world, student):
    only = get(student, f"/student/result/{world['attempt']}")
    assert "vs previous attempt" not in only                                              # first attempt: nothing invented
    now = datetime.utcnow()
    a1 = add_attempt(app, world["s1"], world["topic"], 5, now + timedelta(minutes=1))
    a2 = add_attempt(app, world["s1"], world["topic"], 8, now + timedelta(minutes=2))
    html = get(student, f"/student/result/{a2}")
    assert "+30.0 pts" in text(html) and "vs previous attempt (50.0%)" in text(html)
    t1 = text(get(student, f"/student/result/{a1}"))
    assert "+30.0 pts" in t1 and "vs previous attempt (20.0%)" in t1                      # 50% after the seeded 20%


def test_result_belongs_to_its_owner_only(app, world, student):
    other = client_as(app, "sam@home.org", "student")
    assert other.get(f"/student/result/{world['attempt']}").status_code == 404
    assert student.get(f"/student/result/{world['attempt']}").status_code == 200
    assert student.get("/student/result/99999").status_code == 404
    assert app.test_client().get(f"/student/result/{world['attempt']}").status_code == 302
    assert client_as(app, "terry@school.org", "teacher").get(f"/student/result/{world['attempt']}").status_code == 302


def test_result_of_an_attempt_without_answer_rows_shows_an_empty_state(app, world, student):
    html = get(student, f"/student/result/{world['attempt']}")                            # seeded attempt has no answer rows
    assert "No answer details" in html and 'class="is-correct"' not in html


def test_result_hides_the_lesson_link_for_an_archived_topic(app, world, student):
    with app.app_context():
        from models.models import Topic
        db.session.get(Topic, world["topic"]).is_active = False
        db.session.commit()
    html = get(student, f"/student/result/{world['attempt']}")
    assert "Review the lesson" not in html


# ------------------------------------------------------------------ dashboard

def test_dashboard_empty_state_for_a_new_student(app, fresh):
    c, _, topic = fresh
    html = get(c, "/student/dashboard")
    t = text(html)
    assert "Welcome, Newbie" in t and "No quizzes yet" in t and "No attempts yet" in t and "Your name is not shown" in t
    assert "Geometry" in t and "Ready for quiz" in t and "0 of 1" in t
    assert not re.search(r"\d+/10 \d+\.?\d*%", t)                                         # no invented scores


def test_dashboard_shows_the_students_real_numbers(app, world, student):
    t = text(get(student, "/student/dashboard"))
    assert "2/10" in t and "20.0%" in t and "1 of 1" in t and "100%" in t
    assert "Needs review" in t and "1 not yet reviewed" in t and "Doubts submitted" in t


def test_dashboard_never_shows_another_students_data(app, world):
    sam = client_as(app, "sam@home.org", "student")
    html = get(sam, "/student/dashboard")
    t = text(html)
    assert "Sally" not in html and "20.0%" not in t and "2/10" not in t and "No quizzes yet" in t
    assert 'href="/student/result/' not in html


def test_dashboard_topic_cards_follow_activity_and_readiness(app, world, student):
    add_topic(app, title="Hidden", active=False)
    add_topic(app, title="Short topic", questions=3)
    add_topic(app, title="Fresh topic")
    html = get(student, "/student/dashboard")
    assert "Hidden" not in html                                                            # inactive topics never listed
    assert html.count('class="topic-card"') == 3
    assert "Quiz not ready" in html and "3 quiz questions" in html
    assert "Retake quiz" in html and "Take quiz" in html


def test_dashboard_query_count_does_not_grow_with_the_number_of_topics(app, world, student):
    def run():
        n = []
        with app.app_context():
            listener = lambda *a, **k: n.append(1)
            event.listen(db.engine, "before_cursor_execute", listener)
            try:
                student.get("/student/dashboard")
            finally:
                event.remove(db.engine, "before_cursor_execute", listener)
        return len(n)
    few = run()
    for i in range(12):
        add_topic(app, title=f"T{i}")
    assert run() <= few + 1                                                                # per-topic queries would add ~12+


def test_progress_and_doubt_pages_query_counts_are_constant_too(app, world, student):
    def run(path):
        n = []
        with app.app_context():
            listener = lambda *a, **k: n.append(1)
            event.listen(db.engine, "before_cursor_execute", listener)
            try:
                student.get(path)
            finally:
                event.remove(db.engine, "before_cursor_execute", listener)
        return len(n)
    base = {p: run(p) for p in ("/student/progress", "/student/doubt")}
    for i in range(10):
        add_topic(app, title=f"X{i}")
        add_attempt(app, world["s1"], add_topic(app, title=f"Y{i}"), 6)
    for p, b in base.items():
        assert run(p) <= b + 1, p


# ------------------------------------------------------------------ topic page

def test_topic_page_shows_quiz_readiness_and_own_latest_result(app, world, student):
    html = get(student, f"/student/topic/{world['topic']}")
    assert "10/10 questions" in text(html) and "Retake quiz" in html and "Needs review" in html
    assert f'/student/result/{world["attempt"]}' in html and "View breakdown" in html
    sam = client_as(app, "sam@home.org", "student")
    other = get(sam, f"/student/topic/{world['topic']}")
    assert "haven't taken this quiz yet" in other and "Take Quiz" in other and "/student/result/" not in other


def test_topic_page_for_an_unready_or_inactive_topic(app, world, student):
    short = add_topic(app, title="Short", questions=5)
    html = get(student, f"/student/topic/{short}")
    assert "Quiz Not Ready (5/10)" in html and "disabled" in html and "Quiz not ready" in html
    off = add_topic(app, title="Off", active=False)
    assert student.get(f"/student/topic/{off}").status_code == 404
    assert student.get("/student/topic/99999").status_code == 404


def test_topic_external_links_open_safely_and_are_announced(app, world, student):
    t = add_topic(app, title="Linked", video="https://example.org/v", resource="https://example.org/r")
    html = get(student, f"/student/topic/{t}")
    assert html.count('target="_blank" rel="noopener noreferrer"') == 2 and html.count("opens in a new tab") == 2
    bad = add_topic(app, title="Bad", video="javascript:alert(1)")
    assert "javascript:" not in get(student, f"/student/topic/{bad}")


# ------------------------------------------------------------------ progress

def test_progress_empty_state_and_single_attempt_state(app, fresh):
    c, sid, topic = fresh
    t = text(get(c, "/student/progress"))
    assert "No quiz attempts yet" in t and "Not attempted" not in t and "Ready for quiz" in t
    assert "data-score-trend" not in get(c, "/student/progress")
    add_attempt(app, sid, topic, 7)
    html = get(c, "/student/progress")
    assert "One attempt so far" in html and "data-score-trend" not in html and "70.0%" in html


def test_progress_trend_chart_uses_only_the_students_own_attempts(app, world, student):
    now = datetime.utcnow()
    t2 = add_topic(app, title="Second")
    add_attempt(app, world["s1"], t2, 9, now + timedelta(days=1))
    sam = add_user(app, "Sam2", "sam2@home.org", "student")
    add_attempt(app, sam, t2, 3, now + timedelta(days=2))                                  # another student's attempt
    html = get(student, "/student/progress")
    assert html.count("data-score-trend") == 1 and html.count("<canvas") == 1                # one chart, rendered once
    import html as h, json
    points = json.loads(h.unescape(re.search(r"data-points='([^']*)'", html)[1]))
    assert [p["percentage"] for p in points] == [20.0, 90.0] and [p["title"] for p in points] == ["Algebra", "Second"]
    assert '<table class="chart-data">' in html and html.count("<tr><td>") == 2             # accessible table with the same rows
    assert 'data-chart-state' in html and 'role="status"' in html
    assert "30.0%" not in html


def test_progress_summary_numbers(app, world, student):
    t2 = add_topic(app, title="Second")
    add_attempt(app, world["s1"], t2, 8)
    t = text(get(student, "/student/progress"))
    assert "2 of 2" in t and "100%" in t and "50.0%" in t and "80.0%" in t                   # average of latest (20, 80) and best


def test_progress_rows_link_to_results_and_quizzes(app, world, student):
    add_topic(app, title="Untouched")
    html = get(student, "/student/progress")
    assert f'/student/result/{world["attempt"]}' in html and "Breakdown" in html
    assert "Take Quiz" in html and "1 doubt submitted" in html
    assert "0 doubts submitted" in html


# ------------------------------------------------------------------ doubts

def test_doubt_page_lists_only_the_students_own_doubts_with_status(app, world, student):
    html = get(student, "/student/doubt")
    assert "I do not get x" in html and "Concept" in html and "Hard difficulty" in html and "status-new" in html
    assert "What the statuses mean" in html
    sam = client_as(app, "sam@home.org", "student")
    other = get(sam, "/student/doubt")
    assert "I do not get x" not in other and "No doubts yet" in other and "Only you can see this list" in other


def test_doubt_status_labels_follow_the_teachers_updates(app, world, student):
    with app.app_context():
        db.session.get(Doubt, world["doubt"]).status = "Resolved"
        db.session.commit()
    assert "status-resolved" in get(student, "/student/doubt")
    with app.app_context():
        db.session.get(Doubt, world["doubt"]).status = "Reviewed"
        db.session.commit()
    assert "status-reviewed" in get(student, "/student/doubt")


def test_doubt_submission_flow_is_preserved(app, world, student):
    r = post(student, "/student/doubt", {"topic_id": world["topic"], "question": "Why is the sky blue?"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/student/dashboard")
    with app.app_context():
        d = Doubt.query.order_by(Doubt.id.desc()).first()
        assert (d.student_id, d.topic_id, d.status) == (world["s1"], world["topic"], "New")
    assert "Why is the sky blue?" in get(student, "/student/doubt")


def test_doubt_errors_keep_what_was_typed_and_status_codes(app, world, student):
    r = post(student, "/student/doubt", {"topic_id": world["topic"], "question": "   "})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Please select a topic and describe your doubt." in html
    assert f'value="{world["topic"]}" selected' in html
    r = post(student, "/student/doubt", {"topic_id": "999999", "question": "typed text <b>x</b>"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Please choose a valid topic from the list." in html
    assert "typed text &lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html


def test_doubt_form_preselects_the_topic_from_the_link(app, world, student):
    html = get(student, f"/student/doubt?topic_id={world['topic']}")
    assert f'value="{world["topic"]}" selected' in html
    assert 'for="doubtTopic"' in html and 'for="doubtText"' in html and 'aria-describedby="doubtHelp"' in html
    assert "without your name, email or username" in html and "not fully anonymous" in html


def test_user_supplied_text_is_escaped_on_student_pages(app, world, student):
    evil = '<img src=x onerror=alert(1)>'
    post(student, "/student/doubt", {"topic_id": world["topic"], "question": evil})
    html = get(student, "/student/doubt")
    assert evil not in html and "&lt;img src=x onerror=alert(1)&gt;" in html
    t = add_topic(app, title=evil)
    for path in ("/student/dashboard", "/student/progress", f"/student/topic/{t}"):
        assert evil not in get(student, path), path


# ------------------------------------------------------------------ learning insights (honest ML labelling)

def test_insights_without_data_shows_an_empty_state_and_no_prediction(app, fresh):
    c, _, _ = fresh
    html = get(c, "/intelligence/student")
    assert "Not enough data yet" in html and "support priority" not in html and "risk probability" not in html


def test_insights_with_data_labels_the_model_as_experimental_and_synthetic(app, world, student):
    html = get(student, "/intelligence/student")
    t = text(html)
    assert "support priority" in t and "Estimated risk probability:" in t and "Experimental" in t
    assert "synthetic" in t.lower() and "not a judgment of ability" in t and "not been validated on real students" in t
    assert "Model:" in t and "not an explanation of the model" in t
    assert "shap" not in html.lower()                                                       # rule-based signals are never called SHAP
    assert "Signals to review" in t and "Suggested next steps" in t
    assert "Quizzes taken" in t and "Average score" in t and "20.0%" in t


def test_insights_are_personal_and_rule_based_signals_use_the_students_numbers(app, world, student):
    t = text(get(student, "/intelligence/student"))
    assert "Low average quiz score" in t and "Review the latest lesson and retake its quiz." in t
    sam = client_as(app, "sam@home.org", "student")
    assert "Not enough data yet" in get(sam, "/intelligence/student")


# ------------------------------------------------------------------ cross-cutting: auth, CSP, a11y, scripts

@pytest.mark.parametrize("path", STUDENT_PAGES + ["/student/topic/{t}", "/student/quiz/{t}", "/student/result/{a}"])
def test_student_pages_are_csp_safe_accessible_and_self_contained(app, world, student, path):
    path = path.format(t=world["topic"], a=world["attempt"])
    r = student.get(path)
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    nonce = re.search(r"'nonce-([^']+)'", r.headers["Content-Security-Policy"])[1]
    page = parse(html)
    assert all(s.get("nonce") == nonce for s in page.inline_scripts)
    assert not re.search(r"\son[a-z]+\s*=", html, re.I) and "<style" not in html.lower() and "javascript:" not in html.lower()
    symbols = set(re.findall(r'<symbol id="([^"]+)"', html))
    assert page.uses and all(u[1:] in symbols for u in page.uses)
    assert all('aria-hidden="true"' in t for t in re.findall(r'<svg class="icon[^>]*>', html))
    assert page.bad_li == 0 and html.count("<h1") == 1 and 'id="main-content"' in html
    assert "<img" not in html and not re.search(r'src="https?://(?!cdn\.jsdelivr\.net)', html)
    assert all(h.startswith(("/", "https://example.org")) or h.startswith("#") for h in re.findall(r'href="([^"]+)"', html) if not h.startswith("https://cdn") and "fonts.googleapis" not in h)


def test_student_script_loads_only_where_needed_and_is_safe(app, world, student):
    assert "js/student.js" in get(student, f"/student/quiz/{world['topic']}") and "js/student.js" in get(student, "/student/progress")
    for p in ("/student/dashboard", "/student/doubt", "/intelligence/student", f"/student/result/{world['attempt']}"):
        assert "js/student.js" not in get(student, p), p
    import shutil, subprocess
    js = (ROOT / "static/js/student.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "document.write", "new Function", "fetch(", "XMLHttpRequest", "localStorage"):
        assert banned not in js, banned
    assert "window.Chart" in js and "textContent" in js and "is-error" in js                 # graceful fallback if Chart.js is blocked
    if shutil.which("node"):
        assert subprocess.run(["node", "--check", str(ROOT / "static/js/student.js")], capture_output=True).returncode == 0


def test_students_still_cannot_reach_teacher_pages_or_each_others_data(app, world, student):
    for p in ("/teacher/dashboard", "/teacher/analytics", "/intelligence/teacher"):
        assert student.get(p).status_code == 302
    for p in STUDENT_PAGES:
        assert app.test_client().get(p).status_code == 302


def test_no_fabricated_content_in_student_templates():
    for name in ("dashboard", "doubt", "progress", "quiz", "result", "topic"):
        src = (ROOT / "templates/student" / f"{name}.html").read_text().lower()
        for banned in ("streak", "leaderboard", "rank", "badge earned", "xp", "trending", "class average", "top ", "mock"):
            assert banned not in src, (name, banned)
    insights = (ROOT / "templates/intelligence/student.html").read_text().lower()
    assert "shap" not in insights and "accuracy" not in insights and "auc" not in insights


def test_status_is_never_conveyed_by_colour_alone():
    macros = (ROOT / "templates/components/student_macros.html").read_text()
    for label in ("Passed", "Needs review", "Ready for quiz", "Quiz not ready", "Resolved", "Reviewed"):
        assert label in macros
    assert macros.count('<svg class="icon" aria-hidden="true">') >= 6
    css = (ROOT / "static/css/style.css").read_text()
    assert "prefers-reduced-motion" in css and ".choice:has(input:focus-visible)" in css


def test_student_css_has_no_infinite_animation_or_remote_urls():
    css = (ROOT / "static/css/student.css").read_text()
    assert "infinite" not in css and "@import" not in css and not re.search(r"url\(\s*['\"]?https?:", css)
