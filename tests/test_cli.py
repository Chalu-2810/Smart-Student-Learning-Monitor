"""Phase 2 / Step 5: create-teacher, seed-demo and the guarded seed.py.

All databases are temporary. The developer's database.db is never opened by these tests, and seed.py is
only ever run in subprocesses against temporary databases.
"""
import hashlib
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

import app as app_module
import cli
from app import create_app
from config import build_config
from models import db
from models.models import (Doubt, LearningActivity, QuizAnswer, QuizAttempt, QuizQuestion, Topic, User)
from services.validation import email_problem, password_problem

ROOT = Path(__file__).resolve().parent.parent
GOOD_PW = "Tr1cky-Horse-Battery-7"
PG_REMOTE = "postgresql://u:p@ep-example-123.us-east-2.aws.neon.tech/neondb?sslmode=require"


def sqlite_url(path):
    return f"sqlite:///{path}"


def make_app(path, env="testing", migrated=True, **extra):
    app = create_app({"APP_ENV": env, "DATABASE_URL": sqlite_url(path), **extra})
    if migrated:
        with app.app_context():
            db.create_all()
    return app


def production_app_on_sqlite(path, monkeypatch, migrated="head", secure_input=True):
    """Real production validation (strong secret, flags, TLS URL) but SQLite as the actual store:
    the closest in-process stand-in for 'production config + already-migrated database' without a live
    PostgreSQL server."""
    prod_env = {"APP_ENV": "production", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE}
    cfg = build_config(prod_env)  # all production checks run here
    cfg["SQLALCHEMY_DATABASE_URI"] = sqlite_url(path)
    cfg["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
    monkeypatch.setattr(app_module, "build_config", lambda environ=None: cfg)
    app = create_app({})
    assert app.config["ENVIRONMENT"] == "production" and app.config["AUTO_CREATE_DB"] is False
    if secure_input:  # CliRunner's stdin is not a terminal; tests that need it pretend it is
        monkeypatch.setattr(cli, "_secure_input_available", lambda: True)
    if migrated == "head":
        import flask_migrate
        with app.app_context():
            flask_migrate.upgrade(directory=str(ROOT / "migrations"))  # real migrations, stamped at head
    elif migrated == "create_all":
        with app.app_context():
            db.create_all()  # tables exist but no migration history
    return app


def invoke(app, args, input=None):
    return app.test_cli_runner().invoke(args=args, input=input)


def users(app):
    with app.app_context():
        return [(u.id, u.name, u.email, u.role, u.password_hash) for u in User.query.order_by(User.id)]


def table_counts(app):
    with app.app_context():
        return {t.name: db.session.query(db.func.count()).select_from(t).scalar() for t in db.metadata.sorted_tables}


def data_hash(path):
    con = sqlite3.connect(path)
    try:
        h = hashlib.sha256()
        for (t,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' order by 1"):
            for row in con.execute(f"select * from {t} order by 1"):
                h.update(repr((t, row)).encode())
        return h.hexdigest()
    finally:
        con.close()


def teacher_input(password=GOOD_PW, confirm=None):
    return f"{password}\n{confirm if confirm is not None else password}\n"


# ================================================================== create-teacher

def test_create_teacher_success_with_prompts(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher"], input="Ms. Ada Lovelace\nAda@School.org\n" + teacher_input())
    assert r.exit_code == 0, r.output
    assert "Teacher account created" in r.output and "ada@school.org" in r.output
    (uid, name, email, role, pw_hash), = users(app)
    assert (name, email, role) == ("Ms. Ada Lovelace", "ada@school.org", "teacher")


def test_create_teacher_with_options_prompts_only_for_the_password(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "Bob Teacher", "--email", "bob@school.org"], input=teacher_input())
    assert r.exit_code == 0, r.output
    assert users(app)[0][3] == "teacher"


def test_there_is_no_password_option_and_no_default_password(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "B", "--email", "b@school.org", "--password", "x"])
    assert r.exit_code == 2 and "No such option" in r.output
    # empty password / immediate end of input never creates an account
    r = invoke(app, ["create-teacher", "--name", "Bob Teacher", "--email", "bob@school.org"], input="\n\n\n")
    assert r.exit_code != 0 and users(app) == []


def test_teacher_can_log_in_and_has_teacher_access(tmp_path):
    app = make_app(tmp_path / "t.db")
    invoke(app, ["create-teacher", "--name", "Carol Prof", "--email", "carol@school.org"], input=teacher_input())
    c = app.test_client()
    assert c.post("/login", data={"email": "carol@school.org", "password": GOOD_PW, "role": "teacher"}).status_code == 302
    assert c.get("/teacher/dashboard").status_code == 200
    with app.app_context():
        assert User.query.filter_by(email="carol@school.org").one().is_teacher()


def test_password_is_hashed_and_plaintext_is_never_exposed(tmp_path, caplog):
    path = tmp_path / "t.db"
    app = make_app(path)
    with caplog.at_level(logging.DEBUG):
        r = invoke(app, ["create-teacher", "--name", "Dan Prof", "--email", "dan@school.org"], input=teacher_input())
    assert r.exit_code == 0
    pw_hash = users(app)[0][4]
    assert pw_hash.startswith("scrypt:") and GOOD_PW not in pw_hash          # existing werkzeug hashing
    with app.app_context():
        assert User.query.one().check_password(GOOD_PW)
    assert GOOD_PW not in r.output and pw_hash not in r.output               # stdout + stderr
    assert GOOD_PW not in caplog.text and pw_hash not in caplog.text        # logs
    assert GOOD_PW.encode() not in path.read_bytes()                         # nothing plaintext on disk


def test_password_prompt_does_not_echo(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "Eve Prof", "--email", "eve@school.org"], input=teacher_input())
    assert GOOD_PW not in r.output  # CliRunner would include echoed input in the output


