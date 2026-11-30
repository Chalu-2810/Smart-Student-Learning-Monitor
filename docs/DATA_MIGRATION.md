# Data migration: SQLite -> PostgreSQL (topics and quiz questions only)

## What is and is not copied
| Copied (parents first) | Never copied, never read for copying |
|---|---|
| `topics` | `users` (all demo students/teachers), `doubts`, `quiz_attempts`, `quiz_answers`, `learning_activities` |
| `quiz_questions` | |

Primary keys are preserved, so `quiz_questions.topic_id` still points at the same topics. Production teachers are
created separately with `flask create-teacher`, never migrated.

The shipped `database.db` currently holds: users 6, **topics 3, quiz_questions 30**, quiz_attempts 14,
quiz_answers 140, doubts 10, learning_activities 50. After a migration the destination should hold exactly
topics 3, quiz_questions 30 and zero rows copied into any other table.

## Safety model
* The source is opened read-only; its SHA-256 is checked before and after. The project's own `database.db` is
  refused as a source (also through symlinks): always work on a **copy**.
* The destination must be PostgreSQL (SQLite is refused), at exactly the latest Alembic revision, with **empty**
  `topics` and `quiz_questions`. Anything else is refused; nothing is merged or overwritten.
* All destination writes are one transaction (tables locked, emptiness re-checked under the lock, row counts
  checked, sequences reset, then commit). Any error rolls back everything.
* The destination URL is read from an environment variable, never from the command line, and is never printed
  (only `host:port/database`). Error text is scrubbed of the URL and password.
* A remote destination must use TLS (`?sslmode=require`).

## Procedure
1. **Back up and copy the source** (stop the app first):
   ```bash
   cp database.db migration_source.db
   cp migration_source.db migration_source.backup.db
   sha256sum database.db migration_source.db migration_source.backup.db   # all three must match
   ```
2. **Prepare the destination** (empty database, schema created by migrations, first teacher created):
   ```bash
   export DATABASE_URL=...   # the target; see CONFIGURATION.md
   flask --app app db upgrade
   flask --app app create-teacher
   ```
3. **Dry run** (writes nothing; repeat as often as you like):
   ```bash
   export MIGRATION_DATABASE_URL='postgresql://USER:PASSWORD@HOST/DB?sslmode=require'
   python scripts/sqlite_to_postgres.py --source migration_source.db --dry-run
   ```
   Check "Will copy: topics=3 quiz_questions=30", "Source ids/FKs: valid" and "dry run OK".
4. **Real migration** (backup + typed confirmation required):
   ```bash
   python scripts/sqlite_to_postgres.py --source migration_source.db --backup migration_source.backup.db
   # prompts: Type MIGRATE to copy 3 topics and 30 questions into HOST/DB:
   ```
   The backup must be byte-identical to the source. `--confirm MIGRATE` skips the prompt for scripted runs.
5. **Verify**:
   ```bash
   python scripts/verify_migration.py --source migration_source.db
   ```
   Checks: counts, primary keys, no duplicate ids, no orphan questions, identical relationships, content
   checksums, no unexpected tables, no student records or source accounts in the destination, sequences ahead of
   `max(id)`, source unchanged. Exit code 0 only if every check passes.

## Recovery
* **Failure during migration**: nothing was written (transaction rolled back). Fix the cause and rerun.
* **Wrong or unwanted data after a successful migration**: the source and its backup are untouched. Because the
  tool refuses non-empty destinations, restore the destination to empty: for a brand-new database, drop and
  recreate it and redo step 2; otherwise delete only the migrated content in one transaction
  (`DELETE FROM quiz_questions; DELETE FROM topics;`, valid only while no student history references them) and
  re-run steps 3-5. Never run these statements on a database that already holds student activity.
* **Lost source**: restore it from `migration_source.backup.db`.

## Future Neon workflow (not yet performed; needs separate approval)
1. Create the Neon project/database yourself; use the **direct** (non-pooled) connection string with `sslmode=require`.
2. Run steps 2-5 above against it, using only a copy of the SQLite file. Take a Neon branch/backup first if your
   plan supports it (free-tier limits change: check Neon's current documentation).
3. Re-run `verify_migration.py` after the first deploy, and keep the SQLite backup.

## Testing and limitations
* Tests run against a real disposable local PostgreSQL 16 (`TEST_POSTGRES_URL`, default
  `postgresql://postgres@127.0.0.1:54329/postgres`; the PostgreSQL tests are skipped, not faked, if none is
  reachable; the server must use UTF8).
* They have **not** been run against Neon, so TLS, pooled endpoints and Neon-specific limits are untested.
