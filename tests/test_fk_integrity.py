"""Phase 2 / Step 4: foreign-key correctness, deletion policy, topic_id validation, inactive topics.

Every test runs with SQLite foreign keys ENFORCED (the application enables PRAGMA foreign_keys=ON for
SQLite by default), which mimics PostgreSQL. After each scenario `PRAGMA foreign_key_check` must be empty.
Databases are temporary files; nothing here touches the developer's database.db.
No live PostgreSQL server was used: PostgreSQL compatibility is checked by compiling queries only.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

import routes.teacher as teacher_routes
from app import create_app
from models import db
from models.models import (Doubt, LearningActivity, QuizAnswer, QuizAttempt, QuizQuestion, Topic, User)
from services.integrity import question_answer_query, topic_history, topic_history_queries

PW = "password1"


# ------------------------------------------------------------------ fixtures / helpers

@pytest.fixture
def app(tmp_path):
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": f"sqlite:///{tmp_path / 'fk.db'}"})
    with app.app_context():
        db.create_all()
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def add_user(name, email, role):
    u = User(name=name, email=email, role=role)
    u.set_password(PW)
    db.session.add(u)
    db.session.commit()
    return u.id


def add_topic(title="Algebra", active=True, questions=10):
    t = Topic(title=title, description="d", objectives="o", is_active=active)
    db.session.add(t)
    db.session.commit()
    qids = []
    for i in range(questions):
        q = QuizQuestion(topic_id=t.id, question=f"q{i}", option_a="a", option_b="b", option_c="c",
                         option_d="d", correct_answer="A")
        db.session.add(q)
        db.session.flush()
        qids.append(q.id)
    db.session.commit()
    return t.id, qids


def add_attempt(student_id, topic_id, question_ids):
    a = QuizAttempt(student_id=student_id, topic_id=topic_id, score=len(question_ids), total_questions=len(question_ids),
                    percentage=100.0)
    db.session.add(a)
    db.session.flush()
    for qid in question_ids:
        db.session.add(QuizAnswer(attempt_id=a.id, question_id=qid, selected_answer="A", is_correct=True))
    db.session.commit()
    return a.id


def login(app, email, role):
    c = app.test_client()
    assert c.post("/login", data={"email": email, "password": PW, "role": role}).status_code == 302
    return c


@pytest.fixture
def world(app):
    """teacher, two students, an active topic with 10 questions, and one student's completed attempt."""
    with app.app_context():
        w = {"teacher": add_user("Teach", "teach@x.com", "teacher"),
             "s1": add_user("Student One", "s1@x.com", "student"),
             "s2": add_user("Student Two", "s2@x.com", "student")}
        w["topic"], w["qids"] = add_topic()
        w["attempt"] = add_attempt(w["s1"], w["topic"], w["qids"])
    w["teacher_client"] = login(app, "teach@x.com", "teacher")
    w["s1_client"] = login(app, "s1@x.com", "student")
    w["s2_client"] = login(app, "s2@x.com", "student")
    return w


def count(app, model):
    with app.app_context():
        return db.session.query(model).count()


def assert_no_orphans(app):
    with app.app_context():
        assert db.session.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert db.session.execute(text("PRAGMA foreign_key_check")).fetchall() == []


def page(resp):
    return resp.get_data(as_text=True)


# ------------------------------------------------------------------ foreign-key enforcement itself

def test_sqlite_foreign_keys_are_enforced_by_default(app):
    with app.app_context():
        assert db.session.execute(text("PRAGMA foreign_keys")).scalar() == 1
        uid = add_user("S", "s@x.com", "student")
        db.session.add(Doubt(student_id=uid, topic_id=9999, question="q", category="General", difficulty="Medium"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_foreign_key_enforcement_can_be_switched_off_explicitly(tmp_path):
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": f"sqlite:///{tmp_path / 'off.db'}",
                      "SQLITE_FOREIGN_KEYS": "false"})
    with app.app_context():
        assert db.session.execute(text("PRAGMA foreign_keys")).scalar() == 0
        db.engine.dispose()


# ------------------------------------------------------------------ question deletion

