"""Shared logic for the one-way SQLite -> PostgreSQL *content* migration (Phase 2, Step 6).

Scope is deliberately tiny and fixed: ONLY `topics` and `quiz_questions` are ever copied. Users, students,
quiz attempts/answers, doubts and learning activities are never read for copying and never written.

Safety properties enforced here:
  * the SQLite source is opened read-only (SQLite URI mode=ro) and its SHA-256 is checked before and after;
  * the destination must be PostgreSQL, at exactly the latest Alembic revision, with EMPTY topics and
    quiz_questions tables; anything else is refused;
  * all destination writes happen in ONE transaction and are rolled back on any failure;
  * credentials are never accepted on the command line and never printed (URLs are reduced to host/db).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import sqlalchemy as sa
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ROOT / "migrations"

# The ONLY tables that may be copied, in dependency order (parent first).
COPIED_TABLES = ("topics", "quiz_questions")
# Tables that must NEVER be copied. Used by the verifier to prove nothing leaked across.
EXCLUDED_TABLES = ("users", "doubts", "quiz_attempts", "quiz_answers", "learning_activities")
# Tables the destination schema is expected to contain (models + Alembic bookkeeping).
EXPECTED_DEST_TABLES = frozenset(COPIED_TABLES + EXCLUDED_TABLES + ("alembic_version",))

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
DEST_ENV_DEFAULT = "MIGRATION_DATABASE_URL"

_md = sa.MetaData()
TOPICS = sa.Table(
    "topics", _md,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("title", sa.String(200), nullable=False),
    sa.Column("description", sa.Text, nullable=False),
    sa.Column("objectives", sa.Text, nullable=False),
    sa.Column("video_url", sa.String(500)),
    sa.Column("resource_url", sa.String(500)),
    sa.Column("created_at", sa.DateTime),
    sa.Column("is_active", sa.Boolean),
)
QUESTIONS = sa.Table(
    "quiz_questions", _md,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("topic_id", sa.Integer, nullable=False),
    sa.Column("question", sa.Text, nullable=False),
    sa.Column("option_a", sa.String(300), nullable=False),
    sa.Column("option_b", sa.String(300), nullable=False),
    sa.Column("option_c", sa.String(300), nullable=False),
    sa.Column("option_d", sa.String(300), nullable=False),
    sa.Column("correct_answer", sa.String(1), nullable=False),
)
TABLES = {"topics": TOPICS, "quiz_questions": QUESTIONS}


class MigrationError(Exception):
    """A refusal or failure with a message that is safe to print (no credentials)."""


# ------------------------------------------------------------------ credentials / URLs

def scrub(text: str, *urls: str) -> str:
    """Remove any password (and the raw URL) from text before it is shown."""
    out = str(text)
    for raw in urls:
        if not raw:
            continue
        out = out.replace(raw, "<url>")
        try:
            pw = make_url(raw).password
        except Exception:
            pw = None
        if pw:
            out = out.replace(pw, "***")
    return out


def describe(url) -> str:
    """host:port/database only: never user, password or query string."""
    u = make_url(url) if isinstance(url, str) else url
    return f"{u.host or 'local'}{':' + str(u.port) if u.port else ''}/{u.database}"


def destination_url_from_env(env_name: str = DEST_ENV_DEFAULT, environ=None) -> str:
    environ = os.environ if environ is None else environ
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name or ""):
        raise MigrationError("--dest-env must be the NAME of an environment variable, not a URL.")
    raw = (environ.get(env_name) or "").strip()
    if not raw:
        raise MigrationError(
            f"Environment variable {env_name} is not set. Put the destination PostgreSQL URL there "
            f"(credentials are never accepted on the command line).")
    return normalise_destination(raw)


def normalise_destination(raw: str) -> str:
    try:
        url = make_url(raw)
    except Exception:
        raise MigrationError("The destination URL could not be parsed.") from None
    if url.get_backend_name() != "postgresql":
        raise MigrationError("The destination must be a PostgreSQL URL. SQLite is never a valid destination.")
    url = url.set(drivername="postgresql+psycopg")
    if url.host not in LOCAL_HOSTS and url.query.get("sslmode") not in ("require", "verify-ca", "verify-full"):
        raise MigrationError("A remote destination requires TLS: add ?sslmode=require to the URL.")
    if not url.database:
        raise MigrationError("The destination URL has no database name.")
    return url.render_as_string(hide_password=False)


# ------------------------------------------------------------------ source

def file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_source_path(source) -> Path:
    path = Path(source).expanduser()
    if not path.is_file():
        raise MigrationError(f"Source SQLite file not found: {path}")
    path = path.resolve()
    original = (ROOT / "database.db")
    if original.exists() and (path == original.resolve() or os.path.samefile(path, original)):
        raise MigrationError("Refusing to use the project's original database.db. Make a copy and migrate "
                             "from the copy (see docs/DATA_MIGRATION.md).")
    with open(path, "rb") as handle:
        if handle.read(16) != b"SQLite format 3\x00":
            raise MigrationError("The source is not a SQLite database file.")
    for suffix in ("-journal", "-wal"):
        side = Path(str(path) + suffix)
        if side.exists() and side.stat().st_size > 0:
            raise MigrationError(f"The source has an unfinished {suffix} file; close the app that uses it and "
                                 f"make a clean copy first.")
    return path


def source_engine(path: Path) -> sa.Engine:
    return sa.create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")


@dataclass
class Plan:
    topics: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    source_sha256: str = ""

    @property
    def ok(self):
        return not self.problems

    def counts(self):
        return {"topics": len(self.topics), "quiz_questions": len(self.questions)}


def _missing_columns(inspector, table):
    if not inspector.has_table(table.name):
        return [f"table {table.name} is missing"]
    have = {c["name"] for c in inspector.get_columns(table.name)}
    return [f"{table.name}.{c.name} is missing" for c in table.columns if c.name not in have]


def build_plan(source) -> Plan:
    """Read and validate the source. Never writes anything; leaves the source byte-identical."""
    path = check_source_path(source)
    plan = Plan(source_sha256=file_sha256(path))
    engine = source_engine(path)
    try:
        insp = sa.inspect(engine)
        for table in (TOPICS, QUESTIONS):
            plan.problems += _missing_columns(insp, table)
        if plan.problems:
            return plan
        with engine.connect() as conn:
            if conn.exec_driver_sql("PRAGMA quick_check").scalar() != "ok":
                plan.problems.append("source failed SQLite quick_check (file is damaged)")
                return plan
            plan.topics = [dict(r._mapping) for r in conn.execute(sa.select(TOPICS).order_by(TOPICS.c.id))]
            plan.questions = [dict(r._mapping) for r in conn.execute(sa.select(QUESTIONS).order_by(QUESTIONS.c.id))]
    finally:
        engine.dispose()
    plan.problems += validate_rows(plan.topics, plan.questions)
    if file_sha256(path) != plan.source_sha256:
        raise MigrationError("The source file changed while it was being read. Aborting.")
    return plan


def _too_long(value, limit):
    return value is not None and len(value) > limit


def validate_rows(topics, questions) -> list:
    problems = []
    topic_ids = set()
    for t in topics:
        i = t["id"]
        if not isinstance(i, int) or isinstance(i, bool) or i < 1:
            problems.append(f"topics: invalid id {i!r}")
        if i in topic_ids:
            problems.append(f"topics: duplicate id {i}")
        topic_ids.add(i)
        if not (t["title"] or "").strip():
            problems.append(f"topics id={i}: empty title")
        for col in ("description", "objectives"):
            if t[col] is None:
                problems.append(f"topics id={i}: {col} is NULL")
        for col, limit in (("title", 200), ("video_url", 500), ("resource_url", 500)):
            if _too_long(t[col], limit):
                problems.append(f"topics id={i}: {col} longer than {limit}")
    question_ids = set()
    for q in questions:
        i = q["id"]
        if not isinstance(i, int) or isinstance(i, bool) or i < 1:
            problems.append(f"quiz_questions: invalid id {i!r}")
        if i in question_ids:
            problems.append(f"quiz_questions: duplicate id {i}")
        question_ids.add(i)
        if q["topic_id"] not in topic_ids:
            problems.append(f"quiz_questions id={i}: topic_id {q['topic_id']!r} does not exist in topics")
        if not (q["question"] or "").strip():
            problems.append(f"quiz_questions id={i}: empty question")
        for col in ("option_a", "option_b", "option_c", "option_d"):
            if q[col] is None:
                problems.append(f"quiz_questions id={i}: {col} is NULL")
            elif _too_long(q[col], 300):
                problems.append(f"quiz_questions id={i}: {col} longer than 300")
        if q["correct_answer"] not in ("A", "B", "C", "D"):
            problems.append(f"quiz_questions id={i}: correct_answer {q['correct_answer']!r} is not A-D")
    return problems


# ------------------------------------------------------------------ destination

def destination_engine(url: str) -> sa.Engine:
    return sa.create_engine(url, connect_args={"connect_timeout": 10}, pool_pre_ping=False)


def expected_head() -> str:
    return ScriptDirectory(str(MIGRATIONS_DIR)).get_current_head()


@dataclass
class DestReport:
    problems: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)       # rows currently in every known table
    revision: str | None = None

    @property
    def ok(self):
        return not self.problems


def inspect_destination(engine) -> DestReport:
    """Read-only check of the destination schema and existing data."""
    rep = DestReport()
    if engine.dialect.name != "postgresql":
        rep.problems.append("destination is not PostgreSQL")
        return rep
    with engine.connect() as conn:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        insp = sa.inspect(conn)
        names = set(insp.get_table_names())
        for table in (TOPICS, QUESTIONS):
            rep.problems += _missing_columns(insp, table)
        if "alembic_version" not in names:
            rep.problems.append("destination has no alembic_version table: run `flask --app app db upgrade` first")
        else:
            rep.revision = MigrationContext.configure(conn).get_current_revision()
            head = expected_head()
            if rep.revision != head:
                rep.problems.append(f"destination revision is {rep.revision or 'unstamped'} but must be exactly {head}")
        if rep.problems:
            return rep
        for name in sorted(names - {"alembic_version"}):
            rep.counts[name] = conn.execute(sa.text(f'SELECT count(*) FROM "{name}"')).scalar()
        for name in COPIED_TABLES:
            if rep.counts.get(name):
                rep.problems.append(f"destination {name} is not empty ({rep.counts[name]} rows); refusing to "
                                    f"overwrite or merge")
            if conn.execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": name}).scalar() is None:
                rep.problems.append(f"destination {name}.id has no sequence")
        for name in EXCLUDED_TABLES:
            if name not in names:
                rep.problems.append(f"destination table {name} is missing")
    return rep


def write_destination(engine, plan: Plan, _before_commit=None) -> dict:
    """Copy topics + quiz_questions in ONE transaction. Any exception rolls everything back."""
    if not plan.ok:
        raise MigrationError("Refusing to write: the source plan has validation problems.")
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            conn.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
            conn.exec_driver_sql("LOCK TABLE topics, quiz_questions IN SHARE ROW EXCLUSIVE MODE")
            for name in COPIED_TABLES:  # re-check under the lock: another writer could have got in
                if conn.execute(sa.text(f'SELECT count(*) FROM "{name}"')).scalar():
                    raise MigrationError(f"destination {name} is not empty; refusing to overwrite")
            if plan.topics:
                conn.execute(sa.insert(TOPICS), plan.topics)
            if plan.questions:
                conn.execute(sa.insert(QUESTIONS), plan.questions)
            got = {n: conn.execute(sa.text(f'SELECT count(*) FROM "{n}"')).scalar() for n in COPIED_TABLES}
            if got != plan.counts():
                raise MigrationError(f"row counts after insert {got} differ from the plan {plan.counts()}")
            # Explicit ids do not advance SERIAL sequences: do it now, last, so a later insert gets a new id.
            for name in COPIED_TABLES:
                conn.execute(sa.text(
                    "SELECT setval(pg_get_serial_sequence(:t, 'id'), "
                    f'COALESCE((SELECT MAX(id) FROM "{name}"), 1), '
                    f'(SELECT COUNT(*) FROM "{name}") > 0)'), {"t": name})
            if _before_commit:
                _before_commit(conn)
            tx.commit()
        except BaseException:
            tx.rollback()
            raise
    return got


# ------------------------------------------------------------------ checksums / verification

def _canon(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def table_checksum(rows) -> str:
    h = hashlib.sha256()
    for row in sorted(rows, key=lambda r: r["id"]):
        h.update(json.dumps({k: _canon(v) for k, v in sorted(row.items())}, ensure_ascii=False,
                            separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def read_rows(conn, table):
    return [dict(r._mapping) for r in conn.execute(sa.select(table).order_by(table.c.id))]


def source_user_emails(path: Path) -> set:
    engine = source_engine(path)
    try:
        with engine.connect() as conn:
            if not sa.inspect(conn).has_table("users"):
                return set()
            return {(e or "").lower() for (e,) in conn.exec_driver_sql("SELECT email FROM users")}
    finally:
        engine.dispose()


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def verify(source, dest_engine) -> list:
    """Compare source and destination. Read-only on both sides."""
    path = check_source_path(source)
    before = file_sha256(path)
    checks = []

    def add(name, ok, detail=""):
        checks.append(Check(name, bool(ok), detail))

    src = build_plan(path)
    add("source passes validation", src.ok, "; ".join(src.problems[:5]))
    with dest_engine.connect() as conn:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        insp = sa.inspect(conn)
        names = set(insp.get_table_names())
        miss = [m for t in (TOPICS, QUESTIONS) for m in _missing_columns(insp, t)]
        add("destination schema has the required tables/columns", not miss, "; ".join(miss))
        if miss:
            return checks
        d_topics, d_questions = read_rows(conn, TOPICS), read_rows(conn, QUESTIONS)
        add("topic count matches", len(src.topics) == len(d_topics), f"source={len(src.topics)} dest={len(d_topics)}")
        add("question count matches", len(src.questions) == len(d_questions),
            f"source={len(src.questions)} dest={len(d_questions)}")
        add("topic primary keys preserved", [t["id"] for t in src.topics] == [t["id"] for t in d_topics])
        add("question primary keys preserved", [q["id"] for q in src.questions] == [q["id"] for q in d_questions])
        for label, rows in (("topic", d_topics), ("question", d_questions)):
            ids = [r["id"] for r in rows]
            add(f"no duplicate {label} ids", len(ids) == len(set(ids)))
        tids = {t["id"] for t in d_topics}
        orphans = sorted(q["id"] for q in d_questions if q["topic_id"] not in tids)
        add("no question references a missing topic", not orphans, f"orphan question ids: {orphans[:10]}")
        add("question->topic relationships identical",
            {q["id"]: q["topic_id"] for q in src.questions} == {q["id"]: q["topic_id"] for q in d_questions})
        add("topic content checksum matches", table_checksum(src.topics) == table_checksum(d_topics))
        add("question content checksum matches", table_checksum(src.questions) == table_checksum(d_questions))
        extra = sorted(names - EXPECTED_DEST_TABLES)
        add("no unexpected tables in destination", not extra, f"unexpected: {extra}")
        for name in ("doubts", "quiz_attempts", "quiz_answers", "learning_activities"):
            if name in names:
                n = conn.execute(sa.text(f'SELECT count(*) FROM "{name}"')).scalar()
                add(f"{name} holds no migrated student records", n == 0, f"{n} rows")
        if "users" in names:
            dest_emails = {(e or "").lower() for (e,) in conn.exec_driver_sql("SELECT email FROM users")}
            leaked = sorted(dest_emails & source_user_emails(path))
            add("no source user accounts were copied", not leaked, f"{len(leaked)} source accounts present")
        for name in COPIED_TABLES:
            seq = conn.execute(sa.text("SELECT pg_get_serial_sequence(:t,'id')"), {"t": name}).scalar()
            top = conn.execute(sa.text(f'SELECT COALESCE(MAX(id),0) FROM "{name}"')).scalar()
            if seq:
                last, called = conn.execute(sa.text(f"SELECT last_value, is_called FROM {seq}")).one()
                nxt = last + 1 if called else last
                add(f"{name} sequence is ahead of max(id)", nxt > top, f"next={nxt} max_id={top}")
    add("source file unchanged by verification", file_sha256(path) == before)
    return checks
