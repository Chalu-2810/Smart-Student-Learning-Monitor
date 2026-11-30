"""Phase 2 / Step 6: SQLite -> PostgreSQL content migration tooling (topics + quiz_questions only).

Integration tests run against a REAL, disposable PostgreSQL server (never Neon). Point TEST_POSTGRES_URL at any
superuser connection to a throw-away server (e.g. postgresql://postgres@127.0.0.1:54329/postgres); if none is
reachable the PostgreSQL-backed tests are skipped (not faked), unless REQUIRE_POSTGRES_TESTS=1 (set in CI), which makes it a failure. Every test gets its own freshly created database.
"""
import hashlib
import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

from scripts import migration_common as mc
from scripts import sqlite_to_postgres as migrate_cli
from scripts import verify_migration as verify_cli

ROOT = Path(__file__).resolve().parent.parent
ADMIN_URL = os.environ.get("TEST_POSTGRES_URL", "postgresql://postgres@127.0.0.1:54329/postgres")
ENV = "MIGRATION_DATABASE_URL"
PASSWORD_MARKER = "s3cr3t-Pa55word-MARKER"


# ------------------------------------------------------------------ PostgreSQL fixtures

def _admin_engine():
    return sa.create_engine(mc.make_url(ADMIN_URL).set(drivername="postgresql+psycopg"),
                            isolation_level="AUTOCOMMIT")


