# Database migrations (Phase 2, Step 3)

Flask-Migrate 4.1.0 (Alembic 1.20.1) is initialised in `create_app()` with `render_as_batch=True`
(SQLite cannot alter constraints in place, so Alembic rebuilds tables in batch mode).
Constraint/index names follow the convention in `models/__init__.py` (`pk_`, `fk_`, `ix_`, `uq_`, `ck_`).

| Revision | Purpose |
|---|---|
| `0001` baseline | The seven tables exactly as in the Phase 1 `database.db` (plain `create_table`/`create_index`). |
| `0002` indexes | Adds the three `learning_activities` indexes declared on the model. Idempotent: skips any index that already exists. |

All commands need `APP_ENV` (see CONFIGURATION.md). PowerShell: `$env:APP_ENV = "development"`.

## 1. Your existing local database.db (has data, no `alembic_version`)
1. **Back it up** (copy the file).
2. `flask --app app db stamp 0001` - only creates the `alembic_version` table and records `0001`.
   No application table, column, index or row is touched (tested byte-for-byte on a copy).
3. Optional, when you choose to: `flask --app app db upgrade` - applies `0002`, which only adds three
   indexes to `learning_activities`; no row is read or modified.

Never run `flask db upgrade` on an existing, unstamped database: the baseline would try to create tables
that exist and abort with "already exists" (tested; the database is left unchanged).

## 2. A brand-new empty local database
`flask --app app db upgrade` creates everything. `AUTO_CREATE_DB` is now **off by default**
(`AUTO_CREATE_DB=true` is a development-only opt-in; never combine it with migrations on an empty database).

## 3. A future empty Neon PostgreSQL database (NOT done in this step)
1. Create the Neon project/branch yourself; use the **direct (non-pooled)** connection string.
2. Set `APP_ENV=production`, `SECRET_KEY`, `DATABASE_URL=...?sslmode=require` in the shell/Render.
3. `flask --app app db upgrade` -> creates 7 tables + `alembic_version`, stamped `0002`.
   (Offline DDL for this was rendered and checked: `flask --app app db upgrade --sql`.)
4. Data (topics and quiz questions only) is copied later by the Step 6 tool; no demo users.
Rehearse on a throwaway Neon branch first.

## 4. Known, accepted difference in the shipped database.db
The Phase 1 `learning_activities` table was written by hand: `id INTEGER PRIMARY KEY AUTOINCREMENT`,
unnamed inline foreign keys, no secondary indexes. Differences vs a freshly migrated database:
* the 3 missing indexes - fixed by `0002`;
* `AUTOINCREMENT` and unnamed constraints - cosmetic and unfixable without rebuilding the table;
  not changed (no functional effect; row ids are never reused, which is harmless);
* Alembic reports `modify_nullable` on `learning_activities.id` for that file (SQLite reports an
  `INTEGER PRIMARY KEY AUTOINCREMENT` column as nullable although it can never be NULL), so
  `flask db check` on that one legacy file will keep printing it. Ignore it.
Also: constraint *names* differ everywhere (the shipped DB's PK/FK constraints are unnamed). SQLite
does not expose unnamed constraints, so nothing is compared or altered.
