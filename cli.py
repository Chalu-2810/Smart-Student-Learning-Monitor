"""Operational Flask CLI commands (never run automatically; never create or migrate schema).

    flask --app app create-teacher          # first / additional teacher accounts (works in production)
    flask --app app seed-demo [--reset]     # local demo data: development/testing + SQLite ONLY

Both commands run through create_app(), so the fail-closed APP_ENV / SECRET_KEY validation in config.py
applies to them exactly as to the web app. The schema is created by `flask db upgrade`, never here.
"""
import getpass
import os
import re
import sqlite3
import sys
import warnings
from contextlib import contextmanager
from datetime import datetime

import click
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import func
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from models import db
from models.models import User
from services.validation import email_problem, first_too_long, password_problem

MAX_ATTEMPTS = 3
SEEDABLE_ENVIRONMENTS = ("development", "testing")
RESET_PHRASE = "RESET"


# ------------------------------------------------------------------ shared helpers

def _fail(message):
    raise click.ClickException(message)


def _db_error(exc):
    # Never echo the exception text: it can contain connection details or row parameters.
    _fail(f"Could not read the database ({type(exc).__name__}). Check DATABASE_URL and that the database is reachable.")


def _table_names():
    try:
        return set(sa.inspect(db.engine).get_table_names())
    except SQLAlchemyError as exc:
        _db_error(exc)


def _require_tables(required):
    missing = sorted(set(required) - _table_names())
    if missing:
        _fail("The database schema is missing (" + ", ".join(missing) + "). This command never creates tables - "
              "apply the migrations first:  flask --app app db upgrade")


def _revision_state():
    """(current, head) Alembic revisions. Read-only: never stamps or upgrades."""
    directory = current_app.extensions["migrate"].directory
    head = ScriptDirectory(directory).get_current_head()
    with db.engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current, head


def _revision_note():
    """Non-fatal hint outside production when the database is not at the latest migration."""
    try:
        current, head = _revision_state()
    except Exception:  # advisory only
        return None
    if current != head:
        return f"Note: database revision is {current or 'unstamped'}, latest is {head}. Consider: flask --app app db upgrade"
    return None


def _require_head_revision():
    """Production: the database must be EXACTLY at Alembic head, otherwise refuse (fail closed)."""
    try:
        current, head = _revision_state()
    except Exception as exc:
        _fail(f"Could not determine the database migration revision ({type(exc).__name__}); refusing in production. "
              "Nothing was created.")
    if current != head:
        _fail(f"The database migration revision is {current or 'unstamped'} but production requires exactly the latest "
              f"({head}). Apply the migrations first:  flask --app app db upgrade   Nothing was created.")


def _secure_input_available():
    """True only when stdin is an interactive terminal whose echo can be switched off."""
    try:
        if not sys.stdin.isatty():
            return False
    except Exception:
        return False
    if os.name == "nt":  # getpass uses msvcrt.getwch(): no echo
        return True
    try:
        import termios
        termios.tcgetattr(sys.stdin.fileno())
        return True
    except Exception:
        return False


