"""Phase 5: teacher pages (topics, topic form, quiz management, doubts, analytics, dashboard) behave and stay accessible."""
import re

import pytest

from models import db
from models.models import Doubt, QuizQuestion, Topic
from tests.test_app_shell import parse
from tests.test_security import add_topic, app, client_as, post, seed_world, student, teacher, world  # noqa: F401

TEACHER_PAGES = ["/teacher/dashboard", "/teacher/topics", "/teacher/topics/create", "/teacher/topics/edit/{t}",
                 "/teacher/quiz/{t}", "/teacher/doubts", "/teacher/analytics", "/teacher/analytics/topic/{t}", "/intelligence/teacher"]


def html_of(c, path):
    r = c.get(path)
    assert r.status_code == 200, path
    return r.get_data(as_text=True)


@pytest.mark.parametrize("path", TEACHER_PAGES)
def test_every_teacher_page_is_structurally_sound(world, teacher, path):
    html = html_of(teacher, path.format(t=world["topic"]))
    assert html.count("<h1") == 1 and 'id="main-content"' in html
    assert "<style" not in html.lower() and not re.search(r"\son[a-z]+\s*=", html, re.I)
    assert all('aria-hidden="true"' in m for m in re.findall(r'<svg class="icon[^>]*>', html))
    ids = set(re.findall(r'\sid="([^"]+)"', html))
    for ref in re.findall(r'<label[^>]*\sfor="([^"]+)"', html):
        assert ref in ids, (path, ref)
    for table in re.findall(r"<table.*?</table>", html, re.S):
        assert "<caption" in table and 'scope="col"' in table, path


def test_dashboard_status_column_is_present_and_unclipped(world, teacher):
    html = html_of(teacher, "/teacher/dashboard")
    row = re.search(r"<tbody>.*?</tbody>", html[html.index("names hidden") if "names hidden" in html else html.index("timing hidden"):], re.S)[0]
    assert 'data-label="Status"' in row and "status-chip" in row and "New" in row
    css = open("static/css/style.css").read()
    assert ".cell-status" in css and "white-space: nowrap" in css


def test_dashboard_kpis_match_the_database(app, world, teacher):
    html = html_of(teacher, "/teacher/dashboard")
    assert "Doubts awaiting review" in html and '<div class="kpi-value num">1</div>' in html     # one New doubt
    assert "Withheld" in html                                                                      # only 2 students in the fixture


def test_doubt_status_update_works_and_returns_to_the_same_filtered_view(app, world, teacher):
    r = post(teacher, f"/teacher/doubts/{world['doubt']}/status",
             {"status": "Resolved", "f_status": "New", "f_category": "Concept", "f_topic_id": str(world["topic"])})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert loc.startswith("/teacher/doubts?") and "status=New" in loc and f"topic_id={world['topic']}" in loc
    with app.app_context():
        assert db.session.get(Doubt, world["doubt"]).status == "Resolved"


def test_doubt_status_rejects_unknown_values_and_malicious_redirect_fields(app, world, teacher):
    r = post(teacher, f"/teacher/doubts/{world['doubt']}/status", {"status": "Deleted", "f_status": "//evil.example", "f_q": "<script>"})
    assert r.status_code == 302 and "evil" not in r.headers["Location"] and r.headers["Location"].startswith("/teacher/doubts")
    assert "status=" not in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Doubt, world["doubt"]).status == "New"
    assert post(teacher, "/teacher/doubts/99999/status", {"status": "New"}).status_code == 404


def test_doubt_search_and_filters(app, world, teacher):
    with app.app_context():
        db.session.add(Doubt(student_id=world["s2"], topic_id=world["topic"], question="100% sure about_this", category="General", difficulty="Easy", status="Resolved"))
        db.session.commit()
    assert "I do not get x" in html_of(teacher, "/teacher/doubts?q=get")
    only = html_of(teacher, "/teacher/doubts?q=get")
    assert "100% sure" not in only
    assert "100% sure" in html_of(teacher, "/teacher/doubts?q=100%25")          # % is literal, not a wildcard
    assert "I do not get x" not in html_of(teacher, "/teacher/doubts?q=%25")    # a lone % matches only text containing %
    assert "I do not get x" not in html_of(teacher, "/teacher/doubts?q=get_x")  # _ is literal too
    assert "No doubts match these filters" in html_of(teacher, "/teacher/doubts?status=Resolved&category=Concept")
    assert "100% sure" in html_of(teacher, "/teacher/doubts?status=Resolved")
    assert "No doubts match" in html_of(teacher, "/teacher/doubts?q=zzzz")
    assert teacher.get("/teacher/doubts?topic_id=abc&status=Nope&difficulty=%27%22").status_code == 200


def test_doubt_filter_values_are_never_reflected_unescaped(world, teacher):
    html = html_of(teacher, "/teacher/doubts?q=%22%3E%3Cscript%3Ealert(1)%3C/script%3E")
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html


def test_topics_search_and_status_filter(app, world, teacher):
    add_topic(app, "Geometry", active=False, questions=0)
    assert "Geometry" not in html_of(teacher, "/teacher/topics?status=active")
    assert "Geometry" in html_of(teacher, "/teacher/topics?status=inactive") and "Algebra" not in html_of(teacher, "/teacher/topics?status=inactive")
    assert "Geometry" in html_of(teacher, "/teacher/topics?q=geo") and "Algebra" not in html_of(teacher, "/teacher/topics?q=geo")
    assert "No topics match" in html_of(teacher, "/teacher/topics?q=nothing%25")
    assert teacher.get("/teacher/topics?status=bogus").status_code == 200


