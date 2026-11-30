from functools import wraps

from flask import Blueprint, abort, render_template, redirect, url_for, request, flash, jsonify
from flask_login import login_required, current_user
from sqlalchemy.exc import IntegrityError

from models import db
from models.models import Topic, Doubt, QuizQuestion, QuizAttempt, User
from services import analytics, doubt_privacy, exports, filters
from services.integrity import question_answer_count, topic_history
from services.security import limiter, url_problem
from services.validation import first_too_long, valid_db_id

teacher_bp = Blueprint("teacher", __name__, url_prefix="/teacher")


def teacher_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_teacher():
            flash("Please log in as a teacher to access that page.", "danger")
            return redirect(url_for("auth.login", role="teacher"))
        return f(*args, **kwargs)
    return wrapper


@teacher_bp.route("/dashboard")
@teacher_required
def dashboard():
    # All student-derived figures come from the privacy-aware service (minimum cohort applied server-side).
    # In a small class even the order of submission can identify someone, so timing-based "recent" is not used there.
    small = doubt_privacy.small_class()
    order = (Doubt.category, Doubt.topic_id, Doubt.question) if small else (Doubt.created_at.desc(),)
    recent_doubts = Doubt.query.order_by(*order).limit(5).all()
    return render_template("teacher/dashboard.html", ov=analytics.overview(), recent_doubts=recent_doubts, doubts_small=small)


TOPIC_STATUSES = ("active", "inactive")


@teacher_bp.route("/topics")
@teacher_required
def topics():
    q = request.args.get("q", "").strip()[:100]
    status = request.args.get("status", "")
    status = status if status in TOPIC_STATUSES else ""
    query = Topic.query
    if q:
        query = query.filter(Topic.title.ilike(f"%{_like_escape(q)}%", escape="\\"))
    if status:
        query = query.filter(Topic.is_active.is_(status == "active"))
    all_topics = query.order_by(Topic.created_at.desc()).all()
    return render_template("teacher/topics.html", topics=all_topics, q=q, status=status,
                           filtered=bool(q or status), total_topics=Topic.query.count())


