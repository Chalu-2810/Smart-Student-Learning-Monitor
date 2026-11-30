#!/usr/bin/env python
"""One-way copy of topics + quiz questions from a SQLite file into an EMPTY, fully migrated PostgreSQL schema.

    # 1. validate and report, writes nothing (safe to repeat):
    MIGRATION_DATABASE_URL=... python scripts/sqlite_to_postgres.py --source copy.db --dry-run
    # 2. real run (needs a byte-identical backup and a typed confirmation):
    MIGRATION_DATABASE_URL=... python scripts/sqlite_to_postgres.py --source copy.db --backup copy.backup.db

The destination URL is read from an environment variable (never from the command line) and is never printed.
Users, students, attempts, answers, doubts and learning activities are NEVER copied.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import migration_common as mc  # noqa: E402

CONFIRM_PHRASE = "MIGRATE"


def check_backup(source: Path, backup) -> None:
    if not backup:
        raise mc.MigrationError("A backup of the SQLite source is required: pass --backup PATH "
                                "(a byte-identical copy, made with `cp`/`sqlite3 .backup`).")
    backup = Path(backup).expanduser()
    if not backup.is_file():
        raise mc.MigrationError(f"Backup file not found: {backup}")
    if backup.resolve() == source:
        raise mc.MigrationError("The backup must be a different file from the source.")
    if mc.file_sha256(backup) != mc.file_sha256(source):
        raise mc.MigrationError("The backup is not byte-identical to the source (SHA-256 differs). "
                                "Make a fresh backup of the exact file being migrated.")


def report(plan, rep, dest_label, out):
    out(f"Source:      {plan.source_sha256[:16]}... (SQLite, opened read-only)")
    out(f"Destination: {dest_label}")
    out(f"Will copy:   topics={len(plan.topics)}  quiz_questions={len(plan.questions)}")
    out("Never copied: " + ", ".join(mc.EXCLUDED_TABLES))
    if rep.counts:
        out("Destination rows now: " + ", ".join(f"{k}={v}" for k, v in sorted(rep.counts.items())))
    out(f"Destination revision: {rep.revision}")
    out("Source ids/FKs: " + ("valid" if plan.ok else "INVALID"))
    for p in plan.problems[:20]:
        out(f"  source problem: {p}")
    for p in rep.problems[:20]:
        out(f"  destination problem: {p}")


def run(argv=None, environ=None, out=print, ask=input) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="path to a COPY of the SQLite database")
    ap.add_argument("--dest-env", default=mc.DEST_ENV_DEFAULT,
                    help=f"name of the environment variable holding the PostgreSQL URL (default {mc.DEST_ENV_DEFAULT})")
    ap.add_argument("--dry-run", action="store_true", help="validate and report only; write nothing")
    ap.add_argument("--backup", help="byte-identical backup of the source (required for a real run)")
    ap.add_argument("--confirm", help=f"type {CONFIRM_PHRASE} to skip the interactive prompt")
    args = ap.parse_args(argv)

    url = ""
    try:
        url = mc.destination_url_from_env(args.dest_env, environ)
        source = mc.check_source_path(args.source)
        before = mc.file_sha256(source)
        plan = mc.build_plan(source)
        engine = mc.destination_engine(url)
        try:
            rep = mc.inspect_destination(engine)
            report(plan, rep, mc.describe(url), out)
            if not (plan.ok and rep.ok):
                out("RESULT: refused. Nothing was written.")
                return 2
            if args.dry_run:
                out("RESULT: dry run OK. Nothing was written.")
                return 0
            check_backup(source, args.backup)
            answer = args.confirm if args.confirm is not None else ask(
                f"Type {CONFIRM_PHRASE} to copy {len(plan.topics)} topics and {len(plan.questions)} questions "
                f"into {mc.describe(url)}: ")
            if (answer or "").strip() != CONFIRM_PHRASE:
                out("RESULT: not confirmed. Nothing was written.")
                return 3
            got = mc.write_destination(engine, plan)
            out(f"RESULT: migrated {got}. Now run scripts/verify_migration.py.")
        finally:
            engine.dispose()
        if mc.file_sha256(source) != before:
            out("ERROR: the source changed during the run (it was never opened for writing).")
            return 4
        return 0
    except mc.MigrationError as exc:
        out(f"REFUSED: {mc.scrub(exc, url)}")
        return 2
    except Exception as exc:  # database errors: show the type and a scrubbed message, never the URL/password
        out(f"FAILED (destination rolled back): {type(exc).__name__}: {mc.scrub(exc, url)[:300]}")
        return 1


if __name__ == "__main__":
    sys.exit(run())
