"""Phase 2 / Step 6: production hardening of `flask create-teacher`.

1. In production the database must be EXACTLY at Alembic head (not merely warned about).
2. In production a password is never accepted through visible (echoed) input.
"""
import getpass
import os
import secrets
import subprocess
import sys
import warnings

import click
import flask_migrate
import pytest

import cli
from tests.test_cli import (GOOD_PW, PG_REMOTE, ROOT, invoke, make_app, production_app_on_sqlite, teacher_input, users)

ARGS = ["create-teacher", "--name", "Nia Principal", "--email", "nia@school.org"]


# ------------------------------------------------------------------ 1. exactly at head in production

def test_production_creates_teacher_when_database_is_at_head(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch)
    r = invoke(app, ARGS, input=teacher_input())
    assert r.exit_code == 0, r.output
    assert users(app)[0][3] == "teacher"


def test_production_refuses_an_unstamped_database(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch, migrated="create_all")  # tables, no history
    r = invoke(app, ARGS, input=teacher_input())
    assert r.exit_code != 0 and "unstamped" in r.output and "exactly the latest" in r.output
    assert "flask --app app db upgrade" in r.output and "Nothing was created" in r.output
    assert users(app) == []


def test_production_refuses_a_database_behind_head(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch, migrated=None)
    with app.app_context():
        flask_migrate.upgrade(directory=str(ROOT / "migrations"), revision="0001")  # one revision behind
    r = invoke(app, ARGS, input=teacher_input())
    assert r.exit_code != 0 and "0001" in r.output and "0002" in r.output
    assert users(app) == []


def test_production_refuses_when_the_revision_cannot_be_determined(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch)

    def boom():
        raise RuntimeError("cannot read alembic_version")

    monkeypatch.setattr(cli, "_revision_state", boom)
    r = invoke(app, ARGS, input=teacher_input())
    assert r.exit_code != 0 and "refusing in production" in r.output and "RuntimeError" in r.output
    assert "cannot read" not in r.output  # no raw exception text
    assert users(app) == []


def test_production_refusal_does_not_stamp_or_upgrade(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch, migrated="create_all")
    import sqlite3
    invoke(app, ARGS, input=teacher_input())
    con = sqlite3.connect(tmp_path / "p.db")
    assert "alembic_version" not in {t for (t,) in con.execute("select name from sqlite_master where type='table'")}
    con.close()


def test_non_production_environments_still_only_warn(tmp_path):
    app = make_app(tmp_path / "d.db")  # testing env, tables created without migration history
    r = invoke(app, ARGS, input=teacher_input())
    assert r.exit_code == 0 and len(users(app)) == 1
    assert "Note: database revision is unstamped" in r.output


# ------------------------------------------------------------------ 2. no visible password fallback in production

def test_production_refuses_without_an_interactive_terminal_before_touching_the_database(tmp_path, monkeypatch):
    app = production_app_on_sqlite(tmp_path / "p.db", monkeypatch, secure_input=False)
    monkeypatch.undo() if False else None

    def forbidden(*a, **k):
        raise AssertionError("database must not be touched before the input check")

    monkeypatch.setattr(cli, "_table_names", forbidden)
    monkeypatch.setattr(cli, "_revision_state", forbidden)
    r = invoke(app, ARGS, input=teacher_input())  # CliRunner stdin is not a terminal
    assert r.exit_code != 0 and "Secure hidden password input is unavailable" in r.output
    assert GOOD_PW not in r.output and users(app) == []


def test_secure_input_check_is_false_for_pipes_and_files(tmp_path, monkeypatch):
    assert cli._secure_input_available() is False  # pytest's stdin is not a terminal
    with open(tmp_path / "f.txt", "w+") as handle:
        monkeypatch.setattr(sys, "stdin", handle)
        assert cli._secure_input_available() is False


def test_getpass_visible_fallback_warning_becomes_a_refusal():
    with pytest.raises(click.ClickException, match="Secure hidden password input is unavailable"):
        with cli._no_visible_password_fallback():
            warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)


def test_the_guard_is_scoped_and_does_not_hide_other_errors():
    with pytest.raises(ValueError):
        with cli._no_visible_password_fallback():
            raise ValueError("unrelated")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(getpass.GetPassWarning):  # outside the guard, behaviour is unchanged
            warnings.warn("x", getpass.GetPassWarning)


def _spy_guard(monkeypatch):
    from contextlib import contextmanager
    seen = []
    real = cli._no_visible_password_fallback

    @contextmanager
    def spy():
        seen.append("guard")
        with real():
            yield

    monkeypatch.setattr(cli, "_no_visible_password_fallback", spy)
    return seen


def test_production_password_prompt_is_guarded(tmp_path, monkeypatch):
    seen = _spy_guard(monkeypatch)
    prod = production_app_on_sqlite(tmp_path / "p.db", monkeypatch)
    r = invoke(prod, ARGS, input=teacher_input())
    assert r.exit_code == 0, r.output
    assert seen == ["guard"]


def test_development_password_prompt_is_not_guarded(tmp_path, monkeypatch):
    seen = _spy_guard(monkeypatch)
    dev = make_app(tmp_path / "d.db")
    r = invoke(dev, ARGS, input=teacher_input())
    assert r.exit_code == 0, r.output
    assert seen == []


def _run_prod_cli(stdin):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "APP_ENV": "production",
           "SECRET_KEY": secrets.token_urlsafe(48), "DATABASE_URL": PG_REMOTE}
    return subprocess.run([sys.executable, "-m", "flask", "--app", "app", "create-teacher"], cwd=ROOT, env=env,
                          stdin=stdin, input=None if stdin is not None else "Name\nx@y.org\npw\npw\n",
                          capture_output=True, text=True)


def test_real_process_in_production_with_piped_stdin_refuses_and_never_connects():
    r = _run_prod_cli(stdin=None)  # input is piped (not a terminal); the database host is unreachable
    assert r.returncode != 0
    assert "Secure hidden password input is unavailable" in r.stderr
    assert "Traceback" not in r.stderr and "connect" not in r.stderr.lower()
    assert "Password input may be echoed" not in r.stderr + r.stdout  # never fell back to visible input


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX pseudo-terminal")
def test_secure_input_check_is_true_on_a_real_terminal():
    import pty
    master, slave = pty.openpty()
    try:
        r = subprocess.run([sys.executable, "-c", "import cli; print(cli._secure_input_available())"], cwd=ROOT,
                           stdin=slave, capture_output=True, text=True,
                           env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"})
        assert r.stdout.strip() == "True", r.stderr
    finally:
        os.close(master)
        os.close(slave)
