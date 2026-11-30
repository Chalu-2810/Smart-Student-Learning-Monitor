"""Phase 2 / Step 3: Flask-Migrate foundation and the baseline migration.

SAFETY: every database used here lives in pytest's tmp_path (or is a disposable copy of it). The
developer's real database.db is never opened for writing; conftest.py additionally fails the run if
it changes.
"""
import hashlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import flask_migrate
import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app import create_app
from models import NAMING_CONVENTION, db

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = str(ROOT / "migrations")
REAL_DB = ROOT / "database.db"
HEAD, BASELINE = "0002", "0001"

TABLES = ["doubts", "learning_activities", "quiz_answers", "quiz_attempts", "quiz_questions", "topics", "users"]

# (name, sqlite type, nullable)
COLUMNS = {
    "users": [("id", "INTEGER", False), ("name", "VARCHAR(120)", False), ("email", "VARCHAR(120)", False),
              ("password_hash", "VARCHAR(255)", False), ("role", "VARCHAR(20)", False), ("created_at", "DATETIME", True)],
    "topics": [("id", "INTEGER", False), ("title", "VARCHAR(200)", False), ("description", "TEXT", False),
               ("objectives", "TEXT", False), ("video_url", "VARCHAR(500)", True), ("resource_url", "VARCHAR(500)", True),
               ("created_at", "DATETIME", True), ("is_active", "BOOLEAN", True)],
    "doubts": [("id", "INTEGER", False), ("student_id", "INTEGER", False), ("topic_id", "INTEGER", False),
               ("question", "TEXT", False), ("category", "VARCHAR(50)", False), ("difficulty", "VARCHAR(20)", False),
               ("status", "VARCHAR(20)", False), ("created_at", "DATETIME", True)],
    "quiz_questions": [("id", "INTEGER", False), ("topic_id", "INTEGER", False), ("question", "TEXT", False),
                       ("option_a", "VARCHAR(300)", False), ("option_b", "VARCHAR(300)", False),
                       ("option_c", "VARCHAR(300)", False), ("option_d", "VARCHAR(300)", False),
                       ("correct_answer", "VARCHAR(1)", False)],
    "quiz_attempts": [("id", "INTEGER", False), ("student_id", "INTEGER", False), ("topic_id", "INTEGER", False),
                      ("score", "INTEGER", False), ("total_questions", "INTEGER", False), ("percentage", "FLOAT", False),
                      ("completed_at", "DATETIME", True)],
    "quiz_answers": [("id", "INTEGER", False), ("attempt_id", "INTEGER", False), ("question_id", "INTEGER", False),
                     ("selected_answer", "VARCHAR(1)", True), ("is_correct", "BOOLEAN", True)],
    "learning_activities": [("id", "INTEGER", False), ("student_id", "INTEGER", False), ("topic_id", "INTEGER", True),
                            ("activity_type", "VARCHAR(40)", False), ("created_at", "DATETIME", True)],
}

# table -> {fk name: (constrained cols, referred table, referred cols)}
FKS = {
    "users": {}, "topics": {},
    "doubts": {"fk_doubts_student_id_users": (("student_id",), "users", ("id",)),
               "fk_doubts_topic_id_topics": (("topic_id",), "topics", ("id",))},
    "quiz_questions": {"fk_quiz_questions_topic_id_topics": (("topic_id",), "topics", ("id",))},
    "quiz_attempts": {"fk_quiz_attempts_student_id_users": (("student_id",), "users", ("id",)),
                      "fk_quiz_attempts_topic_id_topics": (("topic_id",), "topics", ("id",))},
    "quiz_answers": {"fk_quiz_answers_attempt_id_quiz_attempts": (("attempt_id",), "quiz_attempts", ("id",)),
                     "fk_quiz_answers_question_id_quiz_questions": (("question_id",), "quiz_questions", ("id",))},
    "learning_activities": {"fk_learning_activities_student_id_users": (("student_id",), "users", ("id",)),
                            "fk_learning_activities_topic_id_topics": (("topic_id",), "topics", ("id",))},
}

