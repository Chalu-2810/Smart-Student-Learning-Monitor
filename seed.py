"""Guarded demo seeding - a thin wrapper around `flask --app app seed-demo` (same code, same guards).

    python seed.py [--reset] [--yes]

Safety (see cli.py): runs only with APP_ENV=development|testing on a local SQLite database, refuses
production and any PostgreSQL/remote database, never creates or drops tables (apply migrations first with
`flask --app app db upgrade`), refuses a database that already holds data unless --reset is given, and
--reset needs a typed confirmation and makes a backup copy first. Importing this module does nothing.
"""
import sys


def main(argv=None):
    from app import app  # fail-closed config validation happens here
    args = ["seed-demo", *(sys.argv[1:] if argv is None else argv)]
    with app.app_context():
        app.cli.main(args=args, prog_name="seed.py")


if __name__ == "__main__":
    main()
