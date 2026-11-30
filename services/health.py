"""Liveness and readiness checks (Phase 2 / Step 8).

* Liveness  (/health/live):  the process answers. No database access.
* Readiness (/health/ready): the database is reachable AND its Alembic revision is exactly the application's head.

Both are read-only: they never create tables, seed, stamp, upgrade or write anything. Responses contain only
coarse status words: never URLs, credentials, revision ids, exception text or stack traces (details go to the log).
"""
from functools import lru_cache

import sqlalchemy as sa
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import Blueprint, current_app, jsonify

from models import db

health_bp = Blueprint("health", __name__)


@lru_cache(maxsize=4)
def expected_head(directory):
    return ScriptDirectory(directory).get_current_head()


def check_readiness():
    """Return ``(http_status, body)``. Body keys: status, database, migrations."""
    log = current_app.logger
    try:
        with db.engine.connect() as conn:
            if conn.dialect.name == "postgresql":
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.execute(sa.text("SELECT 1"))
            try:
                current = MigrationContext.configure(conn).get_current_revision()  # read-only; creates nothing
                head = expected_head(current_app.extensions["migrate"].directory)
            except Exception:
                log.exception("Readiness: could not read the migration revision")
                return 503, {"status": "not_ready", "database": "ok", "migrations": "unknown"}
            conn.rollback()
    except Exception as exc:
        log.error("Readiness: database unavailable (%s)", type(exc).__name__)
        return 503, {"status": "not_ready", "database": "unavailable", "migrations": "unknown"}
    if current == head:
        return 200, {"status": "ready", "database": "ok", "migrations": "current"}
    # Which way it is off is useful to an operator but is only logged, not returned.
    log.error("Readiness: migration revision mismatch (database=%s, application=%s)", current or "unstamped", head)
    state = "unstamped" if current is None else "mismatch"
    return 503, {"status": "not_ready", "database": "ok", "migrations": state}


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@health_bp.get("/health/live")
def live():
    return _no_store(jsonify({"status": "alive"}))


@health_bp.get("/health/ready")
def ready():
    code, body = check_readiness()
    response = jsonify(body)
    response.status_code = code
    return _no_store(response)