def test_unanswered_question_can_be_deleted(app, world):
    with app.app_context():
        t2, q2 = add_topic("Geometry")  # nobody has answered these
    c = world["teacher_client"]
    r = c.post(f"/teacher/quiz/question/delete/{q2[0]}", follow_redirects=True)
    assert r.status_code == 200 and "Question deleted" in page(r)
    with app.app_context():
        assert db.session.get(QuizQuestion, q2[0]) is None
        assert db.session.query(QuizQuestion).filter_by(topic_id=t2).count() == 9
    assert_no_orphans(app)


def test_answered_question_is_protected_and_history_preserved(app, world):
    before = (count(app, QuizQuestion), count(app, QuizAnswer), count(app, QuizAttempt))
    r = world["teacher_client"].post(f"/teacher/quiz/question/delete/{world['qids'][0]}", follow_redirects=True)
    assert r.status_code == 200
    assert "cannot be deleted" in page(r) and "students have answered it" in page(r) and "1 student" not in page(r)
    assert (count(app, QuizQuestion), count(app, QuizAnswer), count(app, QuizAttempt)) == before
    with app.app_context():
        a = db.session.get(QuizAttempt, world["attempt"])
        assert (a.score, a.total_questions, a.percentage) == (10, 10, 100.0)
        assert len(a.answers) == 10
    assert_no_orphans(app)
    # the student can still open the stored result
    assert world["s1_client"].get(f"/student/result/{world['attempt']}").status_code == 200


def test_orm_level_question_delete_with_answers_is_rejected_by_the_database(app, world):
    """Defence in depth: even code that bypasses the route cannot orphan answers."""
    with app.app_context():
        db.session.delete(db.session.get(QuizQuestion, world["qids"][0]))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.get(QuizQuestion, world["qids"][0]) is not None
    assert_no_orphans(app)


def test_deleting_nonexistent_question_is_404(world):
    assert world["teacher_client"].post("/teacher/quiz/question/delete/999999").status_code == 404


# ------------------------------------------------------------------ topic deletion

def test_topic_without_student_history_is_deleted_with_its_questions(app, world):
    with app.app_context():
        t2, q2 = add_topic("Empty topic")
    r = world["teacher_client"].post(f"/teacher/topics/delete/{t2}", follow_redirects=True)
    assert "deleted" in page(r)
    with app.app_context():
        assert db.session.get(Topic, t2) is None
        assert db.session.query(QuizQuestion).filter(QuizQuestion.id.in_(q2)).count() == 0
        # the other topic and the student's history are untouched
        assert db.session.get(Topic, world["topic"]) is not None
    assert_no_orphans(app)


def test_topic_with_quiz_attempts_is_protected(app, world):
    before = (count(app, Topic), count(app, QuizQuestion), count(app, QuizAttempt), count(app, QuizAnswer))
    r = world["teacher_client"].post(f"/teacher/topics/delete/{world['topic']}", follow_redirects=True)
    assert "cannot be deleted" in page(r) and "recorded activity" in page(r) and "Deactivate" in page(r) and "1 quiz attempt" not in page(r)
    assert (count(app, Topic), count(app, QuizQuestion), count(app, QuizAttempt), count(app, QuizAnswer)) == before
    assert_no_orphans(app)


def test_topic_with_only_doubts_is_protected(app, world):
    with app.app_context():
        t2, _ = add_topic("Doubts only", questions=0)
        db.session.add(Doubt(student_id=world["s1"], topic_id=t2, question="why?", category="General", difficulty="Medium"))
        db.session.commit()
    r = world["teacher_client"].post(f"/teacher/topics/delete/{t2}", follow_redirects=True)
    assert "cannot be deleted" in page(r) and "recorded activity" in page(r) and "1 doubt" not in page(r)
    with app.app_context():
        assert db.session.get(Topic, t2) is not None and db.session.query(Doubt).filter_by(topic_id=t2).count() == 1
    assert_no_orphans(app)