def test_duplicate_email_is_rejected_case_insensitively_and_changes_nothing(tmp_path):
    app = make_app(tmp_path / "t.db")
    invoke(app, ["create-teacher", "--name", "Fay Prof", "--email", "fay@school.org"], input=teacher_input())
    before = users(app)
    for email in ("fay@school.org", "FAY@School.org"):
        r = invoke(app, ["create-teacher", "--name", "Other", "--email", email], input=teacher_input("Another-Str0ng-Pass!"))
        assert r.exit_code != 0 and "already exists" in r.output
    assert users(app) == before


def test_existing_student_with_same_email_blocks_teacher_creation(tmp_path):
    app = make_app(tmp_path / "t.db")
    with app.app_context():
        s = User(name="Stu", email="stu@school.org", role="student")
        s.set_password("whatever1")
        db.session.add(s)
        db.session.commit()
    r = invoke(app, ["create-teacher", "--name", "Stu T", "--email", "stu@school.org"], input=teacher_input())
    assert r.exit_code != 0 and "already exists" in r.output
    assert [u[3] for u in users(app)] == ["student"]  # not promoted, not overwritten


@pytest.mark.parametrize("name,email,why", [
    ("", "a@school.org", "Name is required"),
    ("x" * 121, "a@school.org", "at most 120"),
    ("Bad\nName", "a@school.org", "invalid characters"),
    ("Okay Name", "", "Email is required"),
    ("Okay Name", "not-an-email", "valid email"),
    ("Okay Name", "a@b", "valid email"),
    ("Okay Name", "a b@school.org", "valid email"),
    ("Okay Name", "e" * 115 + "@school.org", "valid email"),
])
def test_invalid_name_or_email_options_are_rejected(tmp_path, name, email, why):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", name, "--email", email], input=teacher_input())
    assert r.exit_code != 0 and why in r.output
    assert users(app) == []


@pytest.mark.parametrize("password", [
    "short1A!", "Teacher@123", "Student@123", "password12345", "Password-Is-Long-Enough", "aaaaaaaaaaaaaaaa",
    "grace-hopper-2024", "x" * 129,
])
def test_weak_or_default_passwords_are_rejected(tmp_path, password):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "Grace Hopper", "--email", "grace@school.org"],
               input=(password + "\n") * 6)
    assert r.exit_code != 0 and users(app) == []
    assert password not in r.output or len(password) < 6


def test_mismatched_password_confirmation_aborts_without_creating_anything(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "Hal Prof", "--email", "hal@school.org"],
               input=teacher_input(GOOD_PW, "Different-Password-1!"))
    assert r.exit_code != 0 and users(app) == []


def test_weak_password_can_be_retyped_at_the_prompt(tmp_path):
    app = make_app(tmp_path / "t.db")
    r = invoke(app, ["create-teacher", "--name", "Ivy Prof", "--email", "ivy@school.org"],
               input="weak\nweak\n" + teacher_input())
    assert r.exit_code == 0 and len(users(app)) == 1


