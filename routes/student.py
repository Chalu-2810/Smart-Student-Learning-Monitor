from datetime import datetime

from flask import Blueprint, render_template, redirect, url_for, request, flash, abort
from flask_login import login_required, current_user
from functools import wraps

from sqlalchemy import func

from models import db
from models.models import Topic, Doubt, QuizQuestion, QuizAttempt, QuizAnswer
from services.doubt_classifier import classify
from services.activity import log_activity
from services import doubt_privacy, exports, filters
from services.security import cfg, limiter, user_key
from services.validation import valid_db_id

student_bp = Blueprint("student", __name__, url_prefix="/student")

VALID_ANSWERS = ("A", "B", "C", "D")
TOPIC_STATUS_LABELS = {"ready": "Quiz ready", "passed": "Passed", "review": "Needs review", "pending": "Quiz not ready yet"}
DOUBT_STATUSES = ("New", "Reviewed", "Resolved")
EXPORT_LIMIT = "30 per minute"


def active_topic_or_404(topic_id):
    """Students may only see/attempt topics that exist AND are active. Enforced server-side;
    inactive and nonexistent topics are indistinguishable (404), so nothing leaks."""
    topic = db.session.get(Topic, topic_id) if valid_db_id(topic_id) else None
    if topic is None or not topic.is_active:
        abort(404)
    return topic


def student_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_student():
            flash("Please log in as a student to access that page.", "danger")
            return redirect(url_for("auth.login", role="student"))
        return f(*args, **kwargs)
    return wrapper


def _question_counts():
    """{topic_id: number of quiz questions}, one grouped query instead of one per topic."""
    return dict(db.session.query(QuizQuestion.topic_id, func.count(QuizQuestion.id)).group_by(QuizQuestion.topic_id).all())


def _topic_status(attempt, question_count):
    """Learning status shown on topic cards, derived only from the student's own latest attempt."""
    if attempt is not None:
        return "passed" if attempt.passed() else "review"
    return "ready" if question_count >= 10 else "pending"


@student_bp.route("/dashboard")
@student_required
def dashboard():
    topics = Topic.query.filter_by(is_active=True).order_by(Topic.created_at.desc()).all()
    today_topic = topics[0] if topics else None

    # The student's own attempts, newest first (one query; everything below is derived from it).
    attempts = (
        QuizAttempt.query.filter_by(student_id=current_user.id)
        .order_by(QuizAttempt.completed_at.desc(), QuizAttempt.id.desc())
        .all()
    )
    latest_attempt = attempts[0] if attempts else None

    total_topics = len(topics)
    completed_topic_ids = {a.topic_id for a in attempts}
    overall_progress = 0
    if total_topics:
        overall_progress = round((len(completed_topic_ids) / total_topics) * 100)

    doubts = Doubt.query.filter_by(student_id=current_user.id).all()
    doubts_count = len(doubts)

    counts = _question_counts()
    latest_by_topic = {}
    for a in attempts:                      # newest first, so the first one seen per topic is the latest
        latest_by_topic.setdefault(a.topic_id, a)
    topic_cards = [
        {"topic": t, "attempt": latest_by_topic.get(t.id), "question_count": counts.get(t.id, 0),
         "status": _topic_status(latest_by_topic.get(t.id), counts.get(t.id, 0))}
        for t in topics
    ]
    titles = {t.id: t.title for t in topics}
    recent_attempts = [{"attempt": a, "title": titles.get(a.topic_id, "Archived topic")} for a in attempts[:5]]

    # Topic search/filter: validated server-side, applied to the cards already built (no extra queries).
    topic_filter = {"q": filters.text(request.args.get("q")), "status": filters.choice(request.args.get("status"), TOPIC_STATUS_LABELS)}
    visible_cards = [c for c in topic_cards
                     if (not topic_filter["q"] or topic_filter["q"].lower() in c["topic"].title.lower())
                     and (not topic_filter["status"] or c["status"] == topic_filter["status"])]

    return render_template(
        "student/dashboard.html",
        today_topic=today_topic,
        latest_attempt=latest_attempt,
        overall_progress=overall_progress,
        doubts_count=doubts_count,
        topic_cards=visible_cards,
        topic_filter=topic_filter,
        topic_filter_active=bool(topic_filter["q"] or topic_filter["status"]),
        topic_status_labels=TOPIC_STATUS_LABELS,
        recent_attempts=recent_attempts,
        attempts_total=len(attempts),
        topics_attempted=len(completed_topic_ids & set(titles)),
        total_topics=total_topics,
        open_doubts=sum(1 for d in doubts if d.status == "New"),
    )


