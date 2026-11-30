"""Teacher-facing descriptive intelligence computed from the live database.

Privacy: every aggregate returned here is subject to small-group suppression (``MIN_COHORT_SIZE``, default 5).
No function returns a name, email, id or feature vector. See docs/SECURITY.md ("Small-group privacy").
"""
from collections import Counter

from flask import current_app

from models import db
from models.models import User, Topic, Doubt, QuizAttempt
from services.ml.predict import predict_student_risk
from services.privacy import merge_small_groups, min_cohort  # noqa: F401  (re-exported for callers and tests)

LEVELS = ("High", "Medium", "Low")  # ordinal order, used when merging small groups


def student_count():
    return User.query.filter_by(role="student").count()


def _notice(minimum):
    # Static text (independent of the data) so the wording itself cannot leak anything.
    return (f"Statistics that would describe fewer than {minimum} students are not shown. "
            f"Risk levels with fewer than {minimum} students are combined with a neighbouring level.")


def class_overview():
    """Class-level aggregates only. Per-student predictions are computed but never returned."""
    minimum = min_cohort()
    students = User.query.filter_by(role="student").all()
    base = {"min_cohort_size": minimum, "notice": _notice(minimum)}
    if len(students) < minimum:
        # Identical for 0, 1, ... minimum-1 students: the real size is not revealed either.
        return {**base, "suppressed": True, "student_count": None, "at_risk_count": None,
                "risk_groups": [], "signals": []}
    risks = [predict_student_risk(s.id) for s in students]
    levels = Counter(r["risk_level"] for r in risks)
    groups = merge_small_groups({k: levels.get(k, 0) for k in LEVELS}, minimum)
    signals = Counter(e["label"] for r in risks for e in r["explanations"])
    high = next((g["count"] for g in groups if g["levels"] == ["High"]), None)
    return {**base, "suppressed": False, "student_count": len(students), "at_risk_count": high,
            "risk_groups": groups,
            "signals": [{"label": k, "count": v} for k, v in signals.most_common() if v >= minimum]}


def topic_intelligence():
    minimum = min_cohort()
    big_enough = student_count() >= minimum
    rows = []
    for t in Topic.query.filter_by(is_active=True).all():
        attempts = QuizAttempt.query.filter_by(topic_id=t.id).all() if big_enough else []
        if len({a.student_id for a in attempts}) >= minimum:
            rows.append({"topic": t.title, "attempts": len(attempts),
                         "average_score": round(sum(a.percentage for a in attempts) / len(attempts), 1)})
        else:
            rows.append({"topic": t.title, "attempts": None, "average_score": None})
    return rows


def doubt_intelligence():
    minimum = min_cohort()
    if student_count() < minimum:
        return []
    by_category = {}
    for d in Doubt.query.all():
        by_category.setdefault(d.category, []).append(d.student_id)
    return [{"category": k, "count": len(v)} for k, v in by_category.items() if len(set(v)) >= minimum]


def data_quality():
    """Volumes behind the statistics. Totals are sums of displayed segments only (privacy rule R2): quiz attempts cover
    topics with enough participants, and the doubt total is shown only when every category is displayed, so neither
    can be subtracted from the per-topic / per-category figures to recover a withheld group."""
    from services import analytics
    minimum = min_cohort()
    students = student_count()
    shown = students >= minimum
    attempts = doubts = None
    if shown:
        rows = analytics.topic_rows(students)
        displayed = [r for r in rows if not r["suppressed"]]
        attempts = sum(r["attempts"] for r in displayed) if displayed else None
        cats = analytics.doubt_categories(students)
        from collections import Counter
        per_cat = Counter(c for (c,) in db.session.query(Doubt.category).all())
        if per_cat and {r["category"] for r in cats["rows"]} == set(per_cat):
            doubts = sum(r["count"] for r in cats["rows"])
    return {"students": students if shown else None, "attempts": attempts, "doubts": doubts,
            "topics": Topic.query.count(), "min_cohort_size": minimum, "synthetic_training_data": True}