@contextmanager
def _no_visible_password_fallback():
    """getpass silently falls back to VISIBLE input (with a GetPassWarning) when it cannot hide typing.
    In production that warning becomes a refusal."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            yield
        except getpass.GetPassWarning:
            _fail("Secure hidden password input is unavailable, so the password was not accepted. "
                  "Nothing was created. Run this command from an interactive terminal.")


def _ask(prompt, given, validator, hide=False, guard=False):
    """Use `given` (from a command-line option) if present, otherwise prompt up to MAX_ATTEMPTS times."""
    if given is not None:
        problem = validator(given.strip())
        if problem:
            _fail(problem)
        return given.strip()
    for _ in range(MAX_ATTEMPTS):
        if hide and guard:
            with _no_visible_password_fallback():
                value = click.prompt(prompt, hide_input=True, confirmation_prompt=True, show_default=False).strip()
        else:
            value = click.prompt(prompt, hide_input=hide, confirmation_prompt=hide, default="" if not hide else None,
                                 show_default=False).strip()
        problem = validator(value)
        if not problem:
            return value
        click.echo(problem, err=True)
    _fail("Too many invalid attempts. Nothing was created.")


# ------------------------------------------------------------------ create-teacher

def _name_problem(name):
    if not name:
        return "Name is required."
    if any(ord(c) < 32 for c in name):
        return "Name contains invalid characters."
    return first_too_long([("Name", name, User.name)])


@click.command("create-teacher")
@click.option("--name", default=None, help="Teacher's full name (prompted if omitted).")
@click.option("--email", default=None, help="Teacher's email address (prompted if omitted).")
@with_appcontext
def create_teacher(name, email):
    """Create a teacher account. The password is always prompted for (hidden), never an option."""
    production = current_app.config.get("ENVIRONMENT") == "production"
    if production and not _secure_input_available():
        _fail("Secure hidden password input is unavailable (production needs an interactive terminal that can hide "
              "typed characters). Nothing was created. Run this command from a normal terminal window.")
    _require_tables(["users"])
    if production:
        _require_head_revision()
    else:
        note = _revision_note()
        if note:
            click.echo(note, err=True)

    name = _ask("Name", name, _name_problem)
    email = _ask("Email", email, email_problem).lower()
    try:
        if User.query.filter(func.lower(User.email) == email).first():
            _fail("An account with that email already exists. Nothing was changed.")
    except SQLAlchemyError as exc:
        db.session.rollback()
        _db_error(exc)

    def check_password(value):
        return password_problem(value, strict=True, name=name, email=email)

    password = _ask("Password (hidden, min 12 characters)", None, check_password, hide=True, guard=production)

    try:
        user = User(name=name, email=email, role="teacher")  # role is assigned explicitly
        user.set_password(password)                          # existing scrypt hashing; plaintext not stored
        db.session.add(user)
        db.session.commit()
        user_id = user.id
    except IntegrityError:
        db.session.rollback()
        _fail("An account with that email already exists. Nothing was changed.")
    except SQLAlchemyError as exc:
        db.session.rollback()
        _fail(f"The teacher account could not be saved ({type(exc).__name__}). Nothing was changed.")
    finally:
        password = None

    click.echo(f"Teacher account created (id {user_id}, {email}). They can log in on the Teacher tab.")


# ------------------------------------------------------------------ seed-demo

def seed_demo_blockers(config):
    """Why demo seeding must NOT run against this configuration, or None if it is allowed.

    Checked before any database connection is made. Demo data is local-only: development/testing
    environments AND a SQLite database. Any other backend (PostgreSQL, local or remote) is refused.
    """
    env = config.get("ENVIRONMENT")
    if env not in SEEDABLE_ENVIRONMENTS:
        return f"Demo seeding is disabled in the '{env}' environment (allowed: {', '.join(SEEDABLE_ENVIRONMENTS)})."
    try:
        backend = make_url(config.get("SQLALCHEMY_DATABASE_URI", "")).get_backend_name()
    except Exception:
        return "The database URL could not be understood; refusing to seed."
    if backend != "sqlite":
        return "Demo seeding only works on a local SQLite database; it never touches PostgreSQL or any remote database."
    return None


def _sqlite_target():
    database = make_url(current_app.config["SQLALCHEMY_DATABASE_URI"]).database
    return None if database in (None, "", ":memory:") else database


def _row_counts():
    return {t.name: db.session.query(func.count()).select_from(t).scalar() for t in db.metadata.sorted_tables}


def _backup(path):
    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    target = f"{path}.{stamp}.bak"
    src = sqlite3.connect(path)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return target


@click.command("seed-demo")
@click.option("--reset", is_flag=True, help="Erase ALL rows first (tables are kept). Needs typed confirmation.")
@click.option("--yes", "-y", is_flag=True, help="Skip the plain 'seed now?' prompt (never bypasses --reset).")
@with_appcontext
def seed_demo(reset, yes):
    """Load the demo dataset into an EMPTY local development SQLite database."""
    blocker = seed_demo_blockers(current_app.config)
    if blocker:
        _fail(blocker + " Nothing was changed.")

    _require_tables([t.name for t in db.metadata.sorted_tables])
    counts = _row_counts()
    existing = {name: n for name, n in counts.items() if n}
    target = _sqlite_target() or "an in-memory database"

    if existing and not reset:
        listing = ", ".join(f"{n} {name}" for name, n in existing.items())
        _fail(f"The database already contains data ({listing}); it was left untouched. "
              "To erase it and reseed, run again with --reset (a backup copy is made first).")

    if existing and reset:
        click.echo(f"--reset will DELETE every row in: {target}", err=True)
        click.echo("  " + ", ".join(f"{n} {name}" for name, n in existing.items()), err=True)
        typed = click.prompt(f"Type {RESET_PHRASE} to confirm", default="", show_default=False)
        if typed != RESET_PHRASE:
            _fail("Confirmation not given. Nothing was changed.")
        if _sqlite_target() and os.path.exists(_sqlite_target()):
            click.echo(f"Backup written: {_backup(_sqlite_target())}")
    elif not yes:
        click.confirm(f"Seed demo data into {target}?", abort=True)

    from services.demo_data import populate_demo_data

    try:
        if existing:  # reset: delete rows only (child tables first); no DDL, tables and migrations stay intact
            for table in reversed(db.metadata.sorted_tables):
                db.session.execute(table.delete())
        summary = populate_demo_data()
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        _fail(f"Seeding failed ({type(exc).__name__}); all changes were rolled back.")

    click.echo(f"Demo data created: {summary['users']} users, {summary['topics']} topics (10 questions each), "
               f"{summary['doubts']} doubts, attempts for {summary['students_with_attempts']} students.")
    click.echo("Demo logins (public, local development ONLY): teacher@example.com / Teacher@123, "
               "student@example.com / Student@123")


@click.command("train-risk-model")
def train_risk_model():
    """Retrain the student-risk model from the documented synthetic dataset (the only way in production).

    Training is CPU-heavy and rewrites models_ml/, so it is never triggered by a public web request in
    production. Run it deliberately, review the metrics, and commit the new artifact."""
    from services.ml.train_risk_model import train
    train()
    click.echo("Risk model retrained from the documented synthetic dataset.")


def register_cli(app):
    app.cli.add_command(train_risk_model)
    app.cli.add_command(create_teacher)
    app.cli.add_command(seed_demo)