def test_password_policy_functions_directly():
    assert password_problem("abcdef") is None                       # signup policy unchanged: 6+ characters
    assert password_problem("abcde") is not None
    assert password_problem(GOOD_PW, strict=True, name="Ada", email="ada@x.org") is None
    assert "name or email" in password_problem("ada.lovelace-2024-xyz", strict=True, name="Ada Lovelace", email="ada.lovelace@x.org")
    assert email_problem("a@b.co") is None and email_problem("a@b") is not None


def test_signup_policy_is_unchanged(tmp_path):
    app = make_app(tmp_path / "t.db")
    c = app.test_client()
    r = c.post("/signup", data={"name": "S", "email": "s@x.com", "password": "12345", "confirm_password": "12345", "role": "student"})
    assert "at least 6 characters" in r.get_data(as_text=True)
    r = c.post("/signup", data={"name": "S", "email": "s@x.com", "password": "123456", "confirm_password": "123456", "role": "student"})
    assert r.status_code == 302


def test_create_teacher_does_not_create_tables(tmp_path):
    path = tmp_path / "empty.db"
    app = make_app(path, migrated=False)
    r = invoke(app, ["create-teacher", "--name", "Jo Prof", "--email", "jo@school.org"], input=teacher_input())
    assert r.exit_code != 0 and "flask --app app db upgrade" in r.output
    con = sqlite3.connect(path)
    assert con.execute("select count(*) from sqlite_master where type='table'").fetchone()[0] == 0
    con.close()


def test_create_teacher_works_with_production_configuration(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "prod.db", monkeypatch)
    r = invoke(app, ["create-teacher", "--name", "Kim Principal", "--email", "kim@school.org"], input=teacher_input())
    assert r.exit_code == 0, r.output
    assert users(app)[0][3] == "teacher"
    # public teacher signup is still closed in production
    # (production has CSRF protection on, so these are real browser-style submissions with a token)
    import re
    c = app.test_client()  # production cookies are Secure and CSRF is strict over HTTPS: behave like a browser on https
    https = {"base_url": "https://localhost", "headers": {"Referer": "https://localhost/"}}

    def token(path):
        return re.search(r'name="csrf_token" value="([^"]+)"', c.get(path, base_url=https["base_url"]).get_data(as_text=True))[1]

    resp = c.post("/signup", data={"name": "X", "email": "x@x.com", "password": "123456", "confirm_password": "123456",
                                   "role": "teacher", "csrf_token": token("/signup")}, **https)
    assert resp.status_code == 403
    assert len(users(app)) == 1
    # and the production teacher can log in
    assert c.post("/login", data={"email": "kim@school.org", "password": GOOD_PW, "role": "teacher",
                                  "csrf_token": token("/login?role=teacher")}, **https).status_code == 302


def test_create_teacher_in_production_does_not_create_tables(tmp_path, monkeypatch):
    path = tmp_path / "prod_empty.db"
    app = production_app_on_sqlite(path, monkeypatch, migrated=None)
    r = invoke(app, ["create-teacher", "--name", "Kim", "--email", "kim@school.org"], input=teacher_input())
    assert r.exit_code != 0
    con = sqlite3.connect(path)
    assert con.execute("select count(*) from sqlite_master where type='table'").fetchone()[0] == 0
    con.close()


def test_failed_commit_rolls_back_and_leaks_nothing(tmp_path, monkeypatch, caplog):
    app = make_app(tmp_path / "t.db")

    def boom():
        raise OperationalError("INSERT INTO users ... password_hash=?", {"password_hash": "SECRETHASH"}, Exception("disk I/O error"))

    with app.app_context():
        monkeypatch.setattr(db.session, "commit", boom)
        with caplog.at_level(logging.DEBUG):
            r = app.test_cli_runner().invoke(args=["create-teacher", "--name", "Lee Prof", "--email", "lee@school.org"],
                                             input=teacher_input())
    assert r.exit_code != 0 and "could not be saved" in r.output and "Nothing was changed" in r.output
    assert "SECRETHASH" not in r.output + caplog.text and GOOD_PW not in r.output + caplog.text
    monkeypatch.undo()
    assert users(app) == []


