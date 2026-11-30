"""Referential-integrity helpers: what student history depends on a topic or question.

Deletion policy (see docs/DELETION_POLICY.md): teachers may delete only content that no student has
interacted with. Anything with student history is protected; topics can be deactivated instead.
Queries are plain COUNTs expressed through the ORM, so they run unchanged on SQLite and PostgreSQL.
"""
from sqlalchemy import func

from models import db
from models.models import Doubt, LearningActivity, QuizAnswer, QuizAttempt, QuizQuestion


def topic_history_queries(topic_id):
    """COUNT queries for every kind of student history attached to a topic."""
    count = lambda col: db.session.query(func.count(col))  # noqa: E731
    return {
        "quiz attempt(s)": count(QuizAttempt.id).filter(QuizAttempt.topic_id == topic_id),
        "doubt(s)": count(Doubt.id).filter(Doubt.topic_id == topic_id),
        "learning activity record(s)": count(LearningActivity.id).filter(LearningActivity.topic_id == topic_id),
        # answers that point at this topic's questions (normally covered by attempts; checked for safety)
        "recorded quiz answer(s)": count(QuizAnswer.id)
        .join(QuizQuestion, QuizAnswer.question_id == QuizQuestion.id)
        .filter(QuizQuestion.topic_id == topic_id),
    }


def topic_history(topic_id):
    """{label: n} for every kind of history that exists (empty dict = safe to delete)."""
    found = {label: q.scalar() for label, q in topic_history_queries(topic_id).items()}
    return {label: n for label, n in found.items() if n}


def question_answer_query(question_id):
    return db.session.query(func.count(QuizAnswer.id)).filter(QuizAnswer.question_id == question_id)


def question_answer_count(question_id):
    return question_answer_query(question_id).scalar()