# table -> {index name: (unique, columns)}
INDEXES = {
    "users": {"ix_users_email": (True, ("email",))},
    "learning_activities": {"ix_learning_activities_student_id": (False, ("student_id",)),
                            "ix_learning_activities_topic_id": (False, ("topic_id",)),
                            "ix_learning_activities_created_at": (False, ("created_at",))},
}
LA_INDEXES = set(INDEXES["learning_activities"])

# The learning_activities table exactly as Phase 1's shipped database.db has it (hand-written DDL:
# AUTOINCREMENT, unnamed inline foreign keys, no secondary indexes). Everything else is SQLAlchemy-generated.
LEGACY_DDL = """
CREATE TABLE users (id INTEGER NOT NULL, name VARCHAR(120) NOT NULL, email VARCHAR(120) NOT NULL,
  password_hash VARCHAR(255) NOT NULL, role VARCHAR(20) NOT NULL, created_at DATETIME, PRIMARY KEY (id));
CREATE UNIQUE INDEX ix_users_email ON users (email);
CREATE TABLE topics (id INTEGER NOT NULL, title VARCHAR(200) NOT NULL, description TEXT NOT NULL, objectives TEXT NOT NULL,
  video_url VARCHAR(500), resource_url VARCHAR(500), created_at DATETIME, is_active BOOLEAN, PRIMARY KEY (id));
CREATE TABLE doubts (id INTEGER NOT NULL, student_id INTEGER NOT NULL, topic_id INTEGER NOT NULL, question TEXT NOT NULL,
  category VARCHAR(50) NOT NULL, difficulty VARCHAR(20) NOT NULL, status VARCHAR(20) NOT NULL, created_at DATETIME,
  PRIMARY KEY (id), FOREIGN KEY(student_id) REFERENCES users (id), FOREIGN KEY(topic_id) REFERENCES topics (id));
CREATE TABLE quiz_questions (id INTEGER NOT NULL, topic_id INTEGER NOT NULL, question TEXT NOT NULL,
  option_a VARCHAR(300) NOT NULL, option_b VARCHAR(300) NOT NULL, option_c VARCHAR(300) NOT NULL,
  option_d VARCHAR(300) NOT NULL, correct_answer VARCHAR(1) NOT NULL, PRIMARY KEY (id),
  FOREIGN KEY(topic_id) REFERENCES topics (id));
CREATE TABLE quiz_attempts (id INTEGER NOT NULL, student_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
  score INTEGER NOT NULL, total_questions INTEGER NOT NULL, percentage FLOAT NOT NULL, completed_at DATETIME,
  PRIMARY KEY (id), FOREIGN KEY(student_id) REFERENCES users (id), FOREIGN KEY(topic_id) REFERENCES topics (id));
CREATE TABLE quiz_answers (id INTEGER NOT NULL, attempt_id INTEGER NOT NULL, question_id INTEGER NOT NULL,
  selected_answer VARCHAR(1), is_correct BOOLEAN, PRIMARY KEY (id),
  FOREIGN KEY(attempt_id) REFERENCES quiz_attempts (id), FOREIGN KEY(question_id) REFERENCES quiz_questions (id));
CREATE TABLE learning_activities (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 student_id INTEGER NOT NULL REFERENCES users(id),
 topic_id INTEGER REFERENCES topics(id),
 activity_type VARCHAR(40) NOT NULL,
 created_at DATETIME
);
INSERT INTO users VALUES (1,'Demo Teacher','t@example.com','hash','teacher','2026-01-01 00:00:00');
INSERT INTO users VALUES (2,'Demo Student','s@example.com','hash','student','2026-01-01 00:00:00');
INSERT INTO topics VALUES (1,'Algebra','desc','obj',NULL,NULL,'2026-01-01 00:00:00',1);
INSERT INTO quiz_questions VALUES (1,1,'q?','a','b','c','d','A');
INSERT INTO quiz_attempts VALUES (1,2,1,1,1,100.0,'2026-01-02 00:00:00');
INSERT INTO quiz_answers VALUES (1,1,1,'A',1);
INSERT INTO doubts VALUES (1,2,1,'why?','Conceptual','Medium','New','2026-01-03 00:00:00');
INSERT INTO learning_activities (student_id, topic_id, activity_type, created_at) VALUES (2,1,'topic_view','2026-01-04 00:00:00');
"""