def test_topic_with_only_learning_activity_is_protected(app, world):
    with app.app_context():
        t2, _ = add_topic("Activity only", questions=0)
        db.session.add(LearningActivity(student_id=world["s1"], topic_id=t2, activity_type="topic_view"))
        db.session.commit()
    r = world["teacher_client"].post(f"/teacher/topics/delete/{t2}", follow_redirects=True)
    assert "cannot be deleted" in page(r) and "recorded activity" in page(r) and "1 learning activity" not in page(r)
    with app.app_context():
        assert db.session.get(Topic, t2) is not None
        assert db.session.query(LearningActivity).filter_by(topic_id=t2).count() == 1
    assert_no_orphans(app)


def test_protection_message_does_not_identify_students(app, world):
    r = world["teacher_client"].post(f"/teacher/topics/delete/{world['topic']}", follow_redirects=True)
    assert "Student One" not in page(r) and "s1@x.com" not in page(r)


def test_orm_level_topic_delete_never_silently_erases_student_history(app, world):
    """The ORM cascade no longer deletes doubts/attempts: the delete fails and nothing is lost."""
    with app.app_context():
        db.session.add(Doubt(student_id=world["s1"], topic_id=world["topic"], question="why?", category="General",
                             difficulty="Medium"))
        db.session.commit()
        db.session.delete(db.session.get(Topic, world["topic"]))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.query(Doubt).count() == 1
        assert db.session.query(QuizAttempt).count() == 1
        assert db.session.query(QuizAnswer).count() == 10
    assert_no_orphans(app)


def test_history_created_between_check_and_delete_is_caught_by_the_database(app, world, monkeypatch):
    """Race: the pre-check says 'no history' but a doubt exists -> IntegrityError is handled gracefully."""
    with app.app_context():
        t2, _ = add_topic("Racy", questions=0)
        db.session.add(Doubt(student_id=world["s1"], topic_id=t2, question="why?", category="General", difficulty="Medium"))
        db.session.commit()
    monkeypatch.setattr(teacher_routes, "topic_history", lambda _id: {})
    r = world["teacher_client"].post(f"/teacher/topics/delete/{t2}", follow_redirects=True)
    assert r.status_code == 200 and "now in use" in page(r)
    with app.app_context():
        assert db.session.get(Topic, t2) is not None and db.session.query(Doubt).filter_by(topic_id=t2).count() == 1
    assert_no_orphans(app)


def test_deactivating_is_the_supported_alternative_and_keeps_all_history(app, world):
    r = world["teacher_client"].post(f"/teacher/topics/edit/{world['topic']}",
                                     data={"title": "Algebra", "description": "d", "objectives": "o"},  # is_active omitted
                                     follow_redirects=True)
    assert r.status_code == 200
    with app.app_context():
        assert db.session.get(Topic, world["topic"]).is_active is False
        assert db.session.query(QuizAttempt).count() == 1 and db.session.query(QuizAnswer).count() == 10
    assert_no_orphans(app)


def test_deleting_nonexistent_topic_is_404_and_students_cannot_delete(app, world):
    assert world["teacher_client"].post("/teacher/topics/delete/999999").status_code == 404
    r = world["s1_client"].post(f"/teacher/topics/delete/{world['topic']}")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Topic, world["topic"]) is not None


# ------------------------------------------------------------------ topic_id validation

@pytest.mark.parametrize("bad", ["9999", "-1", "999999999999999999999999999999", "2147483648"])
def test_student_doubt_with_nonexistent_or_absurd_topic_id_is_rejected_cleanly(app, world, bad):
    r = world["s1_client"].post("/student/doubt", data={"topic_id": bad, "question": "what is x?"})
    assert r.status_code == 400 and "valid topic" in page(r)
    assert count(app, Doubt) == 0
    assert_no_orphans(app)


@pytest.mark.parametrize("bad", ["", "abc", "0", "1.5"])
def test_student_doubt_with_missing_or_malformed_topic_id_is_rejected(app, world, bad):
    r = world["s1_client"].post("/student/doubt", data={"topic_id": bad, "question": "what is x?"})
    assert r.status_code in (200, 400) and ("Please select a topic" in page(r) or "valid topic" in page(r))
    assert count(app, Doubt) == 0


