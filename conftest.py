"""Shared pytest configuration.

Safety net: the test run must never modify the developer's local SQLite database,
the trained ML artifacts, or the datasets/training scripts. A session-wide guard
hashes them before the first test and fails the run if any changed.
"""
import hashlib
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent

# The app is fail-closed: it will not start without an explicit APP_ENV. Tests declare themselves as
# "testing" and are forced onto an in-memory database BEFORE any test module imports `app`, so a
# developer's shell (APP_ENV=production, a real DATABASE_URL, ...) can never leak into a test run.
os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
for _name in ("SECRET_KEY", "FLASK_DEBUG", "AUTO_CREATE_DB", "ALLOW_PUBLIC_TEACHER_SIGNUP",
              "TRUSTED_PROXY_COUNT", "DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT",
              "DB_POOL_RECYCLE", "DB_CONNECT_TIMEOUT", "DB_DISABLE_PREPARED_STATEMENTS"):
    os.environ.pop(_name, None)

# Files/dirs that tests must treat as read-only.
PROTECTED = ["database.db", "models_ml", "data"]


def _snapshot():
    digests = {}
    for entry in PROTECTED:
        path = ROOT / entry
        files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else []
        for f in files:
            if "__pycache__" in f.parts:
                continue
            digests[str(f.relative_to(ROOT))] = hashlib.sha256(f.read_bytes()).hexdigest()
    return digests


@pytest.fixture(scope="session", autouse=True)
def protect_local_artifacts():
    before = _snapshot()
    yield
    after = _snapshot()
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    assert not changed, f"Tests modified protected files: {changed}"