@pytest.fixture(scope="session")
def pg_template():
    try:
        admin = _admin_engine()
        with admin.connect() as c:
            enc = c.execute(sa.text("select pg_encoding_to_char(encoding) from pg_database "
                                    "where datname = current_database()")).scalar()
    except Exception as exc:
        if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":  # CI: a missing database must fail, never silently skip
            pytest.fail(f"REQUIRE_POSTGRES_TESTS=1 but PostgreSQL is not reachable ({type(exc).__name__})")
        pytest.skip(f"no disposable PostgreSQL reachable ({type(exc).__name__}); set TEST_POSTGRES_URL")
    assert enc == "UTF8", "the disposable server must use UTF8 (psycopg returns bytes for SQL_ASCII)"
    name = "tmpl_" + uuid.uuid4().hex[:10]
    with admin.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = mc.make_url(ADMIN_URL).set(drivername="postgresql+psycopg", database=name).render_as_string(hide_password=False)
    env = {"PATH": os.environ["PATH"], "APP_ENV": "development", "DATABASE_URL": url, "PYTHONDONTWRITEBYTECODE": "1",
           "SECRET_KEY": uuid.uuid4().hex + uuid.uuid4().hex}
    r = subprocess.run([sys.executable, "-m", "flask", "--app", "app", "db", "upgrade"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    yield name
    with admin.connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def pg(pg_template, monkeypatch):
    """A fresh, fully migrated, empty destination database. Yields (url, engine)."""
    admin = _admin_engine()
    name = "t_" + uuid.uuid4().hex[:12]
    with admin.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}" TEMPLATE "{pg_template}"'))
    url = mc.make_url(ADMIN_URL).set(drivername="postgresql+psycopg", database=name).render_as_string(hide_password=False)
    monkeypatch.setenv(ENV, url)
    engine = sa.create_engine(url)
    yield url, engine
    engine.dispose()
    with admin.connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


# ------------------------------------------------------------------ source fixture

def make_source(path, topic_ids=(1, 2, 5, 9), per_topic=2, extra_student_data=True):
    """A SQLite file with the real schema, content, and (to prove they are not copied) users + student data."""
    from models import db
    import models.models  # noqa: F401  (register tables)
    eng = sa.create_engine(f"sqlite:///{path}")
    db.metadata.create_all(eng)
    con = sqlite3.connect(path)
    qid = 100
    for t in topic_ids:
        con.execute("insert into topics (id,title,description,objectives,video_url,resource_url,created_at,is_active)"
                    " values (?,?,?,?,?,?,?,?)",
                    (t, f"Topic {t} — ünïcode", f"Desc {t}", f"Obj {t}", f"https://v.example/{t}", None,
                     f"2025-03-0{t % 9 + 1} 10:11:12.123456", 1 if t != 5 else 0))
        for k in range(per_topic):
            qid += 3
            con.execute("insert into quiz_questions (id,topic_id,question,option_a,option_b,option_c,option_d,"
                        "correct_answer) values (?,?,?,?,?,?,?,?)", (qid, t, f"Q{qid}?", "a", "b", "c", "d", "ABCD"[k % 4]))
    if extra_student_data:
        con.execute("insert into users (id,name,email,password_hash,role) values "
                    "(1,'Demo Student','student@demo.org','h','student'),(2,'Demo Teacher','teacher@demo.org','h','teacher')")
        con.execute("insert into quiz_attempts (id,student_id,topic_id,score,total_questions,percentage) values (1,1,1,1,2,50.0)")
        con.execute("insert into quiz_answers (id,attempt_id,question_id,selected_answer,is_correct) values (1,1,103,'A',1)")
        con.execute("insert into doubts (id,student_id,topic_id,question,category,difficulty,status) values (1,1,1,'why?','General','Medium','New')")
        con.execute("insert into learning_activities (id,student_id,topic_id,activity_type) values (1,1,1,'view')")
    con.commit()
    con.close()
    eng.dispose()
    return path


@pytest.fixture
def src(tmp_path):
    return make_source(tmp_path / "copy.db")


def backup_of(src, tmp_path):
    b = tmp_path / "backup.db"
    b.write_bytes(Path(src).read_bytes())
    return b


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run(argv, out_lines=None, **kw):
    lines = [] if out_lines is None else out_lines
    code = migrate_cli.run(argv, out=lines.append, **kw)
    return code, "\n".join(lines)


def counts(engine):
    with engine.connect() as c:
        return {t: c.execute(sa.text(f'select count(*) from "{t}"')).scalar()
                for t in mc.COPIED_TABLES + mc.EXCLUDED_TABLES}


def real_migrate(src, tmp_path):
    return run(["--source", str(src), "--backup", str(backup_of(src, tmp_path)), "--confirm", "MIGRATE"])


# ------------------------------------------------------------------ dry run

def test_dry_run_reports_counts_and_writes_nothing(src, pg):
    url, engine = pg
    before = counts(engine)
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 0, out
    assert "topics=4  quiz_questions=8" in out and "dry run OK" in out and "Source ids/FKs: valid" in out
    assert counts(engine) == before == {k: 0 for k in before}


def test_dry_run_is_repeatable_and_leaves_sequences_untouched(src, pg):
    url, engine = pg
    for _ in range(3):
        assert run(["--source", str(src), "--dry-run"])[0] == 0
    with engine.connect() as c:
        last, called = c.execute(sa.text("select last_value, is_called from topics_id_seq")).one()
    assert (last, called) == (1, False)


def test_dry_run_needs_no_backup_or_confirmation(src, pg):
    assert run(["--source", str(src), "--dry-run"])[0] == 0


# ------------------------------------------------------------------ real migration

def test_successful_migration_copies_exactly_topics_and_questions(src, pg, tmp_path):
    url, engine = pg
    code, out = real_migrate(src, tmp_path)
    assert code == 0, out
    c = counts(engine)
    assert c["topics"] == 4 and c["quiz_questions"] == 8
    assert all(c[t] == 0 for t in mc.EXCLUDED_TABLES), c
    assert "Topic 2 — ünïcode" in [r[0] for r in engine.connect().execute(sa.text("select title from topics"))]


def test_primary_keys_are_preserved(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.connect() as c:
        assert [r[0] for r in c.execute(sa.text("select id from topics order by id"))] == [1, 2, 5, 9]
        ids = [r[0] for r in c.execute(sa.text("select id from quiz_questions order by id"))]
    con = sqlite3.connect(src)
    assert ids == [r[0] for r in con.execute("select id from quiz_questions order by id")]


def test_foreign_keys_are_correct_and_enforced(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    con = sqlite3.connect(src)
    expected = dict(con.execute("select id, topic_id from quiz_questions"))
    with engine.connect() as c:
        got = dict(c.execute(sa.text("select id, topic_id from quiz_questions")).all())
        assert got == expected
        assert c.execute(sa.text("select count(*) from quiz_questions q left join topics t on t.id=q.topic_id "
                                 "where t.id is null")).scalar() == 0


def test_content_types_round_trip(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.connect() as c:
        row = c.execute(sa.text("select created_at, is_active, resource_url from topics where id=5")).one()
    assert row.is_active is False and row.resource_url is None and row.created_at.microsecond == 123456


def test_sequences_are_reset_so_new_rows_get_fresh_ids(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.begin() as c:
        t = c.execute(sa.text("insert into topics (title,description,objectives) values ('n','','') returning id")).scalar()
        q = c.execute(sa.text("insert into quiz_questions (topic_id,question,option_a,option_b,option_c,option_d,"
                              "correct_answer) values (9,'q','a','b','c','d','A') returning id")).scalar()
    assert t == 10 and q == 125  # max source ids were 9 and 124


def test_empty_source_tables_leave_sequences_usable(tmp_path, pg):
    url, engine = pg
    s = make_source(tmp_path / "empty.db", topic_ids=(), extra_student_data=False)
    assert real_migrate(s, tmp_path)[0] == 0
    with engine.begin() as c:
        assert c.execute(sa.text("insert into topics (title,description,objectives) values ('n','','') returning id")).scalar() == 1


def test_migration_works_when_a_production_teacher_already_exists(src, pg, tmp_path):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("insert into users (name,email,password_hash,role) values ('Real','real@school.org','h','teacher')"))
    assert real_migrate(src, tmp_path)[0] == 0
    assert counts(engine)["users"] == 1


# ------------------------------------------------------------------ refusals

def test_refuses_a_non_empty_destination_and_changes_nothing(src, pg, tmp_path):
    url, engine = pg
    assert real_migrate(src, tmp_path)[0] == 0
    snapshot = counts(engine)
    code, out = real_migrate(src, tmp_path)
    assert code == 2 and "not empty" in out and "refusing to overwrite" in out
    assert counts(engine) == snapshot


def test_refuses_when_destination_has_even_one_topic(src, pg, tmp_path):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("insert into topics (title,description,objectives) values ('mine','','')"))
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and "topics is not empty (1 rows)" in out
    assert counts(engine)["topics"] == 1


def test_refuses_destination_without_migrations(src, tmp_path, monkeypatch):
    admin = _admin_engine()
    try:
        with admin.connect() as c:
            c.execute(sa.text("select 1"))
    except Exception:
        if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":
            pytest.fail("REQUIRE_POSTGRES_TESTS=1 but PostgreSQL is not reachable")
        pytest.skip("no disposable PostgreSQL")
    name = "t_" + uuid.uuid4().hex[:12]
    with admin.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    try:
        url = mc.make_url(ADMIN_URL).set(drivername="postgresql+psycopg", database=name).render_as_string(hide_password=False)
        monkeypatch.setenv(ENV, url)
        code, out = run(["--source", str(src), "--dry-run"])
        assert code == 2 and "missing" in out
        e = sa.create_engine(url)
        assert sa.inspect(e).get_table_names() == []  # the tool created nothing
        e.dispose()
    finally:
        with admin.connect() as c:
            c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_refuses_destination_behind_head(src, pg):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("update alembic_version set version_num='0001'"))
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and "must be exactly" in out


def test_refuses_destination_with_missing_column(src, pg):
    url, engine = pg
    with engine.begin() as c:
        c.execute(sa.text("alter table quiz_questions drop column option_d"))
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and "quiz_questions.option_d is missing" in out


def test_refuses_source_with_missing_table_or_column(pg, tmp_path):
    bad = tmp_path / "bad.db"
    con = sqlite3.connect(bad)
    con.execute("create table topics (id integer primary key, title text)")
    con.commit(); con.close()
    code, out = run(["--source", str(bad), "--dry-run"])
    assert code == 2 and "topics.description is missing" in out and "table quiz_questions is missing" in out


def test_refuses_source_with_orphan_question(src, pg):
    con = sqlite3.connect(src)
    con.execute("insert into quiz_questions (id,topic_id,question,option_a,option_b,option_c,option_d,correct_answer)"
                " values (500,777,'q','a','b','c','d','A')")
    con.commit(); con.close()
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and "topic_id 777 does not exist" in out and "Source ids/FKs: INVALID" in out


@pytest.mark.parametrize("sql,needle", [
    ("update quiz_questions set correct_answer='E' where id=103", "correct_answer 'E' is not A-D"),
    ("update topics set title='  ' where id=1", "empty title"),
    ("update quiz_questions set option_a=printf('%0400d',1) where id=103", "option_a longer than 300"),
])
def test_refuses_invalid_source_rows(src, pg, sql, needle):
    con = sqlite3.connect(src); con.execute(sql); con.commit(); con.close()
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and needle in out


def test_refuses_non_sqlite_and_missing_source(pg, tmp_path):
    junk = tmp_path / "junk.db"; junk.write_text("not a database")
    assert run(["--source", str(junk), "--dry-run"])[0] == 2
    assert run(["--source", str(tmp_path / "nope.db"), "--dry-run"])[0] == 2


def test_refuses_the_projects_original_database(pg):
    original = ROOT / "database.db"
    if not original.exists():
        pytest.skip("no database.db in this checkout")
    code, out = run(["--source", str(original), "--dry-run"])
    assert code == 2 and "original database.db" in out


def test_refuses_a_symlink_to_the_original_database(pg, tmp_path):
    original = ROOT / "database.db"
    if not original.exists():
        pytest.skip("no database.db in this checkout")
    link = tmp_path / "link.db"; link.symlink_to(original)
    assert run(["--source", str(link), "--dry-run"])[0] == 2


def test_sqlite_is_never_a_valid_destination(src, tmp_path):
    for bad in (f"sqlite:///{tmp_path}/x.db", "sqlite://", "mysql://u@h/d"):
        code, out = run(["--source", str(src), "--dry-run"], environ={ENV: bad})
        assert code == 2 and "PostgreSQL" in out


def test_remote_destination_requires_tls(src):
    code, out = run(["--source", str(src), "--dry-run"], environ={ENV: "postgresql://u:pw@db.example.com/x"})
    assert code == 2 and "sslmode=require" in out


def test_destination_must_come_from_the_environment_not_the_command_line(src):
    with pytest.raises(SystemExit):  # argparse: unknown option
        migrate_cli.run(["--source", str(src), "--dest-url", "postgresql://u:pw@h/d"], out=lambda s: None)
    code, out = run(["--source", str(src), "--dry-run", "--dest-env", "postgresql://u:pw@h/d"], environ={})
    assert code == 2 and "NAME of an environment variable" in out
    code, out = run(["--source", str(src), "--dry-run"], environ={})
    assert code == 2 and "MIGRATION_DATABASE_URL is not set" in out


# ------------------------------------------------------------------ confirmation / backup

def test_real_run_requires_a_backup(src, pg):
    url, engine = pg
    code, out = run(["--source", str(src), "--confirm", "MIGRATE"])
    assert code == 2 and "backup of the SQLite source is required" in out
    assert counts(engine)["topics"] == 0


def test_backup_must_be_byte_identical_and_separate(src, pg, tmp_path):
    url, engine = pg
    stale = backup_of(src, tmp_path)
    con = sqlite3.connect(src); con.execute("update topics set title='changed' where id=1"); con.commit(); con.close()
    code, out = run(["--source", str(src), "--backup", str(stale), "--confirm", "MIGRATE"])
    assert code == 2 and "not byte-identical" in out
    code, out = run(["--source", str(src), "--backup", str(src), "--confirm", "MIGRATE"])
    assert code == 2 and "different file" in out
    code, out = run(["--source", str(src), "--backup", str(tmp_path / "missing.db"), "--confirm", "MIGRATE"])
    assert code == 2 and "not found" in out
    assert counts(engine)["topics"] == 0


@pytest.mark.parametrize("answer", ["", "yes", "migrate", "MIGRATE please"])
def test_wrong_confirmation_writes_nothing(src, pg, tmp_path, answer):
    url, engine = pg
    code, out = run(["--source", str(src), "--backup", str(backup_of(src, tmp_path))], ask=lambda prompt: answer)
    assert code == 3 and "not confirmed" in out and counts(engine)["topics"] == 0


def test_interactive_confirmation_works_and_prompt_shows_no_credentials(src, pg, tmp_path):
    url, engine = pg
    prompts = []
    code, out = run(["--source", str(src), "--backup", str(backup_of(src, tmp_path))],
                    ask=lambda p: (prompts.append(p), "MIGRATE")[1])
    assert code == 0 and counts(engine)["topics"] == 4
    assert "4 topics and 8 questions" in prompts[0]
    assert "@" not in prompts[0] and "://" not in prompts[0]


# ------------------------------------------------------------------ transactions / rollback

def test_failure_after_inserts_rolls_everything_back(src, pg):
    url, engine = pg
    plan = mc.build_plan(src)

    def boom(conn):
        raise RuntimeError("simulated crash right before COMMIT")

    with pytest.raises(RuntimeError):
        mc.write_destination(engine, plan, _before_commit=boom)
    assert counts(engine)["topics"] == 0 and counts(engine)["quiz_questions"] == 0


def test_database_level_error_midway_rolls_back_the_parent_rows_too(pg, tmp_path):
    url, engine = pg
    s = make_source(tmp_path / "ok.db", extra_student_data=False)
    plan = mc.build_plan(s)
    plan.questions.append({**plan.questions[0], "id": 9999, "topic_id": 424242})  # orphan: bypasses validation
    with pytest.raises(sa.exc.IntegrityError):
        mc.write_destination(engine, plan)
    assert counts(engine)["topics"] == 0 and counts(engine)["quiz_questions"] == 0


def test_cli_reports_failure_as_rolled_back_without_leaking_credentials(src, pg, tmp_path, monkeypatch):
    url, engine = pg
    monkeypatch.setattr(mc, "write_destination", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError(f"connection to {url} failed")))
    code, out = real_migrate(src, tmp_path)
    assert code == 1 and "rolled back" in out and "<url>" in out and url not in out
    assert counts(engine)["topics"] == 0


def test_a_writer_that_sneaks_in_before_the_lock_is_detected(src, pg):
    url, engine = pg
    plan = mc.build_plan(src)
    with engine.begin() as c:
        c.execute(sa.text("insert into topics (id,title,description,objectives) values (1,'late','','')"))
    with pytest.raises(mc.MigrationError, match="not empty"):
        mc.write_destination(engine, plan)
    assert counts(engine)["topics"] == 1 and counts(engine)["quiz_questions"] == 0


# ------------------------------------------------------------------ source immutability

def test_source_is_byte_identical_after_dry_run_and_real_run_and_verify(src, pg, tmp_path):
    before = sha(src)
    mtime = os.stat(src).st_mtime_ns
    run(["--source", str(src), "--dry-run"])
    real_migrate(src, tmp_path)
    verify_cli.run(["--source", str(src)], out=lambda s: None)
    assert sha(src) == before and os.stat(src).st_mtime_ns == mtime
    assert not Path(str(src) + "-journal").exists() and not Path(str(src) + "-wal").exists()


def test_source_connection_is_read_only(src):
    eng = mc.source_engine(Path(src).resolve())
    with eng.connect() as c:
        with pytest.raises(sa.exc.OperationalError, match="readonly"):
            c.exec_driver_sql("delete from topics")
    eng.dispose()


def test_refuses_a_source_with_a_pending_journal(src, pg):
    Path(str(src) + "-journal").write_bytes(b"x" * 64)
    code, out = run(["--source", str(src), "--dry-run"])
    assert code == 2 and "unfinished -journal" in out


# ------------------------------------------------------------------ users/students are never copied

def test_users_and_student_records_are_never_read_into_the_plan_or_copied(src, pg, tmp_path):
    url, engine = pg
    plan = mc.build_plan(src)
    assert set(plan.counts()) == {"topics", "quiz_questions"}
    real_migrate(src, tmp_path)
    with engine.connect() as c:
        assert c.execute(sa.text("select count(*) from users where email like '%demo.org'")).scalar() == 0
    assert mc.COPIED_TABLES == ("topics", "quiz_questions")
    assert set(mc.EXCLUDED_TABLES) == {"users", "doubts", "quiz_attempts", "quiz_answers", "learning_activities"}


def test_write_statements_only_ever_target_the_two_content_tables(src, pg, tmp_path):
    url, engine = pg
    stmts = []

    def capture(conn, cursor, statement, *rest):
        stmts.append(statement)

    sa.event.listen(sa.engine.Engine, "before_cursor_execute", capture)
    try:
        real_migrate(src, tmp_path)
    finally:
        sa.event.remove(sa.engine.Engine, "before_cursor_execute", capture)
    writes = [s for s in stmts if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER"))]
    assert writes and all("topics" in s or "quiz_questions" in s for s in writes), writes


# ------------------------------------------------------------------ verification

def vrun(src):
    lines = []
    code = verify_cli.run(["--source", str(src)], out=lines.append)
    return code, "\n".join(lines)


def test_verify_passes_after_a_good_migration(src, pg, tmp_path):
    real_migrate(src, tmp_path)
    code, out = vrun(src)
    assert code == 0 and "all checks passed" in out and "FAIL" not in out
    for name in ("topic count matches", "question primary keys preserved", "content checksum matches",
                 "no source user accounts were copied", "no unexpected tables", "sequence is ahead of max(id)"):
        assert name in out


def test_verify_fails_before_any_migration(src, pg):
    code, out = vrun(src)
    assert code == 1 and "[FAIL] topic count matches" in out


@pytest.mark.parametrize("sql,failing", [
    ("delete from quiz_questions where id=103", "question count matches"),
    ("update topics set title='tampered' where id=2", "topic content checksum matches"),
    ("update quiz_questions set correct_answer='D' where id=103", "question content checksum matches"),
    ("alter table quiz_questions drop constraint fk_quiz_questions_topic_id_topics;update topics set id=77 where id=9",
     "topic primary keys preserved"),
    ("insert into users (name,email,password_hash,role) values ('x','student@demo.org','h','student')",
     "no source user accounts were copied"),
    ("insert into doubts (student_id,topic_id,question,category,difficulty,status) select id,1,'q','General','Medium','New' from users limit 1", None),
])
def test_verify_detects_damage(src, pg, tmp_path, sql, failing):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.begin() as c:
        if "from users" in sql:
            c.execute(sa.text("insert into users (name,email,password_hash,role) values ('r','r@x.org','h','teacher')"))
        for stmt in sql.split(";"):
            c.execute(sa.text(stmt))
    code, out = vrun(src)
    assert code == 1
    assert (f"[FAIL] {failing}" in out) if failing else "[FAIL] doubts holds no migrated student records" in out


def test_verify_detects_leaked_student_tables_and_unexpected_tables(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.begin() as c:
        c.execute(sa.text("create table sneaky (id int)"))
    code, out = vrun(src)
    assert code == 1 and "[FAIL] no unexpected tables in destination" in out


def test_verify_detects_a_stale_sequence(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.begin() as c:
        c.execute(sa.text("select setval('topics_id_seq', 1, false)"))
    code, out = vrun(src)
    assert code == 1 and "[FAIL] topics sequence is ahead of max(id)" in out


def test_verify_is_read_only_on_the_destination(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    before = counts(engine)
    vrun(src)
    assert counts(engine) == before


def test_verify_detects_orphans_when_foreign_key_is_missing(src, pg, tmp_path):
    url, engine = pg
    real_migrate(src, tmp_path)
    with engine.begin() as c:
        c.execute(sa.text("alter table quiz_questions drop constraint fk_quiz_questions_topic_id_topics"))
        c.execute(sa.text("delete from topics where id=9"))
    code, out = vrun(src)
    assert code == 1 and "[FAIL] no question references a missing topic" in out


# ------------------------------------------------------------------ credentials never leak

def test_passwords_never_appear_in_output_even_on_connection_failure(src, tmp_path):
    bad = f"postgresql://user:{PASSWORD_MARKER}@127.0.0.1:1/nope"
    code, out = run(["--source", str(src), "--dry-run"], environ={ENV: bad})
    assert PASSWORD_MARKER not in out and "user:" not in out and bad not in out
    assert code in (1, 2) and "FAILED" in out
    lines = []
    assert verify_cli.run(["--source", str(src)], environ={ENV: bad}, out=lines.append) in (1, 2)
    assert PASSWORD_MARKER not in "\n".join(lines)


def test_scrub_and_describe_helpers():
    url = f"postgresql+psycopg://u:{PASSWORD_MARKER}@h.example.com:5432/db?sslmode=require"
    assert mc.describe(url) == "h.example.com:5432/db"
    text = mc.scrub(f"could not connect to {url}: bad password {PASSWORD_MARKER}", url)
    assert PASSWORD_MARKER not in text and "<url>" in text


def test_scripts_run_as_plain_commands_and_show_help_without_a_database():
    for name in ("sqlite_to_postgres.py", "verify_migration.py"):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / name), "--help"], cwd="/", capture_output=True, text=True,
                           env={"PATH": os.environ["PATH"]})
        assert r.returncode == 0 and "--source" in r.stdout, r.stderr
        assert "--dest-url" not in r.stdout and "password" not in r.stdout.lower().replace("passwords", "")