def _like_escape(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@teacher_bp.route("/topics/create", methods=["GET", "POST"])
@teacher_required
def create_topic():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        objectives = request.form.get("objectives", "").strip()
        video_url = request.form.get("video_url", "").strip()
        resource_url = request.form.get("resource_url", "").strip()

        if not title or not description:
            flash("Title and description are required.", "danger")
            return render_template("teacher/topic_form.html", topic=None, form=request.form)

        too_long = (first_too_long([("Title", title, Topic.title), ("Video URL", video_url, Topic.video_url),
                                    ("Resource URL", resource_url, Topic.resource_url)])
                    or url_problem(video_url, "Video URL") or url_problem(resource_url, "Resource URL"))
        if too_long:
            flash(too_long, "danger")
            return render_template("teacher/topic_form.html", topic=None, form=request.form), 400

        topic = Topic(
            title=title,
            description=description,
            objectives=objectives,
            video_url=video_url,
            resource_url=resource_url,
            is_active=True,
        )
        db.session.add(topic)
        db.session.commit()
        flash(f"Topic '{title}' created. Now add 10 quiz questions.", "success")
        return redirect(url_for("teacher.manage_quiz", topic_id=topic.id))

    return render_template("teacher/topic_form.html", topic=None, form={})


@teacher_bp.route("/topics/edit/<int:topic_id>", methods=["GET", "POST"])
@teacher_required
def edit_topic(topic_id):
    topic = Topic.query.get_or_404(topic_id)

    if request.method == "POST":
        topic.title = request.form.get("title", "").strip()
        topic.description = request.form.get("description", "").strip()
        topic.objectives = request.form.get("objectives", "").strip()
        topic.video_url = request.form.get("video_url", "").strip()
        topic.resource_url = request.form.get("resource_url", "").strip()
        topic.is_active = bool(request.form.get("is_active"))

        if not topic.title or not topic.description:
            flash("Title and description are required.", "danger")
            return render_template("teacher/topic_form.html", topic=topic, form=request.form)

        too_long = (first_too_long([("Title", topic.title, Topic.title), ("Video URL", topic.video_url, Topic.video_url),
                                    ("Resource URL", topic.resource_url, Topic.resource_url)])
                    or url_problem(topic.video_url, "Video URL") or url_problem(topic.resource_url, "Resource URL"))
        if too_long:
            db.session.rollback()
            flash(too_long, "danger")
            return render_template("teacher/topic_form.html", topic=Topic.query.get(topic_id), form=request.form), 400

        db.session.commit()
        flash("Topic updated.", "success")
        return redirect(url_for("teacher.topics"))

    return render_template("teacher/topic_form.html", topic=topic, form={})


@teacher_bp.route("/topics/delete/<int:topic_id>", methods=["POST"])
@teacher_required
def delete_topic(topic_id):
    """Delete a topic only if no student has interacted with it.

    Quiz questions (teacher content) go with the topic. Doubts, quiz attempts/answers and learning
    activity are student history: if any exist the topic is protected and the teacher is pointed to
    "deactivate" (Edit -> uncheck Active), which hides it from students and keeps every record.
    """
    topic = Topic.query.get_or_404(topic_id)
    title = topic.title
    history = topic_history(topic.id)
    if history:
        # Deliberately no counts: how many attempts/doubts exist could identify a single student.
        flash(
            f"Topic '{title}' cannot be deleted because students have recorded activity on it. "
            "Deactivate it instead (Edit, then untick Active) to hide it from students and keep their records.",
            "warning",
        )
        return redirect(url_for("teacher.topics"))
    try:
        db.session.delete(topic)
        db.session.commit()
    except IntegrityError:
        # A student created history between the check and the delete (enforced by the database).
        db.session.rollback()
        flash(f"Topic '{title}' could not be deleted because it is now in use. Deactivate it instead.", "warning")
        return redirect(url_for("teacher.topics"))
    flash(f"Topic '{title}' deleted.", "info")
    return redirect(url_for("teacher.topics"))


@teacher_bp.route("/quiz/<int:topic_id>", methods=["GET", "POST"])
@teacher_required
def manage_quiz(topic_id):
    topic = Topic.query.get_or_404(topic_id)

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        option_a = request.form.get("option_a", "").strip()
        option_b = request.form.get("option_b", "").strip()
        option_c = request.form.get("option_c", "").strip()
        option_d = request.form.get("option_d", "").strip()
        correct_answer = request.form.get("correct_answer", "").strip().upper()

        too_long = first_too_long([
            ("Each option", option_a, QuizQuestion.option_a), ("Each option", option_b, QuizQuestion.option_b),
            ("Each option", option_c, QuizQuestion.option_c), ("Each option", option_d, QuizQuestion.option_d),
        ])
        problem = None
        if not all([question, option_a, option_b, option_c, option_d]) or correct_answer not in ("A", "B", "C", "D"):
            problem = "Please fill in the question, all 4 options, and select the correct answer."
        elif too_long:
            problem = too_long
        if problem:
            # Keep what was typed: re-render the form (400) instead of redirecting to an empty one.
            flash(problem, "danger")
            questions = QuizQuestion.query.filter_by(topic_id=topic.id).all()
            return render_template("teacher/quiz_manage.html", topic=topic, questions=questions, form=request.form), 400
        elif topic.question_count() >= 10:
            flash("This topic already has 10 questions.", "warning")
        else:
            q = QuizQuestion(
                topic_id=topic.id,
                question=question,
                option_a=option_a,
                option_b=option_b,
                option_c=option_c,
                option_d=option_d,
                correct_answer=correct_answer,
            )
            db.session.add(q)
            db.session.commit()
            flash("Question added.", "success")

        return redirect(url_for("teacher.manage_quiz", topic_id=topic.id))

    questions = QuizQuestion.query.filter_by(topic_id=topic.id).all()
    return render_template("teacher/quiz_manage.html", topic=topic, questions=questions, form={})


@teacher_bp.route("/quiz/question/delete/<int:question_id>", methods=["POST"])
@teacher_required
def delete_question(question_id):
    """Delete a quiz question only if no student has answered it.

    An answered question is part of students' stored quiz results, so it is protected rather than
    deleted (deleting it would either orphan or silently erase those answers).
    """
    q = QuizQuestion.query.get_or_404(question_id)
    topic_id = q.topic_id
    answered = question_answer_count(q.id)
    if answered:
        flash(
            "This question cannot be deleted because students have answered it. "
            "Quiz results are kept intact.",
            "warning",
        )
        return redirect(url_for("teacher.manage_quiz", topic_id=topic_id))
    try:
        db.session.delete(q)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("This question could not be deleted because it is now in use.", "warning")
        return redirect(url_for("teacher.manage_quiz", topic_id=topic_id))
    flash("Question deleted.", "info")
    return redirect(url_for("teacher.manage_quiz", topic_id=topic_id))


DOUBT_CATEGORIES = ("Conceptual", "Calculation", "Programming", "Definition", "Application", "General")
DOUBT_DIFFICULTIES = ("Easy", "Medium", "Difficult")
DOUBT_STATUSES = ("New", "Reviewed", "Resolved")
DOUBT_LIMIT = 200


def _doubt_filters(source):
    """Whitelisted filter values; anything unknown is dropped, so it can never be echoed back or redirected to."""
    topic_id = source.get("topic_id", type=int)
    topic_id = topic_id if topic_id and valid_db_id(topic_id) else None
    pick = lambda key, allowed: source.get(key, "") if source.get(key, "") in allowed else ""  # noqa: E731
    # Category and difficulty are matched by equality (bound parameter), so values stored by older versions still
    # filter correctly; length is capped and the value is always escaped when rendered.
    return {"topic_id": topic_id, "category": (source.get("category", "") or "")[:50],
            "difficulty": (source.get("difficulty", "") or "")[:50], "status": pick("status", DOUBT_STATUSES),
            "q": source.get("q", "").strip()[:100], **_doubt_dates(source)}


def _doubt_dates(source):
    """Validated ``from``/``to`` dates (ISO). Invalid or reversed values are dropped and reported, never echoed."""
    r = filters.date_range(source)
    return {"from": r["from"], "to": r["to"], "date_errors": r["errors"]}


@teacher_bp.route("/doubts")
@teacher_required
def doubts():
    f = _doubt_filters(request.args)
    small = doubt_privacy.small_class()
    if small:
        f["from"] = f["to"] = None          # no timing in a small class: nothing to filter on, nothing to reveal
        f["date_errors"] = []
    elif f["from"] or f["to"]:
        f["from"], f["to"] = doubt_privacy.snap_to_weeks(f["from"], f["to"])
    query = Doubt.query
    if f["topic_id"]:
        query = query.filter(Doubt.topic_id == f["topic_id"])
    if f["category"]:
        query = query.filter(Doubt.category == f["category"])
    if f["difficulty"]:
        query = query.filter(Doubt.difficulty == f["difficulty"])
    if f["status"]:
        query = query.filter(Doubt.status == f["status"])
    if f["q"]:
        query = query.filter(Doubt.question.ilike(f"%{filters.like_escape(f['q'])}%", escape="\\"))
    query = filters.apply_date_filter(query, Doubt.created_at, f["from"], f["to"])
    matching = query.count()
    order = (Doubt.category, Doubt.topic_id, Doubt.question) if small else (Doubt.created_at.desc(), Doubt.id.desc())
    all_doubts = query.order_by(*order).limit(DOUBT_LIMIT).all()
    all_topics = Topic.query.order_by(Topic.title).all()
    return render_template(
        "teacher/doubts.html", doubts=all_doubts, topics=all_topics, f=f, matching=matching,
        truncated=matching > DOUBT_LIMIT, limit=DOUBT_LIMIT, filtered=any(v for k, v in f.items() if k != "date_errors"),
        total_doubts=Doubt.query.count(), min_cohort_size=analytics.privacy.min_cohort(), small_class=small,
        week_label=doubt_privacy.week_label,
        categories=DOUBT_CATEGORIES, difficulties=DOUBT_DIFFICULTIES, statuses=DOUBT_STATUSES,
        # selected_* kept for template/back-compat
        selected_topic=f["topic_id"], selected_category=f["category"],
        selected_difficulty=f["difficulty"], selected_status=f["status"],
    )


@teacher_bp.route("/doubts/<int:doubt_id>/status", methods=["POST"])
@teacher_required
def update_doubt_status(doubt_id):
    doubt = Doubt.query.get_or_404(doubt_id)
    new_status = request.form.get("status")
    if new_status in DOUBT_STATUSES:
        doubt.status = new_status
        db.session.commit()
        flash("Doubt status updated.", "success")
    else:
        flash("Choose New, Reviewed or Resolved.", "danger")
    # Return to the same filtered view (values re-validated against the whitelist, never a free-form URL).
    back = _doubt_filters(_PrefixedForm(request.form))
    keep = {k: v for k, v in back.items() if v and k != "date_errors"}
    keep = {k: (filters.iso(v) if k in ("from", "to") else v) for k, v in keep.items()}
    return redirect(url_for("teacher.doubts", **keep))


class _PrefixedForm:
    """Reads ``f_<name>`` fields as ``<name>`` so the status select can keep its own name."""
    def __init__(self, form):
        self.form = form

    def get(self, key, default=None, type=None):
        value = self.form.get("f_" + key, default)
        if type is not None and value not in (None, default):
            try:
                return type(value)
            except (TypeError, ValueError):
                return default
        return value


@teacher_bp.route("/analytics")
@teacher_required
def analytics_page():
    return render_template("teacher/analytics.html", ov=analytics.overview())


@teacher_bp.route("/analytics/topic/<int:topic_id>")
@teacher_required
def analytics_topic(topic_id):
    detail = analytics.question_analysis(topic_id)
    if detail is None:
        abort(404)
    return render_template("teacher/analytics_topic.html", d=detail, topic=detail["topic"])


# ---------------------------------------------------------------- CSV exports (aggregates only, privacy rules apply)

def _withheld(minimum):
    return f"Withheld: fewer than {minimum} students"


@teacher_bp.route("/export/analytics.csv")
@teacher_required
@limiter.limit("30 per minute")
def export_analytics():
    """The analytics overview exactly as shown on screen: suppressed values stay withheld, no student-level rows."""
    ov = analytics.overview()
    m = ov["min_cohort_size"]
    rows = [["Summary", "Active topics", ov["topics_active"], ""], ["Summary", "Doubts not yet resolved", ov["pending_doubts"], ""]]
    if ov["suppressed"]:
        rows.append(["Summary", "Student analytics", _withheld(m), ov["notice"]])
    else:
        for label, key in (("Students", "students"), ("Quiz attempts", "attempts"), ("Average score (%)", "average_score"),
                           ("Active in last 30 days", "active_students"), ("Active share (%)", "active_share")):
            rows.append(["Summary", label, ov[key] if ov[key] is not None else _withheld(m), ""])
        for t in ov["topics"]:
            rows.append(["Topic students", t["title"], t["students"], ""])
            rows.append(["Topic attempts", t["title"], t["attempts"], ""])
            rows.append(["Topic average (%)", t["title"], t["average_score"], ""])
        for title in ov["hidden_topics"]:
            rows.append(["Topic", title, _withheld(m), ""])
        for w in ov["weekly"]:
            rows.append(["Weekly students (week starting)", w["label"], w["students"] if w["students"] is not None else _withheld(m), ""])
            rows.append(["Weekly average (%) (week starting)", w["label"], w["average_score"] if w["average_score"] is not None else _withheld(m), ""])
        dist = ov["distribution"]
        if dist["suppressed"]:
            rows.append(["Score distribution", "All bands", _withheld(m), ""])
        for g in dist["groups"]:
            rows.append(["Score distribution", g.get("label", ""), g.get("count"), ""])
        cats = ov["categories"]
        if cats["suppressed"]:
            rows.append(["Doubt categories", "All categories", _withheld(m), ""])
        for c in cats["rows"]:
            rows.append(["Doubt categories", c["category"], c["count"], ""])
    return exports.csv_response("analytics-summary", ["Section", "Item", "Value", "Note"], rows)


@teacher_bp.route("/export/question-analysis/<int:topic_id>.csv")
@teacher_required
@limiter.limit("30 per minute")
def export_question_analysis(topic_id):
    if not valid_db_id(topic_id):
        abort(404)
    qa = analytics.question_analysis(topic_id)
    if qa is None:
        abort(404)
    m = qa["min_cohort_size"]
    rows = []
    for q in qa["questions"]:
        if q["suppressed"]:
            rows.append([q["number"], q["question"], _withheld(m), "", ""])
        else:
            rows.append([q["number"], q["question"], q["band"], q["percent_correct"] if q["percent_correct"] is not None else _withheld(m), q["students"]])
    return exports.csv_response("question-analysis", ["Question", "Text", "Difficulty band", "Percent correct", "Students"], rows)
