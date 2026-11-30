from flask import Blueprint, render_template, redirect, url_for, request, flash, current_app, session
from werkzeug.security import check_password_hash, generate_password_hash
from flask_login import login_user, logout_user, login_required, current_user

from models import db
from models.models import User
from services.security import account_key, cfg, limiter
from services.validation import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, first_too_long

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/")
def index():
    if current_user.is_authenticated:
        if current_user.is_teacher():
            return redirect(url_for("teacher.dashboard"))
        return redirect(url_for("student.dashboard"))
    return render_template("index.html")


@auth_bp.route("/signup", methods=["GET", "POST"])
@limiter.limit(cfg("RATELIMIT_SIGNUP_IP"), methods=["POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("auth.index"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        role = request.form.get("role", "student")

        if not name or not email or not password:
            flash("Please fill in all fields.", "danger")
            return render_template("signup.html")

        too_long = first_too_long([("Name", name, User.name), ("Email", email, User.email)])
        if too_long:
            flash(too_long, "danger")
            return render_template("signup.html"), 400

        if role not in ("student", "teacher"):
            role = "student"

        # Public teacher self-registration is disabled in production. Teacher
        # accounts should be provisioned by an institution administrator.
        if role == "teacher" and not current_app.config.get(
            "ALLOW_PUBLIC_TEACHER_SIGNUP", False
        ):
            flash("Teacher accounts must be created by an institution administrator.", "danger")
            return render_template("signup.html"), 403

        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("signup.html")

        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", "danger")
            return render_template("signup.html")
        if len(password) > MAX_PASSWORD_LENGTH:
            flash(f"Password must be at most {MAX_PASSWORD_LENGTH} characters.", "danger")
            return render_template("signup.html"), 400

        existing = User.query.filter_by(email=email).first()
        if existing:
            flash("An account with this email already exists.", "danger")
            return render_template("signup.html")

        user = User(name=name, email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        session.clear()                 # new session for the new identity (nothing from before sign-in is carried over)
        login_user(user)
        flash(f"Welcome, {user.name}! Your {role} account has been created.", "success")
        if role == "teacher":
            return redirect(url_for("teacher.dashboard"))
        return redirect(url_for("student.dashboard"))

    return render_template("signup.html")


# Dummy hash so a login for an unknown email costs the same as one for a real email (no timing oracle).
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _clean_role(value):
    return value if value in ("student", "teacher") else "student"


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit(cfg("RATELIMIT_LOGIN_IP"), methods=["POST"])
@limiter.limit(cfg("RATELIMIT_LOGIN_ACCOUNT"), methods=["POST"], key_func=account_key)
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = _clean_role(request.form.get("role", "student"))

        user = User.query.filter_by(email=email).first()

        if len(password) > MAX_PASSWORD_LENGTH:
            password = ""               # never hash an oversized value; it cannot be a real password (same generic error)
        if not user:
            check_password_hash(_DUMMY_HASH, password)
        if not user or not user.check_password(password):
            flash("Invalid email or password.", "danger")
            return render_template("login.html", role=role)

        if user.role != role:
            flash(f"This account is not registered as a {role}.", "danger")
            return render_template("login.html", role=role)

        session.clear()                 # rotate: drop any pre-login session state (CSRF token is reissued on the next form)
        login_user(user)
        flash(f"Welcome back, {user.name}!", "success")
        if user.is_teacher():
            return redirect(url_for("teacher.dashboard"))
        return redirect(url_for("student.dashboard"))

    return render_template("login.html", role=_clean_role(request.args.get("role", "student")))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.index"))