# ------------------------------------------------------------------ helpers

def url_for(path):
    path = Path(path)
    assert path.resolve() != REAL_DB.resolve(), "migration tests must never touch the real database.db"
    return f"sqlite:///{path}"


def make_app(path, **extra):
    env = {"APP_ENV": "testing", "DATABASE_URL": url_for(path), **extra}
    return create_app(env)


def run(app, fn, *args, **kwargs):
    with app.app_context():
        return fn(*args, directory=MIGRATIONS, **kwargs)


def upgrade(app, revision="head"):
    return run(app, flask_migrate.upgrade, revision=revision)


def stamp(app, revision="head"):
    return run(app, flask_migrate.stamp, revision=revision)


def current_revision(path):
    eng = sa.create_engine(url_for(path))
    try:
        with eng.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        eng.dispose()


def fingerprint(path, ignore_names=False):
    eng = sa.create_engine(url_for(path))
    try:
        insp = sa.inspect(eng)
        out = {}
        for t in sorted(insp.get_table_names()):
            if t == "alembic_version":
                continue
            pk = insp.get_pk_constraint(t)
            out[t] = {
                "cols": [(c["name"], str(c["type"]), c["nullable"]) for c in insp.get_columns(t)],
                "pk": (tuple(pk["constrained_columns"]), None if ignore_names else pk["name"]),
                "fks": sorted((None if ignore_names else f["name"], tuple(f["constrained_columns"]),
                               f["referred_table"], tuple(f["referred_columns"])) for f in insp.get_foreign_keys(t)),
                "idx": sorted((i["name"], bool(i["unique"]), tuple(i["column_names"])) for i in insp.get_indexes(t)),
            }
        return out
    finally:
        eng.dispose()


def table_data_hash(path):
    """Hash of every row of every application table (ignores schema and alembic_version)."""
    con = sqlite3.connect(path)
    try:
        h = hashlib.sha256()
        for (t,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' "
                                "and name != 'alembic_version' order by 1"):
            for row in con.execute(f"select * from {t} order by 1"):
                h.update(repr((t, row)).encode())
        return h.hexdigest()
    finally:
        con.close()


def full_dump_hash(path):
    """Hash of schema + data, excluding the alembic_version bookkeeping table."""
    con = sqlite3.connect(path)
    try:
        lines = [l for l in con.iterdump() if "alembic_version" not in l]
        return hashlib.sha256("\n".join(lines).encode()).hexdigest()
    finally:
        con.close()


def make_legacy_db(path):
    con = sqlite3.connect(path)
    con.executescript(LEGACY_DDL)
    con.commit()
    con.close()
    return path


