"""Phase 9: small-cohort hardening of the teacher doubts views and personal-identifier guidance for students."""
import re
from datetime import datetime, timedelta

import pytest

from models import db
from models.models import Doubt
from services import doubt_privacy
from tests.test_security import add_topic, add_user, client_as, make_app, post


def world(n_students):
    app = make_app()
    add_user(app, "Terry Teacher", "t@school.org", "teacher")
    sids = [add_user(app, f"Student Name {i}", f"s{i}@home.org", "student") for i in range(n_students)]
    tid = add_topic(app, "Algebra")
    base = datetime(2026, 11, 18, 14, 37, 12)          # a Wednesday, with a time of day
    with app.app_context():
        for i, sid in enumerate(sids):
            db.session.add(Doubt(student_id=sid, topic_id=tid, question=f"doubt number {i} zebra", category="Conceptual",
                                 difficulty="Easy", status="New", created_at=base + timedelta(hours=i * 7)))
        db.session.commit()
    return app, client_as(app, "t@school.org", "teacher"), sids


def doubt_html(client, q=""):
    return client.get("/teacher/doubts" + q).get_data(as_text=True)


# ------------------------------------------------------------------ small class: no timing at all

@pytest.mark.parametrize("n", [1, 2, 4])
def test_small_class_shows_no_timing_and_no_date_filter(n):
    _, t, _ = world(n)
    html = doubt_html(t)
    assert "doubt number 0 zebra" in html
    assert "Week of" not in html and "18 Nov" not in html and "14:37" not in html and "2026-11-18" not in html
    assert 'name="from"' not in html and 'name="to"' not in html and 'scope="col">Week' not in html
    assert "submission times are hidden" in html


def test_small_class_ignores_date_parameters_and_leaks_nothing():
    _, t, _ = world(3)
    with_dates = doubt_html(t, "?from=2026-11-18&to=2026-11-18")
    assert with_dates.count("zebra") == 3           # filter ignored, so it cannot isolate a day
    assert "Start date" not in with_dates


def test_small_class_order_is_not_submission_order():
    app, t, sids = world(4)
    with app.app_context():                          # make time order differ from alphabetical order
        for d, text in zip(Doubt.query.order_by(Doubt.created_at).all(), ["d", "c", "b", "a"]):
            d.question = f"{text} zebra"
        db.session.commit()
    html = doubt_html(t)
    order = re.findall(r'cell-text">([a-d]) zebra', html)
    assert order == ["a", "b", "c", "d"]             # alphabetical, the reverse of both newest- and oldest-first


def test_small_class_dashboard_hides_timing_label_and_order():
    _, t, _ = world(3)
    html = t.get("/teacher/dashboard").get_data(as_text=True)
    assert "timing hidden in a small class" in html and "Recent doubts" not in html


# ------------------------------------------------------------------ class at the threshold: weekly resolution only

def test_threshold_class_shows_week_not_day_or_time():
    _, t, _ = world(5)
    html = doubt_html(t)
    assert "Week of 16 Nov 2026" in html                   # Monday of the week of Wed 18 Nov
    assert "18 Nov" not in html and "14:37" not in html and "19 Nov" not in html
    assert 'name="from"' in html and "newest first" in html


def test_date_filter_snaps_to_whole_weeks():
    _, t, _ = world(6)
    # Day-level request for 18 Nov returns the same set as the whole week, so a single day cannot be isolated.
    day = doubt_html(t, "?from=2026-11-18&to=2026-11-18")
    week = doubt_html(t, "?from=2026-11-16&to=2026-11-22")
    assert day.count("zebra") == week.count("zebra") == 6
    assert doubt_html(t, "?from=2026-11-23&to=2026-11-23").count("zebra") == 0
    assert doubt_html(t, "?from=2026-11-12&to=2026-11-15").count("zebra") == 0      # Sunday before the week


def test_snap_helper():
    from datetime import date
    assert doubt_privacy.snap_to_weeks(date(2026, 11, 18), date(2026, 11, 18)) == (date(2026, 11, 16), date(2026, 11, 22))
    assert doubt_privacy.snap_to_weeks(None, None) == (None, None)


def test_status_update_row_labels_do_not_expose_sequential_ids():
    _, t, _ = world(5)
    html = doubt_html(t)
    assert re.search(r"Status for doubt 1<", html) and not re.search(r"Status for doubt \d{2,}", html)


def test_doubts_page_makes_no_anonymity_claim():
    _, t, _ = world(5)
    html = doubt_html(t)
    assert "not anonymous" in html and "Anonymous Doubts" not in html


def test_no_student_identity_in_teacher_doubt_views():
    _, t, _ = world(6)
    for path in ("/teacher/doubts", "/teacher/dashboard"):
        html = t.get(path).get_data(as_text=True)
        assert "Student Name" not in html and "@home.org" not in html


def test_doubt_status_update_still_works_and_keeps_filters():
    app, t, _ = world(6)
    with app.app_context():
        did = Doubt.query.first().id
    r = post(t, f"/teacher/doubts/{did}/status", {"status": "Resolved", "f_category": "Conceptual"})
    assert r.status_code == 302 and "category=Conceptual" in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Doubt, did).status == "Resolved"


# ------------------------------------------------------------------ student guidance and identifier refusal

def student_world():
    app = make_app()
    add_user(app, "Sally Student", "s@home.org", "student")
    tid = add_topic(app, "Algebra")
    return app, client_as(app, "s@home.org", "student"), tid


def test_student_form_gives_honest_privacy_guidance():
    _, s, _ = student_world()
    html = s.get("/student/doubt").get_data(as_text=True)
    assert "not fully anonymous" in html and "Ask your doubt anonymously" not in html
    assert "phone numbers" in html and "email addresses" in html


@pytest.mark.parametrize("text", ["email me at sally.s@home.org please", "call 98765 43210 now", "my number is +91-98765-43210", "(555) 123-4567 is my cell"])
def test_identifiers_refused_and_text_preserved(text):
    app, s, tid = student_world()
    r = post(s, "/student/doubt", {"topic_id": tid, "question": text})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Please check your doubt" in html and "Please check your doubt" in html
    assert text.split()[0] in html                                   # typed text kept in the form
    with app.app_context():
        assert Doubt.query.count() == 0                              # nothing stored


def test_phone_like_number_can_be_confirmed_but_email_cannot():
    app, s, tid = student_world()
    ok = post(s, "/student/doubt", {"topic_id": tid, "question": "why is 12345678901 prime?", "allow_numbers": "1"})
    assert ok.status_code == 302
    bad = post(s, "/student/doubt", {"topic_id": tid, "question": "a@b.co 12345678901", "allow_numbers": "1"})
    assert bad.status_code == 400
    with app.app_context():
        assert Doubt.query.count() == 1


@pytest.mark.parametrize("text", ["What is 2+2 and 3*4?", "Solve x^2 = 144 for x", "The year 2026 and 1.5 ratio", "step 1234 of 56789 done"])
def test_ordinary_maths_text_not_flagged(text):
    assert doubt_privacy.personal_identifiers(text) == []
    app, s, tid = student_world()
    assert post(s, "/student/doubt", {"topic_id": tid, "question": text}).status_code == 302


def test_no_data_model_change_for_doubts():
    cols = {c.name for c in Doubt.__table__.columns}
    assert cols == {"id", "student_id", "topic_id", "question", "category", "difficulty", "status", "created_at"}
