"""Privacy-safe aggregates for the teacher dashboard and analytics pages.

Every function applies the rules in ``services.privacy`` on the server, before anything reaches a template, a chart
payload or an API. Nothing here returns a name, email, student id, attempt id or the size of a withheld group.
Segments are active topics; totals are sums over *displayed* segments only (rule R2).
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import case, func

from models import db
from models.models import Doubt, QuizAnswer, QuizAttempt, QuizQuestion, Topic, User
from services import privacy

WEEKS = 8
BUCKETS = ("No quiz attempts", "0-40%", "40-60%", "60-80%", "80-100%")   # ordinal, lowest first


def student_total():
    return User.query.filter_by(role="student").count()


def _week_start(d):
    d = d.date() if isinstance(d, datetime) else d
    return d - timedelta(days=d.weekday())


def topic_rows(n_students=None):
    """Per active topic: distinct students, attempts and average score, or ``suppressed`` (R1, R6)."""
    minimum = privacy.min_cohort()
    n_students = student_total() if n_students is None else n_students
    topics = Topic.query.filter_by(is_active=True).order_by(Topic.title).all()
    stats = {
        tid: (students, attempts, avg)
        for tid, students, attempts, avg in db.session.query(
            QuizAttempt.topic_id, func.count(func.distinct(QuizAttempt.student_id)), func.count(QuizAttempt.id),
            func.avg(QuizAttempt.percentage)).group_by(QuizAttempt.topic_id).all()
    }
    rows = []
    for t in topics:
        students, attempts, avg = stats.get(t.id, (0, 0, None))
        if n_students >= minimum and students >= minimum:
            row = {"id": t.id, "title": t.title, "suppressed": False, "students": students, "attempts": attempts,
                   "average_score": round(avg or 0, 1)}
            # R4: participation share only when the students who did not take it are a describable group too.
            row["participation"] = round(students * 100 / n_students) if privacy.both_sides_enough(students, n_students) else None
        else:
            row = {"id": t.id, "title": t.title, "suppressed": True, "students": None, "attempts": None,
                   "average_score": None, "participation": None}
        rows.append(row)
    return rows


def _displayed_ids(rows):
    return [r["id"] for r in rows if not r["suppressed"]]


def weekly_series(topic_ids, today=None):
    """Last ``WEEKS`` calendar weeks: distinct students and average score per week, over displayed topics only (R5)."""
    minimum = privacy.min_cohort()
    today = today or date.today()
    first = _week_start(today) - timedelta(weeks=WEEKS - 1)
    weeks = [first + timedelta(weeks=i) for i in range(WEEKS)]
    by_week = defaultdict(lambda: (set(), []))
    if topic_ids:
        q = db.session.query(QuizAttempt.student_id, QuizAttempt.percentage, QuizAttempt.completed_at).filter(
            QuizAttempt.topic_id.in_(topic_ids), QuizAttempt.completed_at >= datetime.combine(first, datetime.min.time()))
        for sid, pct, when in q:
            students, pcts = by_week[_week_start(when)]
            students.add(sid)
            pcts.append(pct)
    out = []
    for w in weeks:
        students, pcts = by_week.get(w, (set(), []))
        ok = len(students) >= minimum
        out.append({"week": w.isoformat(), "label": w.strftime("%d %b"),
                    "students": len(students) if ok else None,
                    "average_score": round(sum(pcts) / len(pcts), 1) if ok else None})
    return out


def score_distribution(topic_ids, n_students):
    """Students by their average score (R3). 'No quiz attempts' is the lowest group so that the groups always add
    up to the whole class and nothing can be obtained by subtraction."""
    minimum = privacy.min_cohort()
    if n_students < minimum:
        return {"suppressed": True, "groups": []}
    avgs = []
    if topic_ids:
        avgs = [a for (a,) in db.session.query(func.avg(QuizAttempt.percentage)).filter(
            QuizAttempt.topic_id.in_(topic_ids)).group_by(QuizAttempt.student_id).all()]
    counts = {b: 0 for b in BUCKETS}
    counts["No quiz attempts"] = n_students - len(avgs)
    for a in avgs:
        counts["0-40%" if a < 40 else "40-60%" if a < 60 else "60-80%" if a < 80 else "80-100%"] += 1
    return {"suppressed": False, "groups": privacy.merge_small_groups(counts, minimum)}


def doubt_categories(n_students=None):
    """Doubts per category, only for categories raised by at least ``minimum`` distinct students; the rest are pooled
    as 'Other categories' only if the pool itself is large enough. No grand total is returned (R2)."""
    minimum = privacy.min_cohort()
    n_students = student_total() if n_students is None else n_students
    if n_students < minimum:
        return {"suppressed": True, "rows": []}
    rows, pool_students, pool_count = [], set(), 0
    per = defaultdict(lambda: (set(), 0))
    for cat, sid in db.session.query(Doubt.category, Doubt.student_id).all():
        s, n = per[cat]
        s.add(sid)
        per[cat] = (s, n + 1)
    for cat, (students, n) in sorted(per.items(), key=lambda kv: (-kv[1][1], kv[0])):
        if len(students) >= minimum:
            rows.append({"category": cat, "count": n})
        else:
            pool_students |= students
            pool_count += n
    if pool_count and len(pool_students) >= minimum:
        rows.append({"category": "Other categories", "count": pool_count})
    return {"suppressed": False, "rows": rows}


def overview(today=None):
    """Everything the dashboard and analytics pages need, computed once with a handful of queries."""
    minimum = privacy.min_cohort()
    n = student_total()
    topics_total = Topic.query.count()
    pending = Doubt.query.filter(Doubt.status != "Resolved").count()   # operational queue length, same as the list
    base = {"min_cohort_size": minimum, "notice": privacy.notice(minimum), "topics_total": topics_total,
            "topics_active": Topic.query.filter_by(is_active=True).count(), "pending_doubts": pending}
    if n < minimum:
        # Identical for 0 .. minimum-1 students: the real size is not revealed.
        return {**base, "suppressed": True, "students": None, "attempts": None, "average_score": None,
                "active_students": None, "active_share": None, "topics": [], "hidden_topics": [], "weekly": [],
                "distribution": {"suppressed": True, "groups": []}, "categories": {"suppressed": True, "rows": []},
                "weakest": []}
    rows = topic_rows(n)
    shown = [r for r in rows if not r["suppressed"]]
    ids = _displayed_ids(rows)
    attempts = sum(r["attempts"] for r in shown)
    avg = None
    if shown:   # weighted by attempts over displayed topics only
        avg = round(sum(r["average_score"] * r["attempts"] for r in shown) / attempts, 1)
    since = datetime.utcnow() - timedelta(days=30)
    active = 0
    if ids:
        active = db.session.query(func.count(func.distinct(QuizAttempt.student_id))).filter(
            QuizAttempt.topic_id.in_(ids), QuizAttempt.completed_at >= since).scalar() or 0
    both = privacy.both_sides_enough(active, n)
    return {**base, "suppressed": False, "students": n, "attempts": attempts if shown else None, "average_score": avg,
            "active_students": active if both else None, "active_share": round(active * 100 / n) if both else None,
            "topics": shown, "hidden_topics": [r["title"] for r in rows if r["suppressed"]],
            "weekly": weekly_series(ids, today), "distribution": score_distribution(ids, n),
            "categories": doubt_categories(n),
            "weakest": sorted(shown, key=lambda r: (r["average_score"], r["title"]))[:3]}


def question_analysis(topic_id):
    """Per-question share answered correctly for one topic (privacy rules R1/R4/R6). Returns ``None`` for an unknown topic."""
    topic = db.session.get(Topic, topic_id)
    if topic is None:
        return None
    minimum = privacy.min_cohort()
    n = student_total()
    questions = QuizQuestion.query.filter_by(topic_id=topic_id).order_by(QuizQuestion.id).all()
    out = {"topic": topic, "min_cohort_size": minimum, "notice": privacy.notice(minimum), "suppressed": False, "questions": []}
    topic_students = db.session.query(func.count(func.distinct(QuizAttempt.student_id))).filter(QuizAttempt.topic_id == topic_id).scalar() or 0
    if n < minimum or topic_students < minimum:
        out["suppressed"] = True
        out["questions"] = [{"number": i, "question": q.question, "suppressed": True} for i, q in enumerate(questions, 1)]
        return out
    stats = {
        qid: (students, answers, correct or 0)
        for qid, students, answers, correct in db.session.query(
            QuizAnswer.question_id, func.count(func.distinct(QuizAttempt.student_id)), func.count(QuizAnswer.id),
            func.sum(case((QuizAnswer.is_correct.is_(True), 1), else_=0)))
        .join(QuizAttempt, QuizAnswer.attempt_id == QuizAttempt.id)
        .filter(QuizAttempt.topic_id == topic_id).group_by(QuizAnswer.question_id).all()
    }
    for i, q in enumerate(questions, 1):
        students, answers, correct = stats.get(q.id, (0, 0, 0))
        if students < minimum or answers == 0:
            out["questions"].append({"number": i, "question": q.question, "suppressed": True})
            continue
        share = correct * 100 / answers
        exact = correct >= minimum and (answers - correct) >= minimum        # R4 on the correct / incorrect cells
        out["questions"].append({
            "number": i, "question": q.question, "suppressed": False, "students": students,
            "band": "Easy (75% or more correct)" if share >= 75 else "Moderate (40-75% correct)" if share >= 40 else "Hard (under 40% correct)",
            "percent_correct": round(share, 1) if exact else None})
    return out