@pytest.fixture
def dbfile(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def migrated(dbfile):
    app = make_app(dbfile)
    upgrade(app)
    return app, dbfile


# ------------------------------------------------------------------ foundation

def test_migrate_is_initialised_through_the_app_factory_with_batch_mode(dbfile):
    app = make_app(dbfile)
    ext = app.extensions["migrate"]
    assert ext.db is db
    assert ext.configure_args["render_as_batch"] is True


def test_naming_convention_is_applied_to_metadata_and_covers_every_constraint():
    assert db.metadata.naming_convention == NAMING_CONVENTION
    for table in db.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        assert f"CONSTRAINT pk_{table.name} PRIMARY KEY" in ddl
        for fk in table.foreign_key_constraints:
            assert "CONSTRAINT fk_" in ddl
    # existing index naming is unchanged (matches the shipped database.db)
    assert {i.name for t in db.metadata.tables.values() for i in t.indexes} == \
        {"ix_users_email"} | LA_INDEXES


def test_auto_create_db_is_off_by_default_so_migrations_own_the_schema(dbfile):
    app = create_app({"APP_ENV": "development", "DATABASE_URL": url_for(dbfile)})
    assert app.config["AUTO_CREATE_DB"] is False
    assert not dbfile.exists() or sa.inspect(sa.create_engine(url_for(dbfile))).get_table_names() == []


def test_explicit_auto_create_opt_in_still_works_for_local_development(dbfile):
    app = create_app({"APP_ENV": "development", "DATABASE_URL": url_for(dbfile), "AUTO_CREATE_DB": "true"})
    assert app.config["AUTO_CREATE_DB"] is True
    assert sorted(t for t in sa.inspect(sa.create_engine(url_for(dbfile))).get_table_names()) == TABLES


# ------------------------------------------------------------------ revision graph

def test_single_linear_revision_history():
    script = ScriptDirectory(MIGRATIONS)
    assert script.get_heads() == [HEAD]
    assert script.get_base() == BASELINE
    assert script.get_revision(HEAD).down_revision == BASELINE
    assert script.get_revision(BASELINE).down_revision is None


# ------------------------------------------------------------------ upgrade an empty database

def test_upgrade_empty_database_creates_all_tables_and_records_head(dbfile):
    app = make_app(dbfile)
    assert not dbfile.exists() or current_revision(dbfile) is None
    upgrade(app)
    names = sa.inspect(sa.create_engine(url_for(dbfile))).get_table_names()
    assert sorted(names) == sorted(TABLES + ["alembic_version"])
    assert current_revision(dbfile) == HEAD


@pytest.mark.parametrize("table", TABLES)
def test_columns_match_expected(migrated, table):
    _app, path = migrated
    assert fingerprint(path)[table]["cols"] == COLUMNS[table]


@pytest.mark.parametrize("table", TABLES)
def test_primary_keys_and_foreign_keys_are_named_and_correct(migrated, table):
    _app, path = migrated
    fp = fingerprint(path)[table]
    assert fp["pk"] == (("id",), f"pk_{table}")
    assert {name: (cols, ref, refcols) for name, cols, ref, refcols in fp["fks"]} == FKS[table]


@pytest.mark.parametrize("table", TABLES)
def test_indexes_match_expected(migrated, table):
    _app, path = migrated
    assert {n: (u, cols) for n, u, cols in fingerprint(path)[table]["idx"]} == INDEXES.get(table, {})


def test_email_uniqueness_is_enforced(migrated):
    _app, path = migrated
    con = sqlite3.connect(path)
    con.execute("insert into users (name,email,password_hash,role) values ('a','dup@x.com','h','student')")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("insert into users (name,email,password_hash,role) values ('b','dup@x.com','h','student')")
    con.close()


def test_migrated_schema_is_identical_to_models_create_all(migrated, tmp_path):
    _app, path = migrated
    other = tmp_path / "create_all.db"
    app2 = make_app(other)
    with app2.app_context():
        db.create_all()
    assert fingerprint(other) == fingerprint(path)


def test_no_drift_between_head_and_models(migrated):
    app, _path = migrated
    with app.app_context(), db.engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), db.metadata)
    assert diffs == []


# ------------------------------------------------------------------ revision status / repeat safety

def test_revision_status_commands(dbfile, capsys):
    app = make_app(dbfile)
    upgrade(app, BASELINE)
    assert current_revision(dbfile) == BASELINE
    upgrade(app)
    assert current_revision(dbfile) == HEAD
    capsys.readouterr()
    run(app, flask_migrate.current)
    run(app, flask_migrate.heads)
    run(app, flask_migrate.check)  # raises if models and head disagree


def test_repeated_upgrade_is_safe_and_changes_nothing(migrated):
    app, path = migrated
    before = (full_dump_hash(path), fingerprint(path))
    for _ in range(3):
        upgrade(app)
    assert (full_dump_hash(path), fingerprint(path)) == before
    assert current_revision(path) == HEAD