@student_bp.route("/topic/<int:topic_id>")
@student_required
def topic_detail(topic_id):
    topic = active_topic_or_404(topic_id)
    question_count = topic.question_count()
    my_latest = (
        QuizAttempt.query.filter_by(student_id=current_user.id, topic_id=topic.id)
        .order_by(QuizAttempt.completed_at.desc(), QuizAttempt.id.desc())
        .first()
    )
    return render_template("student/topic.html", topic=topic, question_count=question_count, my_latest=my_latest)


def _doubt_history_filters(args, topic_ids):
    topic = filters.topic_id(args.get("hist_topic"))
    return {"status": filters.choice(args.get("hist_status"), DOUBT_STATUSES), "topic": topic if topic in topic_ids else None}


def _own_doubts_query(hist):
    query = Doubt.query.filter_by(student_id=current_user.id)
    if hist["status"]:
        query = query.filter(Doubt.status == hist["status"])
    if hist["topic"]:
        query = query.filter(Doubt.topic_id == hist["topic"])
    return query.order_by(Doubt.created_at.desc(), Doubt.id.desc())


def _doubt_page(topics, preselect_topic, status=200, pii=None):
    """Render the doubt form together with the student's own submitted doubts (never anyone else's)."""
    titles = {t.id: t.title for t in topics}
    hist = _doubt_history_filters(request.args, set(titles))
    filtered = bool(hist["status"] or hist["topic"])
    mine = _own_doubts_query(hist).limit(50 if filtered else 20).all()
    my_doubts = [{"doubt": d, "title": titles.get(d.topic_id, "Archived topic")} for d in mine]
    return render_template("student/doubt.html", topics=topics, preselect_topic=preselect_topic, my_doubts=my_doubts,
                           hist=hist, hist_active=filtered, doubt_statuses=DOUBT_STATUSES,
                           pii=pii, email_found=bool(pii and "email address" in pii)), status


MAX_DOUBT_CHARS = 2000


@student_bp.route("/doubt", methods=["GET", "POST"])
@student_required
@limiter.limit(cfg("RATELIMIT_DOUBT_USER"), methods=["POST"], key_func=user_key)
def doubt():
    topics = Topic.query.filter_by(is_active=True).order_by(Topic.title).all()
    preselect_topic = request.args.get("topic_id", type=int)

    if request.method == "POST":
        topic_id = request.form.get("topic_id", type=int)
        question_text = request.form.get("question", "").strip()

        if not topic_id or not question_text:
            flash("Please select a topic and describe your doubt.", "danger")
            return _doubt_page(topics, preselect_topic)

        if len(question_text) > MAX_DOUBT_CHARS:
            flash(f"Please keep your doubt to {MAX_DOUBT_CHARS} characters or fewer (it is {len(question_text)}).", "danger")
            return _doubt_page(topics, preselect_topic, 400)

        # The topic must exist and be active (also keeps the foreign key valid on PostgreSQL).
        if not valid_db_id(topic_id) or Topic.query.filter_by(id=topic_id, is_active=True).first() is None:
            flash("Please choose a valid topic from the list.", "danger")
            return _doubt_page(topics, preselect_topic, 400)

        # Keep identifying details out of free text: e-mail addresses are refused; a phone-like number needs a tick
        # (it may be a long number from a maths problem). Typed text is preserved.
        found = doubt_privacy.personal_identifiers(question_text)
        if found and not (found == ["phone-like number"] and request.form.get("allow_numbers") == "1"):
            return _doubt_page(topics, preselect_topic, 400, pii=found)

        category, difficulty = classify(question_text)

        new_doubt = Doubt(
            student_id=current_user.id,
            topic_id=topic_id,
            question=question_text,
            category=category,
            difficulty=difficulty,
            status="New",
        )
        db.session.add(new_doubt)
        db.session.commit()

        flash("Your doubt has been submitted. Your name is not shown to your teacher. Category: "
              f"{category} | Difficulty: {difficulty}", "success")
        return redirect(url_for("student.dashboard"))

    return _doubt_page(topics, preselect_topic)