def test_student_doubt_on_inactive_topic_is_rejected(app, world):
    with app.app_context():
        t2, _ = add_topic("Hidden", active=False)
    r = world["s1_client"].post("/student/doubt", data={"topic_id": t2, "question": "what is x?"})
    assert r.status_code == 400 and count(app, Doubt) == 0


def test_student_doubt_on_valid_topic_still_works_and_stays_anonymous(app, world):
    r = world["s1_client"].post("/student/doubt", data={"topic_id": world["topic"], "question": "What is a variable?"},
                                follow_redirects=True)
    assert r.status_code == 200 and "Your name is not shown to your teacher" in page(r) and count(app, Doubt) == 1
    assert_no_orphans(app)


@pytest.mark.parametrize("path", ["/teacher/quiz/999999", "/teacher/topics/edit/999999",
                                  "/teacher/quiz/99999999999999999999", "/teacher/topics/edit/99999999999999999999"])
def test_teacher_routes_with_nonexistent_topic_ids_are_404(world, path):
    assert world["teacher_client"].get(path).status_code == 404


def test_teacher_adding_question_to_nonexistent_topic_is_404_not_a_database_error(app, world):
    r = world["teacher_client"].post("/teacher/quiz/999999", data={
        "question": "q", "option_a": "a", "option_b": "b", "option_c": "c", "option_d": "d", "correct_answer": "A"})
    assert r.status_code == 404
    assert_no_orphans(app)


@pytest.mark.parametrize("value", ["999999", "99999999999999999999", "-5", "abc"])
def test_teacher_doubt_filter_with_bad_topic_id_does_not_error(world, value):
    r = world["teacher_client"].get(f"/teacher/doubts?topic_id={value}")
    assert r.status_code == 200


def test_absurd_ids_in_student_urls_are_404_not_500(world):
    big = "9" * 30
    for path in (f"/student/topic/{big}", f"/student/quiz/{big}", f"/student/result/{big}"):
        assert world["s1_client"].get(path).status_code == 404


# ------------------------------------------------------------------ inactive topics

@pytest.fixture
def inactive(app, world):
    with app.app_context():
        db.session.get(Topic, world["topic"]).is_active = False
        db.session.commit()
    return world


def test_students_cannot_open_inactive_topic_page(inactive):
    assert inactive["s2_client"].get(f"/student/topic/{inactive['topic']}").status_code == 404


def test_students_cannot_open_or_attempt_quiz_of_inactive_topic(app, inactive):
    c = inactive["s2_client"]
    assert c.get(f"/student/quiz/{inactive['topic']}").status_code == 404
    form = {f"question_{q}": "A" for q in inactive["qids"]}
    assert c.post(f"/student/quiz/{inactive['topic']}", data=form).status_code == 404
    assert count(app, QuizAttempt) == 1  # only the pre-existing attempt; none created


def test_inactive_topic_is_hidden_from_student_lists(inactive):
    c = inactive["s2_client"]
    assert "Algebra" not in page(c.get("/student/dashboard"))
    assert "Algebra" not in page(c.get("/student/progress"))
    assert "Algebra" not in page(c.get("/student/doubt"))


def test_existing_results_of_inactive_topics_remain_accessible_to_their_owner_only(inactive):
    r = inactive["s1_client"].get(f"/student/result/{inactive['attempt']}")
    assert r.status_code == 200 and "Algebra" in page(r)
    assert inactive["s2_client"].get(f"/student/result/{inactive['attempt']}").status_code == 404


def test_teachers_can_still_manage_inactive_topics(inactive):
    assert inactive["teacher_client"].get(f"/teacher/quiz/{inactive['topic']}").status_code == 200
    assert inactive["teacher_client"].get(f"/teacher/topics/edit/{inactive['topic']}").status_code == 200


def test_reactivating_restores_student_access(app, inactive):
    inactive["teacher_client"].post(f"/teacher/topics/edit/{inactive['topic']}", data={
        "title": "Algebra", "description": "d", "objectives": "o", "is_active": "on"})
    assert inactive["s2_client"].get(f"/student/topic/{inactive['topic']}").status_code == 200
    assert inactive["s2_client"].get(f"/student/quiz/{inactive['topic']}").status_code == 200