def test_stepwise_then_full_upgrade_is_safe(dbfile):
    app = make_app(dbfile)
    upgrade(app, BASELINE)
    upgrade(app, BASELINE)
    upgrade(app)
    upgrade(app)
    assert current_revision(dbfile) == HEAD
    assert {n for _t, d in fingerprint(dbfile).items() for n, _u, _c in d["idx"]} == {"ix_users_email"} | LA_INDEXES


def test_downgrade_to_base_and_upgrade_again(migrated):
    app, path = migrated
    reference = fingerprint(path)
    run(app, flask_migrate.downgrade, revision="base")
    assert sa.inspect(sa.create_engine(url_for(path))).get_table_names() == ["alembic_version"]
    assert current_revision(path) is None
    upgrade(app)
    assert fingerprint(path) == reference


def test_migration_preserves_existing_rows_across_head_upgrades(dbfile):
    app = make_app(dbfile)
    upgrade(app, BASELINE)
    con = sqlite3.connect(dbfile)
    con.execute("insert into users (name,email,password_hash,role) values ('A','a@x.com','h','teacher')")
    con.execute("insert into topics (title,description,objectives) values ('T','d','o')")
    con.commit(); con.close()
    before = table_data_hash(dbfile)
    upgrade(app)
    assert table_data_hash(dbfile) == before


# ------------------------------------------------------------------ existing (legacy) database

def test_legacy_database_is_stamped_without_changing_schema_or_data(tmp_path):
    path = make_legacy_db(tmp_path / "legacy.db")
    app = make_app(path)
    before_dump, before_fp, before_data = full_dump_hash(path), fingerprint(path), table_data_hash(path)
    assert current_revision(path) is None

    stamp(app, BASELINE)

    assert current_revision(path) == BASELINE
    assert full_dump_hash(path) == before_dump            # schema + data byte-for-byte identical
    assert fingerprint(path) == before_fp
    assert table_data_hash(path) == before_data
    stamp(app, BASELINE)                                   # stamping twice is a no-op
    assert full_dump_hash(path) == before_dump and current_revision(path) == BASELINE


def test_upgrade_after_stamp_only_adds_the_three_missing_indexes(tmp_path):
    path = make_legacy_db(tmp_path / "legacy.db")
    app = make_app(path)
    data_before, fp_before = table_data_hash(path), fingerprint(path)
    stamp(app, BASELINE)
    upgrade(app)
    assert current_revision(path) == HEAD
    assert table_data_hash(path) == data_before            # no row touched
    fp_after = fingerprint(path)
    assert {n for n, _u, _c in fp_after["learning_activities"]["idx"]} == LA_INDEXES
    fp_after["learning_activities"]["idx"] = []
    assert fp_after == fp_before                           # nothing else changed
    upgrade(app)                                           # repeat is safe
    assert table_data_hash(path) == data_before


def test_upgrade_is_idempotent_when_indexes_already_exist(tmp_path):
    """A database built by db.create_all() already has the indexes: 0002 must not fail."""
    path = tmp_path / "created.db"
    app = make_app(path)
    with app.app_context():
        db.create_all()
    stamp(app, BASELINE)
    upgrade(app)
    assert current_revision(path) == HEAD
    assert fingerprint(path) == fingerprint_after_clean_upgrade(tmp_path)


def fingerprint_after_clean_upgrade(tmp_path):
    p = tmp_path / "clean.db"
    upgrade(make_app(p))
    return fingerprint(p)


def test_unstamped_legacy_database_cannot_be_upgraded_and_is_left_untouched(tmp_path):
    """Forgetting to stamp must fail loudly rather than damage data."""
    path = make_legacy_db(tmp_path / "legacy.db")
    app = make_app(path)
    before_dump = full_dump_hash(path)
    with pytest.raises(Exception, match="already exists"):
        upgrade(app)
    assert full_dump_hash(path) == before_dump