@student_bp.route("/quiz/<int:topic_id>", methods=["GET", "POST"])
@student_required
@limiter.limit(cfg("RATELIMIT_QUIZ_USER"), methods=["POST"], key_func=user_key)
def quiz(topic_id):
    topic = active_topic_or_404(topic_id)
    questions = QuizQuestion.query.filter_by(topic_id=topic.id).all()

    if request.method == "GET":
        db.session.commit()

    if len(questions) < 10:
        flash("This topic does not have enough quiz questions yet (needs 10).", "warning")
        return redirect(url_for("student.topic_detail", topic_id=topic.id))

    if request.method == "POST":
        answers = {}
        missing = False
        for q in questions:
            selected = request.form.get(f"question_{q.id}")
            if selected not in VALID_ANSWERS:  # also keeps VARCHAR(1) valid on PostgreSQL
                selected = None
                missing = True
            answers[q.id] = selected

        if missing:
            flash("Please answer all 10 questions before submitting.", "danger")
            return render_template("student/quiz.html", topic=topic, questions=questions)

        # Server-side scoring only — correct answers never sent to the client.
        score = 0
        attempt = QuizAttempt(
            student_id=current_user.id,
            topic_id=topic.id,
            score=0,
            total_questions=len(questions),
            percentage=0,
        )
        db.session.add(attempt)
        db.session.flush()  # get attempt.id

        for q in questions:
            selected = answers.get(q.id)
            is_correct = (selected == q.correct_answer)
            if is_correct:
                score += 1
            db.session.add(QuizAnswer(
                attempt_id=attempt.id,
                question_id=q.id,
                selected_answer=selected,
                is_correct=is_correct,
            ))

        attempt.score = score
        attempt.total_questions = len(questions)
        attempt.percentage = round((score / len(questions)) * 100, 1)
        db.session.commit()

        return redirect(url_for("student.result", attempt_id=attempt.id))

    return render_template("student/quiz.html", topic=topic, questions=questions)


@student_bp.route("/result/<int:attempt_id>")
@student_required
def result(attempt_id):
    # Someone else's attempt is indistinguishable from a nonexistent one (404), so ids cannot be probed.
    attempt = QuizAttempt.query.filter_by(id=attempt_id, student_id=current_user.id).first_or_404()
    # Per-question breakdown of this student's own answers, in the order they were presented. The correct option
    # is deliberately not shown, so a retake cannot be answered from the result page.
    rows = (
        db.session.query(QuizAnswer, QuizQuestion)
        .join(QuizQuestion, QuizAnswer.question_id == QuizQuestion.id)
        .filter(QuizAnswer.attempt_id == attempt.id)
        .order_by(QuizAnswer.id)
        .all()
    )
    breakdown = []
    for number, (ans, q) in enumerate(rows, start=1):
        options = {"A": q.option_a, "B": q.option_b, "C": q.option_c, "D": q.option_d}
        breakdown.append({"number": number, "question": q.question, "selected": ans.selected_answer,
                          "selected_text": options.get(ans.selected_answer), "correct": bool(ans.is_correct)})
    previous = (
        QuizAttempt.query.filter(QuizAttempt.student_id == current_user.id, QuizAttempt.topic_id == attempt.topic_id,
                                 QuizAttempt.id != attempt.id,
                                 db.or_(QuizAttempt.completed_at < attempt.completed_at,
                                        db.and_(QuizAttempt.completed_at == attempt.completed_at, QuizAttempt.id < attempt.id)))
        .order_by(QuizAttempt.completed_at.desc(), QuizAttempt.id.desc())
        .first()
    )
    topic_active = bool(attempt.topic and attempt.topic.is_active)
    return render_template("student/result.html", attempt=attempt, breakdown=breakdown, previous=previous,
                           topic_active=topic_active)


def _attempt_filters(args, titles):
    """Validated progress filters plus human-readable notes about anything that was ignored."""
    dates = filters.date_range(args)
    f = {"topic_id": filters.topic_id(args.get("topic_id")), "performance": filters.choice(args.get("performance"), filters.PERFORMANCE),
         "from": dates["from"], "to": dates["to"]}
    errors = list(dates["errors"])
    if args.get("topic_id") and f["topic_id"] not in titles:
        f["topic_id"] = None
        errors.append("That topic is not available, so the topic filter was ignored.")
    return f, errors


def _own_attempts(f):
    """The signed-in student's attempts matching the filters (bound parameters), oldest first."""
    query = QuizAttempt.query.filter_by(student_id=current_user.id)
    if f["topic_id"]:
        query = query.filter(QuizAttempt.topic_id == f["topic_id"])
    if f["performance"]:
        low, high = filters.PERFORMANCE[f["performance"]]
        query = query.filter(QuizAttempt.percentage >= low, QuizAttempt.percentage < high)
    query = filters.apply_date_filter(query, QuizAttempt.completed_at, f["from"], f["to"])
    return query.order_by(QuizAttempt.completed_at.asc(), QuizAttempt.id.asc())


def _band(percentage):
    return next((k for k, (lo, hi) in filters.PERFORMANCE.items() if lo <= percentage < hi), "review")


def _query_args(f):
    return {k: v for k, v in {"topic_id": f["topic_id"], "performance": f["performance"],
                              "from": filters.iso(f["from"]), "to": filters.iso(f["to"])}.items() if v}


