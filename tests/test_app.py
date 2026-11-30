"""
Basic smoke tests for the Smart Student Learning Monitoring System.
Run with: python -m pytest tests/ -v
(or: python -m unittest tests.test_app -v)
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app import create_app
from models import db
from models.models import User, Topic, QuizQuestion, Doubt
from services.doubt_classifier import classify


class SmartLearningMonitorTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app.config["WTF_CSRF_ENABLED"] = False
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # ---------- Platform health ----------
    def test_health_endpoint_checks_database(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "status": "ok", "database": "connected"
        })

    # ---------- Auth ----------
    def test_student_signup(self):
        resp = self.client.post("/signup", data={
            "name": "Test Student", "email": "s1@test.com",
            "password": "password1", "confirm_password": "password1",
            "role": "student",
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            self.assertIsNotNone(User.query.filter_by(email="s1@test.com").first())

    def test_public_teacher_signup_can_be_disabled(self):
        self.app.config["ALLOW_PUBLIC_TEACHER_SIGNUP"] = False
        response = self.client.post("/signup", data={
            "name": "Blocked Teacher", "email": "blocked-teacher@test.com",
            "password": "password1", "confirm_password": "password1",
            "role": "teacher",
        })
        self.assertEqual(response.status_code, 403)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(email="blocked-teacher@test.com").first())

    def test_teacher_signup(self):
        resp = self.client.post("/signup", data={
            "name": "Test Teacher", "email": "t1@test.com",
            "password": "password1", "confirm_password": "password1",
            "role": "teacher",
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            user = User.query.filter_by(email="t1@test.com").first()
            self.assertEqual(user.role, "teacher")

    def test_login_wrong_password(self):
        self.client.post("/signup", data={
            "name": "A", "email": "a@test.com", "password": "correctpw",
            "confirm_password": "correctpw", "role": "student",
        })
        self.client.post("/logout")
        resp = self.client.post("/login", data={
            "email": "a@test.com", "password": "wrongpw", "role": "student",
        }, follow_redirects=True)
        self.assertIn(b"Invalid email or password", resp.data)

    def test_student_cannot_access_teacher_dashboard(self):
        self.client.post("/signup", data={
            "name": "Stu", "email": "stu@test.com", "password": "password1",
            "confirm_password": "password1", "role": "student",
        })
        resp = self.client.get("/teacher/dashboard", follow_redirects=True)
        self.assertIn(b"log in as a teacher", resp.data.lower())

    # ---------- Doubt classification ----------
    def test_doubt_classifier_programming(self):
        cat, diff = classify("I get an error in my python function, code doesn't run.")
        self.assertEqual(cat, "Programming")

    def test_doubt_classifier_calculation(self):
        cat, diff = classify("How do I calculate the percentage using this formula?")
        self.assertEqual(cat, "Calculation")

    def test_doubt_classifier_default_general(self):
        cat, diff = classify("hello there")
        self.assertEqual(cat, "General")

    # ---------- Doubt anonymity ----------
    def test_doubt_submission_is_anonymous_in_response(self):
        with self.app.app_context():
            teacher = User(name="T", email="teach@test.com", role="teacher")
            teacher.set_password("password1")
            student = User(name="Secret Student", email="hidden@test.com", role="student")
            student.set_password("password1")
            topic = Topic(title="Topic A", description="desc")
            db.session.add_all([teacher, student, topic])
            db.session.commit()

        self.client.post("/login", data={
            "email": "hidden@test.com", "password": "password1", "role": "student",
        }, follow_redirects=True)  # consume the "Welcome back, Secret Student" flash
        with self.app.app_context():
            topic_id = Topic.query.first().id
        self.client.post("/student/doubt", data={
            "topic_id": topic_id, "question": "What is overfitting?",
        }, follow_redirects=True)
        self.client.post("/logout", follow_redirects=True)

        self.client.post("/login", data={
            "email": "teach@test.com", "password": "password1", "role": "teacher",
        }, follow_redirects=True)
        resp = self.client.get("/teacher/doubts")
        self.assertNotIn(b"Secret Student", resp.data)
        self.assertNotIn(b"hidden@test.com", resp.data)

    # ---------- Quiz scoring ----------
    def test_quiz_requires_all_questions(self):
        with self.app.app_context():
            student = User(name="Q", email="quiz@test.com", role="student")
            student.set_password("password1")
            topic = Topic(title="Topic B", description="desc")
            db.session.add_all([student, topic])
            db.session.commit()
            for i in range(10):
                db.session.add(QuizQuestion(
                    topic_id=topic.id, question=f"Q{i}",
                    option_a="a", option_b="b", option_c="c", option_d="d",
                    correct_answer="A",
                ))
            db.session.commit()
            topic_id = topic.id

        self.client.post("/login", data={
            "email": "quiz@test.com", "password": "password1", "role": "student",
        })
        resp = self.client.post(f"/student/quiz/{topic_id}", data={}, follow_redirects=True)
        self.assertIn(b"answer all 10 questions", resp.data.lower())


if __name__ == "__main__":
    unittest.main()
