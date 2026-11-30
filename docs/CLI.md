# Operational CLI (Phase 2, Step 5)

Both commands start the normal application factory, so **`APP_ENV` / `SECRET_KEY` / `DATABASE_URL` validation
(config.py) applies to them exactly as to the web app** - a missing or misspelled `APP_ENV` stops them
immediately. Neither command creates tables, stamps or upgrades a database.

## Correct order for a new environment
1. `flask --app app db upgrade`      (schema; see MIGRATIONS.md)
2. `flask --app app create-teacher`  (first teacher; production) **or** `flask --app app seed-demo` (local demo only)

## create-teacher (works in every environment, including production)
```
flask --app app create-teacher
Name: Ms. Ada Lovelace
Email: ada@school.org
Password (hidden, min 12 characters):
Repeat for confirmation:
Teacher account created (id 1, ada@school.org). They can log in on the Teacher tab.
```
`--name` and `--email` may be given as options; the password is **only** ever prompted for (hidden, with
confirmation) - there is no password option and no default password, so it never appears in shell history,
process lists, logs or output. Rules: name 1-120 characters; valid email up to 120 characters, stored lower-case,
unique case-insensitively (an existing student/teacher with that email blocks creation and is never changed);
password 12-128 characters, not a common/demo password (e.g. `Teacher@123`), not containing the name or email.
(Student self-signup keeps its original 6-character rule; the stricter rule is for teacher accounts, which can
see every student.) Hashing uses the existing scrypt `User.set_password`. The account is created in one
transaction, rolled back on any failure; error messages never include SQL, parameters, URLs or hashes.
It requires the `users` table (otherwise: "run flask db upgrade") and prints a non-fatal note if the database is
not at the latest revision.

### First production teacher
Render's free tier has no shell, so run the command from your own machine against the migrated Neon database:
```powershell
$env:APP_ENV = "production"
$env:SECRET_KEY = "<the same value as on Render>"
$env:DATABASE_URL = "<Neon DIRECT connection string>?sslmode=require"
flask --app app db upgrade          # once, if not already done
flask --app app create-teacher
Remove-Item Env:SECRET_KEY, Env:DATABASE_URL    # clear the secrets from the session afterwards
```
Public teacher signup stays disabled in production; the app refuses to start if it is enabled.

## seed-demo / seed.py (local development only)
```
flask --app app seed-demo            # asks "Seed demo data into <db>? [y/N]"
flask --app app seed-demo --yes      # skip that prompt
flask --app app seed-demo --reset    # erase every row, then reseed (typed RESET required; backup first)
python seed.py [--yes] [--reset]     # identical behaviour: a thin wrapper over the same command
```
Guards (checked before any database connection is made):
* `APP_ENV` must be `development` or `testing`. Production is refused.
* The database must be **SQLite**. Any PostgreSQL URL - remote or local, whatever `APP_ENV` says - is refused,
  so an environment-variable mistake cannot point demo seeding at Neon.
* The schema must already exist (`flask db upgrade`); the command never calls create_all and never drops anything.
* A database that already contains any rows is **left untouched** and the command exits with an error, so
  repeating it is safe and existing users/students are never overwritten.
* `--reset` deletes rows only (child tables first, tables/indexes/migration history kept), requires typing
  `RESET` (`--yes` does not bypass it), writes a timestamped `*.bak` copy of the SQLite file first, and runs in
  one transaction: if anything fails, the old data is still there.
* Seeding is a single transaction as well, and nothing in app startup, migrations or the Procfile ever calls it.
The demo accounts use public passwords (`teacher@example.com` / `Teacher@123`, ...). They are for local use
only and are never migrated to production.