def test_unique_violation_race_is_handled(tmp_path, monkeypatch):
    """The pre-check passes, but another process created the account first: the DB constraint decides."""
    app = make_app(tmp_path / "t.db")
    with app.app_context():
        other = User(name="Existing", email="race@school.org", role="student")
        other.set_password("whatever1")
        db.session.add(other)
        db.session.commit()
    monkeypatch.setattr(cli, "func", type("F", (), {"lower": staticmethod(lambda col: db.literal("never-matches"))}))
    r = invoke(app, ["create-teacher", "--name", "Race Prof", "--email", "race@school.org"], input=teacher_input())
    assert r.exit_code != 0 and "already exists" in r.output
    assert len(users(app)) == 1


def test_unreachable_database_message_hides_connection_details(tmp_path, monkeypatch):
    app = make_app(tmp_path / "t.db")

    def boom(*a, **k):
        raise OperationalError("stmt", {}, Exception("could not connect to host db.example.com user admin password hunter2"))

    monkeypatch.setattr(cli, "_table_names", lambda: (_ for _ in ()).throw(
        __import__("click").ClickException("Could not read the database (OperationalError). Check DATABASE_URL and that the database is reachable.")))
    r = invoke(app, ["create-teacher", "--name", "Mo", "--email", "mo@school.org"], input=teacher_input())
    assert r.exit_code != 0 and "hunter2" not in r.output and "db.example.com" not in r.output


# ================================================================== seed-demo guards (pure + in-process)

def test_seed_blockers_pure_function():
    ok = {"ENVIRONMENT": "development", "SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/x.db"}
    assert cli.seed_demo_blockers(ok) is None
    assert cli.seed_demo_blockers({**ok, "ENVIRONMENT": "testing", "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"}) is None
    assert "production" in cli.seed_demo_blockers({**ok, "ENVIRONMENT": "production"})
    assert "SQLite" in cli.seed_demo_blockers({**ok, "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://u:p@localhost/db"})
    assert "SQLite" in cli.seed_demo_blockers({**ok, "SQLALCHEMY_DATABASE_URI": PG_REMOTE})
    assert cli.seed_demo_blockers({**ok, "ENVIRONMENT": None}) is not None
    assert cli.seed_demo_blockers({"ENVIRONMENT": "development"}) is not None  # missing URL -> refuse


def test_seed_demo_refuses_production_before_touching_any_database():
    app = create_app({"APP_ENV": "production", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE})
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "production" in r.output and "Nothing was changed" in r.output
    r = invoke(app, ["seed-demo", "--reset", "--yes"], input="RESET\n")
    assert r.exit_code != 0 and "production" in r.output


def test_seed_demo_refuses_production_even_on_a_sqlite_file(tmp_path, monkeypatch):
    path = tmp_path / "prod.db"
    app = production_app_on_sqlite(path, monkeypatch)
    before = data_hash(path)
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "production" in r.output
    assert table_counts(app)["users"] == 0 and data_hash(path) == before