@student_bp.route("/progress")
@student_required
def progress():
    topics = Topic.query.filter_by(is_active=True).order_by(Topic.title).all()
    titles = {t.id: t.title for t in topics}
    attempts_by_topic = {}
    all_attempts = QuizAttempt.query.filter_by(student_id=current_user.id).all()
    for a in all_attempts:
        # Keep latest attempt per topic
        existing = attempts_by_topic.get(a.topic_id)
        if not existing or a.completed_at > existing.completed_at:
            attempts_by_topic[a.topic_id] = a

    doubts_by_topic = {}
    for d in Doubt.query.filter_by(student_id=current_user.id).all():
        doubts_by_topic[d.topic_id] = doubts_by_topic.get(d.topic_id, 0) + 1

    counts = _question_counts()
    rows = []
    for t in topics:
        attempt = attempts_by_topic.get(t.id)
        rows.append({
            "topic": t,
            "attempt": attempt,
            "doubts": doubts_by_topic.get(t.id, 0),
            "status": _topic_status(attempt, counts.get(t.id, 0)),
            "question_count": counts.get(t.id, 0),
        })

    total_topics = len(topics) or 1
    completed = len(attempts_by_topic)
    overall_progress = round((completed / total_topics) * 100)

    # Filters only narrow the attempt history and its chart; the summary numbers stay whole-history.
    f, filter_errors = _attempt_filters(request.args, titles)
    filtered = bool(f["topic_id"] or f["performance"] or f["from"] or f["to"])
    if filtered:
        shown = _own_attempts(f).all()          # one extra query, only when a filter is active
    else:
        shown = sorted(all_attempts, key=lambda a: (a.completed_at or datetime.min, a.id))

    # Chronological score history for the trend chart (the student's own attempts only).
    history = [
        {"title": titles.get(a.topic_id, "Archived topic"), "percentage": a.percentage,
         "score": a.score, "total": a.total_questions, "when": a.completed_at.strftime("%d %b %Y") if a.completed_at else ""}
        for a in shown
    ]
    attempt_rows = [
        {"id": a.id, "when": h["when"], "title": h["title"], "score": a.score, "total": a.total_questions,
         "percentage": a.percentage, "band": _band(a.percentage), "passed": a.passed()}
        for a, h in zip(shown, history)
    ][::-1]                                      # newest first in the table
    latest_pcts = [a.percentage for tid, a in attempts_by_topic.items() if tid in titles]
    summary = {
        "attempts": len(all_attempts),
        "average_latest": round(sum(latest_pcts) / len(latest_pcts), 1) if latest_pcts else None,
        "best": max((a.percentage for a in all_attempts), default=None),
        "topics_attempted": len([t for t in attempts_by_topic if t in titles]),
        "topics_total": len(topics),
    }

    return render_template("student/progress.html", rows=rows, overall_progress=overall_progress,
                           history=history, summary=summary, attempt_rows=attempt_rows, f=f, filtered=filtered,
                           filter_errors=filter_errors, topics=topics, performance_labels=filters.PERFORMANCE_LABELS,
                           csv_args=_query_args(f), total_attempts=len(all_attempts))


@student_bp.route("/export/attempts.csv")
@student_required
@limiter.limit(EXPORT_LIMIT)
def attempts_csv():
    """The signed-in student's own quiz attempts only; the same validated filters as the page."""
    titles = {t.id: t.title for t in Topic.query.filter_by(is_active=True).all()}
    f, _ = _attempt_filters(request.args, titles)
    all_titles = {t.id: t.title for t in Topic.query.all()}
    rows = [[a.completed_at.date().isoformat() if a.completed_at else "", all_titles.get(a.topic_id, "Archived topic"),
             a.score, a.total_questions, a.percentage, "Passed" if a.passed() else "Needs review",
             filters.PERFORMANCE_LABELS[_band(a.percentage)]] for a in _own_attempts(f).limit(exports.MAX_ROWS).all()]
    return exports.csv_response("my-quiz-attempts", ["Date", "Topic", "Score", "Questions", "Percentage", "Result", "Performance"], rows)


@student_bp.route("/export/doubts.csv")
@student_required
@limiter.limit(EXPORT_LIMIT)
def doubts_csv():
    """The signed-in student's own doubts only (text included: it is their own)."""
    topics = {t.id: t.title for t in Topic.query.all()}
    hist = _doubt_history_filters(request.args, set(topics))
    rows = [[d.created_at.date().isoformat() if d.created_at else "", topics.get(d.topic_id, "Archived topic"), d.category,
             d.difficulty, d.status, d.question] for d in _own_doubts_query(hist).limit(exports.MAX_ROWS).all()]
    return exports.csv_response("my-doubts", ["Date", "Topic", "Category", "Difficulty", "Status", "Doubt"], rows)