@pytest.mark.skipif(not REAL_DB.exists(), reason="local database.db not present (it is git-ignored)")
def test_real_database_copy_can_be_stamped_without_any_change(tmp_path):
    """Operates on a COPY of the developer's database.db; the original is only read."""
    copy = tmp_path / "copy.db"
    copy.write_bytes(REAL_DB.read_bytes())
    app = make_app(copy)
    before = (full_dump_hash(copy), fingerprint(copy), table_data_hash(copy))
    stamp(app, BASELINE)
    assert current_revision(copy) == BASELINE
    assert (full_dump_hash(copy), fingerprint(copy), table_data_hash(copy)) == before
    upgrade(app)
    assert table_data_hash(copy) == before[2]
    assert current_revision(copy) == HEAD


# ------------------------------------------------------------------ batch mode and PostgreSQL

def test_named_constraints_allow_sqlite_batch_alterations_without_data_loss(migrated):
    app, path = migrated
    con = sqlite3.connect(path)
    con.execute("insert into users (id,name,email,password_hash,role) values (1,'S','s@x.com','h','student')")
    con.execute("insert into topics (id,title,description,objectives) values (1,'T','d','o')")
    con.execute("insert into doubts (student_id,topic_id,question,category,difficulty,status) "
                "values (1,1,'q','General','Medium','New')")
    con.commit(); con.close()
    before = table_data_hash(path)

    eng = sa.create_engine(url_for(path))
    with eng.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        with ops.batch_alter_table("doubts", recreate="always") as batch:
            batch.drop_constraint("fk_doubts_topic_id_topics", type_="foreignkey")
            batch.add_column(sa.Column("note", sa.String(50), nullable=True))
    eng.dispose()

    fp = fingerprint(path)["doubts"]
    assert [f[0] for f in fp["fks"]] == ["fk_doubts_student_id_users"]
    assert ("note", "VARCHAR(50)", True) in fp["cols"]
    con = sqlite3.connect(path)
    assert con.execute("select count(*), min(question) from doubts").fetchone() == (1, "q")
    con.close()
    assert before != table_data_hash(path)  # the new column is part of the row shape; no row was lost


def test_baseline_renders_valid_postgresql_ddl_offline(capsys):
    app = create_app({"APP_ENV": "testing", "DATABASE_URL": "postgresql://u:p@localhost/db"})
    capsys.readouterr()
    run(app, flask_migrate.upgrade, revision="head", sql=True)
    sql = capsys.readouterr().out
    assert sql.count("CREATE TABLE") == len(TABLES) + 1  # + alembic_version
    for table in TABLES:
        assert f"CONSTRAINT pk_{table} PRIMARY KEY (id)" in sql
    for fk in (n for t in FKS.values() for n in t):
        assert f"CONSTRAINT {fk} FOREIGN KEY" in sql
    assert "CREATE UNIQUE INDEX ix_users_email" in sql
    for ix in LA_INDEXES:
        assert f"CREATE INDEX {ix}" in sql
    assert "AUTOINCREMENT" not in sql and "_alembic_tmp" not in sql
    assert "TIMESTAMP WITHOUT TIME ZONE" in sql and "BOOLEAN" in sql


# ------------------------------------------------------------------ the real `flask db` CLI

def _flask_db(args, dbfile):
    env = {"PATH": os.environ.get("PATH", ""), "APP_ENV": "development", "DATABASE_URL": url_for(dbfile),
           "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-m", "flask", "--app", "app", "db", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True)


def test_flask_db_cli_upgrade_current_and_repeat(dbfile):
    r = _flask_db(["upgrade"], dbfile)
    assert r.returncode == 0, r.stderr
    assert current_revision(dbfile) == HEAD
    r = _flask_db(["current"], dbfile)
    assert r.returncode == 0 and f"{HEAD} (head)" in (r.stdout + r.stderr)
    assert _flask_db(["upgrade"], dbfile).returncode == 0     # repeat is safe
    assert _flask_db(["check"], dbfile).returncode == 0


def test_flask_db_cli_refuses_to_run_without_app_env(dbfile):
    env = {"PATH": os.environ.get("PATH", ""), "DATABASE_URL": url_for(dbfile)}
    r = subprocess.run([sys.executable, "-m", "flask", "--app", "app", "db", "upgrade"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "APP_ENV" in r.stderr
    assert not dbfile.exists()