@pytest.mark.parametrize("url", [PG_REMOTE, "postgresql://u:p@localhost/db"])
def test_seed_demo_refuses_postgres_even_in_development_with_a_strong_secret(url):
    app = create_app({"APP_ENV": "development", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": url})
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "SQLite" in r.output and "Nothing was changed" in r.output


def test_testing_environment_with_postgres_is_also_refused():
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": "postgresql://u:p@localhost/db"})
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "SQLite" in r.output


def test_seed_demo_never_creates_tables(tmp_path):
    path = tmp_path / "noschema.db"
    app = make_app(path, migrated=False)
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "flask --app app db upgrade" in r.output
    con = sqlite3.connect(path)
    assert con.execute("select count(*) from sqlite_master where type='table'").fetchone()[0] == 0
    con.close()


def test_seed_demo_into_empty_database_matches_the_original_demo_structure(tmp_path):
    app = make_app(tmp_path / "demo.db")
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code == 0, r.output
    counts = table_counts(app)
    assert counts == {"users": 6, "topics": 3, "quiz_questions": 30, "doubts": 10, "quiz_attempts": counts["quiz_attempts"],
                      "quiz_answers": counts["quiz_answers"], "learning_activities": 50}
    assert counts["quiz_attempts"] > 0 and counts["quiz_answers"] == counts["quiz_attempts"] * 10
    with app.app_context():
        assert {u.email: u.role for u in User.query.all()}["teacher@example.com"] == "teacher"
        assert User.query.filter_by(role="student").count() == 5
    c = app.test_client()
    assert c.post("/login", data={"email": "teacher@example.com", "password": "Teacher@123", "role": "teacher"}).status_code == 302


def test_seed_demo_asks_for_confirmation_without_yes(tmp_path):
    app = make_app(tmp_path / "demo.db")
    r = invoke(app, ["seed-demo"], input="n\n")
    assert r.exit_code != 0 and table_counts(app)["users"] == 0
    r = invoke(app, ["seed-demo"], input="y\n")
    assert r.exit_code == 0 and table_counts(app)["users"] == 6


def test_seed_demo_refuses_an_already_seeded_database_and_changes_nothing(tmp_path):
    path = tmp_path / "demo.db"
    app = make_app(path)
    assert invoke(app, ["seed-demo", "--yes"]).exit_code == 0
    before = data_hash(path)
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "already contains data" in r.output and "--reset" in r.output
    assert data_hash(path) == before


def test_seed_demo_never_overwrites_existing_users_or_students(tmp_path):
    path = tmp_path / "real.db"
    app = make_app(path)
    with app.app_context():  # a real-looking account that even uses a demo email
        u = User(name="Real Student", email="student@example.com", role="student")
        u.set_password("MyOwnPassw0rd")
        db.session.add(u)
        db.session.commit()
    before = (users(app), data_hash(path))
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "already contains data" in r.output
    assert (users(app), data_hash(path)) == before


def test_reset_requires_typed_confirmation_and_yes_does_not_bypass_it(tmp_path):
    path = tmp_path / "demo.db"
    app = make_app(path)
    invoke(app, ["seed-demo", "--yes"])
    before = data_hash(path)
    for answer in ("", "y\n", "reset\n", "yes\n"):
        r = invoke(app, ["seed-demo", "--reset", "--yes"], input=answer)
        assert r.exit_code != 0
        assert data_hash(path) == before
    assert list(tmp_path.glob("*.bak")) == []  # no backup either: nothing happened


def test_reset_with_confirmation_backs_up_deletes_rows_not_tables_and_reseeds(tmp_path):
    path = tmp_path / "demo.db"
    app = make_app(path)
    invoke(app, ["seed-demo", "--yes"])
    with app.app_context():
        extra = User(name="Extra", email="extra@x.com", role="student")
        extra.set_password("whatever1")
        db.session.add(extra)
        db.session.commit()
    before = data_hash(path)
    r = invoke(app, ["seed-demo", "--reset"], input="RESET\n")
    assert r.exit_code == 0, r.output
    backups = list(tmp_path.glob("demo.db.*.bak"))
    assert len(backups) == 1 and data_hash(backups[0]) == before          # backup holds the pre-reset data
    assert "Backup written" in r.output
    counts = table_counts(app)
    assert counts["users"] == 6 and counts["topics"] == 3                  # reseeded; 'extra' is gone
    con = sqlite3.connect(path)                                            # tables intact (no DDL)
    assert {t for (t,) in con.execute("select name from sqlite_master where type='table'")} == set(counts)
    con.close()


def test_failed_seed_rolls_back_completely(tmp_path, monkeypatch):
    app = make_app(tmp_path / "demo.db")
    import services.demo_data as demo
    monkeypatch.setattr(demo, "classify", lambda text: (_ for _ in ()).throw(RuntimeError("boom")))
    r = invoke(app, ["seed-demo", "--yes"])
    assert r.exit_code != 0 and "rolled back" in r.output
    assert sum(table_counts(app).values()) == 0   # users/topics/questions were flushed, then rolled back


def test_failed_reset_keeps_the_original_data(tmp_path, monkeypatch):
    path = tmp_path / "demo.db"
    app = make_app(path)
    invoke(app, ["seed-demo", "--yes"])
    before = data_hash(path)
    import services.demo_data as demo
    monkeypatch.setattr(demo, "classify", lambda text: (_ for _ in ()).throw(RuntimeError("boom")))
    r = invoke(app, ["seed-demo", "--reset"], input="RESET\n")
    assert r.exit_code != 0 and "rolled back" in r.output
    assert data_hash(path) == before              # deletes were rolled back too


# ================================================================== seed.py and fail-closed behaviour (subprocess)

def run(cmd, env_extra, input_text=None):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", **env_extra}
    return subprocess.run([sys.executable, *cmd], cwd=ROOT, env=env, input=input_text, capture_output=True, text=True)


@pytest.fixture
def migrated_db(tmp_path):
    path = tmp_path / "seed.db"
    env = {"APP_ENV": "development", "DATABASE_URL": sqlite_url(path)}
    r = run(["-m", "flask", "--app", "app", "db", "upgrade"], env)
    assert r.returncode == 0, r.stderr
    return path, env


def test_seed_py_without_app_env_fails_closed():
    r = run(["seed.py", "--yes"], {})
    assert r.returncode != 0 and "APP_ENV is not set" in r.stderr


def test_cli_commands_do_not_bypass_fail_closed_config():
    for cmd in (["-m", "flask", "--app", "app", "seed-demo"], ["-m", "flask", "--app", "app", "create-teacher"]):
        r = run(cmd, {})
        assert r.returncode != 0 and "APP_ENV" in r.stderr
        r = run(cmd, {"APP_ENV": "prodution", "DATABASE_URL": "sqlite:///:memory:"})
        assert r.returncode != 0 and "invalid value" in r.stderr


def test_seed_py_refuses_production():
    env = {"APP_ENV": "production", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE}
    r = run(["seed.py", "--yes"], env)
    assert r.returncode != 0 and "production" in r.stderr and "Nothing was changed" in r.stderr
    r = run(["seed.py", "--reset", "--yes"], env, input_text="RESET\n")
    assert r.returncode != 0 and "production" in r.stderr


def test_seed_py_refuses_remote_database_in_development():
    env = {"APP_ENV": "development", "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE}
    r = run(["seed.py", "--yes"], env)
    assert r.returncode != 0 and "SQLite" in r.stderr


def test_seed_py_does_not_create_tables_on_an_unmigrated_database(tmp_path):
    path = tmp_path / "raw.db"
    r = run(["seed.py", "--yes"], {"APP_ENV": "development", "DATABASE_URL": sqlite_url(path)})
    assert r.returncode != 0 and "db upgrade" in r.stderr
    assert not path.exists() or sqlite3.connect(path).execute("select count(*) from sqlite_master").fetchone()[0] == 0


def test_seed_py_seeds_a_migrated_empty_database_then_refuses_to_run_again(migrated_db):
    path, env = migrated_db
    r = run(["seed.py", "--yes"], env)
    assert r.returncode == 0, r.stderr
    assert "Demo data created" in r.stdout
    con = sqlite3.connect(path)
    assert con.execute("select count(*) from users").fetchone()[0] == 6
    assert con.execute("select version_num from alembic_version").fetchone()[0] == "0002"   # migrations untouched
    con.close()
    before = data_hash(path)
    r = run(["seed.py", "--yes"], env)
    assert r.returncode != 0 and "already contains data" in r.stderr
    assert data_hash(path) == before


def test_seed_py_reset_needs_typed_confirmation_and_keeps_tables(migrated_db):
    path, env = migrated_db
    run(["seed.py", "--yes"], env)
    before = data_hash(path)
    r = run(["seed.py", "--reset", "--yes"], env, input_text="no\n")
    assert r.returncode != 0 and data_hash(path) == before
    r = run(["seed.py", "--reset"], env, input_text="RESET\n")
    assert r.returncode == 0, r.stderr
    assert len(list(path.parent.glob("seed.db.*.bak"))) == 1
    con = sqlite3.connect(path)
    names = {t for (t,) in con.execute("select name from sqlite_master where type='table'")}
    assert {"users", "alembic_version", "learning_activities"} <= names
    idx = {i for (i,) in con.execute("select name from sqlite_master where type='index'")}
    assert "ix_learning_activities_student_id" in idx
    con.close()


def test_importing_seed_py_has_no_side_effects(migrated_db):
    path, env = migrated_db
    before = data_hash(path)
    r = run(["-c", "import seed"], env)
    assert r.returncode == 0, r.stderr
    assert data_hash(path) == before


def test_no_destructive_ddl_in_seeding_code_and_no_automatic_seeding():
    for name in ("seed.py", "cli.py", "services/demo_data.py"):
        text = (ROOT / name).read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(("#", '"""')))
        assert not re.search(r"\b(drop_all|create_all|drop_table|DROP\s+TABLE)\b", code), name
    for name in ("app.py", "migrations/env.py", "migrations/versions/0001_baseline.py",
                 "migrations/versions/0002_add_learning_activity_indexes.py", "Procfile"):
        assert not re.search(r"seed", (ROOT / name).read_text(), re.I), f"{name} must not reference seeding"
