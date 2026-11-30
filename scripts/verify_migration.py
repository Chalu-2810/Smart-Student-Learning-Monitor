#!/usr/bin/env python
"""Read-only comparison of a SQLite source copy against the PostgreSQL destination after a migration.

    MIGRATION_DATABASE_URL=... python scripts/verify_migration.py --source copy.db
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import migration_common as mc  # noqa: E402


def run(argv=None, environ=None, out=print) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True)
    ap.add_argument("--dest-env", default=mc.DEST_ENV_DEFAULT)
    args = ap.parse_args(argv)
    url = ""
    try:
        url = mc.destination_url_from_env(args.dest_env, environ)
        engine = mc.destination_engine(url)
        try:
            checks = mc.verify(args.source, engine)
        finally:
            engine.dispose()
    except mc.MigrationError as exc:
        out(f"REFUSED: {mc.scrub(exc, url)}")
        return 2
    except Exception as exc:
        out(f"FAILED: {type(exc).__name__}: {mc.scrub(exc, url)[:300]}")
        return 1
    out(f"Destination: {mc.describe(url)}")
    for c in checks:
        out(f"  [{'PASS' if c.ok else 'FAIL'}] {c.name}" + (f"  ({c.detail})" if c.detail and not c.ok else ""))
    bad = [c for c in checks if not c.ok]
    out("RESULT: " + ("all checks passed" if not bad else f"{len(bad)} check(s) FAILED"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(run())