def test_topic_creation_keeps_typed_values_on_error_and_validates(app, world, teacher):
    r = post(teacher, "/teacher/topics/create", {"title": "Keep me", "description": "", "video_url": "javascript:alert(1)"})
    html = r.get_data(as_text=True)
    assert "required" in html.lower() and 'value="Keep me"' in html
    r = post(teacher, "/teacher/topics/create", {"title": "T" * 500, "description": "d"})
    assert r.status_code == 400 and "Title" in r.get_data(as_text=True)
    r = post(teacher, "/teacher/topics/create", {"title": "Fresh", "description": "d", "video_url": "javascript:alert(1)"})
    assert r.status_code == 400 and 'value="Fresh"' in r.get_data(as_text=True)
    r = post(teacher, "/teacher/topics/create", {"title": "Fresh", "description": "d"})
    assert r.status_code == 302 and "/teacher/quiz/" in r.headers["Location"]


def test_topic_edit_updates_and_toggles_active(app, world, teacher):
    r = post(teacher, f"/teacher/topics/edit/{world['topic']}", {"title": "Algebra 2", "description": "d"})
    assert r.status_code == 302
    with app.app_context():
        t = db.session.get(Topic, world["topic"])
        assert t.title == "Algebra 2" and t.is_active is False       # unchecked box = inactive (existing behaviour)
    assert "Inactive" in html_of(teacher, "/teacher/topics")
    r = post(teacher, f"/teacher/topics/edit/{world['topic']}", {"title": "", "description": "d"})
    assert "required" in r.get_data(as_text=True).lower()


def test_delete_topic_with_history_is_protected_and_message_has_no_counts(app, world, teacher):
    r = post(teacher, f"/teacher/topics/delete/{world['topic']}", follow_redirects=True)
    text = r.get_data(as_text=True)
    assert "cannot be deleted" in text and not re.search(r"\(\d+ ", text)
    with app.app_context():
        assert db.session.get(Topic, world["topic"]) is not None


def test_quiz_management_add_validate_limit_and_delete(app, world, teacher):
    t2 = add_topic(app, "Empty", questions=0)
    good = {"question": "2+2?", "option_a": "3", "option_b": "4", "option_c": "5", "option_d": "6", "correct_answer": "b"}
    assert post(teacher, f"/teacher/quiz/{t2}", good).status_code == 302
    with app.app_context():
        q = QuizQuestion.query.filter_by(topic_id=t2).one()
        assert q.correct_answer == "B"
    page = html_of(teacher, f"/teacher/quiz/{t2}")
    assert "1 of 10 questions" in page and "Correct answer" in page and 'role="progressbar"' in page
    bad = post(teacher, f"/teacher/quiz/{t2}", {**good, "correct_answer": "Z"}, follow_redirects=True).get_data(as_text=True)
    assert "select the correct answer" in bad
    assert "10 questions" in html_of(teacher, f"/teacher/quiz/{world['topic']}") and "already has 10" in html_of(teacher, f"/teacher/quiz/{world['topic']}")
    r = post(teacher, f"/teacher/quiz/{world['topic']}", good, follow_redirects=True)
    assert "already has 10" in r.get_data(as_text=True)
    with app.app_context():
        qid = QuizQuestion.query.filter_by(topic_id=t2).one().id
    assert post(teacher, f"/teacher/quiz/question/delete/{qid}").status_code == 302
    with app.app_context():
        assert QuizQuestion.query.filter_by(topic_id=t2).count() == 0


def test_answered_question_cannot_be_deleted_and_message_has_no_count(app, world, teacher):
    from models.models import QuizAnswer
    with app.app_context():
        db.session.add(QuizAnswer(attempt_id=world["attempt"], question_id=world["question"], selected_answer="B", is_correct=False))
        db.session.commit()
    r = post(teacher, f"/teacher/quiz/question/delete/{world['question']}", follow_redirects=True).get_data(as_text=True)
    assert "cannot be deleted" in r and not re.search(r"\d+ student", r)


def test_empty_states(app):
    app = __import__("tests.test_security", fromlist=["x"]).make_app()
    __import__("tests.test_security", fromlist=["x"]).add_user(app, "Terry", "terry@school.org", "teacher")
    t = client_as(app, "terry@school.org", "teacher")
    assert "No topics yet" in html_of(t, "/teacher/topics")
    assert "No doubts submitted yet" in html_of(t, "/teacher/doubts")
    d = html_of(t, "/teacher/dashboard")
    assert "No doubts submitted yet" in d and "Withheld" in d and "protect student privacy" in d


def test_charts_use_data_attributes_and_the_external_script_only(world, teacher):
    js = open("static/js/teacher.js").read()
    assert "eval(" not in js and "innerHTML" not in js and "document.write" not in js
    html = html_of(teacher, "/teacher/dashboard")
    assert "js/teacher.js" in html and "new Chart(" not in html


def test_state_changing_teacher_routes_require_csrf(app, world, teacher):
    from tests.test_security import make_app  # noqa: F401
    for path in (f"/teacher/doubts/{world['doubt']}/status", f"/teacher/topics/delete/{world['topic']}",
                 f"/teacher/quiz/question/delete/{world['question']}"):
        r = teacher.post(path, data={"status": "Resolved"})
        assert r.status_code in (400, 403) or (r.status_code == 302 and "login" in r.headers["Location"]) or "csrf" in r.get_data(as_text=True).lower()