def test_active_topic_quiz_flow_still_works_and_creates_no_orphans(app, world):
    c = world["s2_client"]
    form = {f"question_{q}": "A" for q in world["qids"]}
    r = c.post(f"/student/quiz/{world['topic']}", data=form)
    assert r.status_code == 302 and "/student/result/" in r.headers["Location"]
    assert c.get(r.headers["Location"]).status_code == 200
    assert count(app, QuizAttempt) == 2 and count(app, QuizAnswer) == 20
    assert_no_orphans(app)


@pytest.mark.parametrize("bad", ["Z", "AB", "a", "1", ""])
def test_quiz_rejects_invalid_answer_values(app, world, bad):
    form = {f"question_{q}": "A" for q in world["qids"]}
    form[f"question_{world['qids'][0]}"] = bad
    r = world["s2_client"].post(f"/student/quiz/{world['topic']}", data=form)
    assert r.status_code == 200 and "answer all 10 questions" in page(r)
    assert count(app, QuizAttempt) == 1 and count(app, QuizAnswer) == 10


# ------------------------------------------------------------------ PostgreSQL compatibility (no live server)

def test_over_length_inputs_are_rejected_before_they_can_fail_on_postgresql(app, world):
    t = world["teacher_client"]
    r = t.post("/teacher/topics/create", data={"title": "x" * 201, "description": "d"})
    assert r.status_code == 400 and "at most 200" in page(r)
    r = t.post("/teacher/topics/create", data={"title": "ok", "description": "d", "video_url": "http://x/" + "a" * 500})
    assert r.status_code == 400 and "at most 500" in page(r)
    r = t.post(f"/teacher/quiz/{world['topic']}", data={"question": "q", "option_a": "a" * 301, "option_b": "b",
               "option_c": "c", "option_d": "d", "correct_answer": "A"}, follow_redirects=True)
    assert "at most 300" in page(r)
    r = world["teacher_client"].post(f"/teacher/topics/edit/{world['topic']}",
                                     data={"title": "y" * 201, "description": "d", "objectives": "o", "is_active": "on"})
    assert r.status_code == 400 and "at most 200" in page(r)
    with app.app_context():
        assert db.session.get(Topic, world["topic"]).title == "Algebra"  # unchanged
        assert db.session.query(Topic).filter(Topic.title.like("x%")).count() == 0
    anon = app.test_client()
    r = anon.post("/signup", data={"name": "n", "email": "e" * 121 + "@x.com", "password": PW,
                                   "confirm_password": PW, "role": "student"})
    assert r.status_code == 400 and "at most 120" in page(r)
    # boundary values are accepted
    ok = t.post("/teacher/topics/create", data={"title": "x" * 200, "description": "d"})
    assert ok.status_code == 302


def test_integrity_queries_compile_for_postgresql(app):
    pg = postgresql.dialect()
    with app.app_context():
        queries = list(topic_history_queries(1).values()) + [question_answer_query(1)]
        assert len(queries) == 5
        for q in queries:
            sql = str(q.statement.compile(dialect=pg))
            assert sql.upper().startswith("SELECT COUNT(")


def test_topic_history_helper_reports_each_kind(app, world):
    with app.app_context():
        assert topic_history(world["topic"]) == {"quiz attempt(s)": 1, "recorded quiz answer(s)": 10}
        t2, _ = add_topic("none", questions=0)
        assert topic_history(t2) == {}


def test_orm_cascades_only_remove_teacher_content():
    cascades = {r.key: r.cascade for r in Topic.__mapper__.relationships}
    assert cascades["questions"].delete and cascades["questions"].delete_orphan
    assert not cascades["doubts"].delete and not cascades["attempts"].delete
    assert QuizAttempt.__mapper__.relationships["answers"].cascade.delete  # answers belong to their attempt


def test_integrity_error_safety_net_returns_409_and_rolls_back(app):
    @app.get("/_boom")
    def _boom():
        raise IntegrityError("stmt", {}, Exception("constraint"))

    r = app.test_client().get("/_boom")
    assert r.status_code == 409 and "conflicts with existing data" in page(r)
