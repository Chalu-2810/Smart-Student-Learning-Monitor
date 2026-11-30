"""Fail-closed, environment-aware configuration.

Design rules
------------
* ``APP_ENV`` is REQUIRED and must be exactly one of ``development``, ``testing`` or
  ``production``. Missing, empty or misspelled values raise ``ConfigError`` - the app never
  guesses, and never falls back to development settings.
* Production refuses to start unless it is safely configured (strong SECRET_KEY, PostgreSQL
  ``DATABASE_URL`` with TLS, no debug, no auto-create, no public teacher signup).
* Error messages never contain secrets or database URLs.
* ``build_config(environ)`` is a pure function of a mapping, so it can be unit-tested without
  touching ``os.environ``.
"""

import difflib
import math
import os
from collections import Counter
from datetime import timedelta

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

ENVIRONMENTS = ("development", "testing", "production")

# Used only in development/testing, never accepted in production.
DEV_SECRET_KEY = "dev-only-change-this-secret-before-deployment"

MIN_PRODUCTION_SECRET_LENGTH = 32
MIN_SECRET_DISTINCT_CHARS = 10
MIN_SECRET_ENTROPY_BITS = 3.0
# Substrings that mark a secret as a placeholder / guessable value (case-insensitive).
WEAK_SECRET_MARKERS = (
    "password", "passwd", "changeme", "change-this", "change_this", "replace", "placeholder",
    "example", "dev-only", "default", "qwerty", "12345", "secret", "your-", "your_", "todo",
)

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}


class ConfigError(RuntimeError):
    """Raised when the environment configuration is missing, invalid or unsafe."""


# ---------------------------------------------------------------- helpers

def _get(environ, name):
    value = environ.get(name)
    return None if value is None else value.strip()


def _parse_bool(environ, name, default):
    raw = _get(environ, name)
    if raw is None or raw == "":
        return default
    low = raw.lower()
    if low in TRUE_VALUES:
        return True
    if low in FALSE_VALUES:
        return False
    raise ConfigError(f"{name} must be one of true/false/1/0/yes/no/on/off (got an invalid value).")


def _parse_int(environ, name, default, minimum, maximum):
    raw = _get(environ, name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer between {minimum} and {maximum}.") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be an integer between {minimum} and {maximum}.")
    return value


def _entropy_bits_per_char(text):
    counts = Counter(text)
    n = len(text)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _secret_problem(secret):
    """Return a human-readable reason a production secret is unacceptable, else None."""
    if not secret:
        return "SECRET_KEY is not set"
    if len(secret) < MIN_PRODUCTION_SECRET_LENGTH:
        return f"SECRET_KEY is shorter than {MIN_PRODUCTION_SECRET_LENGTH} characters"
    lowered = secret.lower()
    if secret == DEV_SECRET_KEY or any(marker in lowered for marker in WEAK_SECRET_MARKERS):
        return "SECRET_KEY looks like a default or placeholder value"
    if len(set(secret)) < MIN_SECRET_DISTINCT_CHARS or _entropy_bits_per_char(secret) < MIN_SECRET_ENTROPY_BITS:
        return "SECRET_KEY has too little randomness"
    return None


def resolve_environment(environ):
    raw = _get(environ, "APP_ENV")
    if raw is None or raw == "":
        raise ConfigError(
            "APP_ENV is not set. Set it explicitly to one of: "
            + ", ".join(ENVIRONMENTS)
            + ". (Local development: APP_ENV=development. Production: APP_ENV=production.)"
        )
    env = raw.lower()
    if env not in ENVIRONMENTS:
        hint = difflib.get_close_matches(env, ENVIRONMENTS, n=1)
        suggestion = f" Did you mean '{hint[0]}'?" if hint else ""
        raise ConfigError(
            f"APP_ENV has an invalid value '{raw}'. Allowed values: {', '.join(ENVIRONMENTS)}.{suggestion}"
        )
    return env


def normalize_database_url(url):
    """Map postgres:// and postgresql:// onto the psycopg 3 SQLAlchemy dialect."""
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _database_settings(environ, env):
    """Return (uri, is_sqlite) after validating the URL for the environment."""
    raw = _get(environ, "DATABASE_URL") or ""
    if not raw:
        if env == "production":
            raise ConfigError("DATABASE_URL is required in production (a PostgreSQL connection string).")
        return "sqlite:///" + os.path.join(BASE_DIR, "database.db"), True

    uri = normalize_database_url(raw)
    try:
        url = make_url(uri)
    except ArgumentError:
        raise ConfigError("DATABASE_URL is not a valid database URL.") from None

    is_sqlite = url.get_backend_name() == "sqlite"
    if env == "production":
        if url.get_backend_name() != "postgresql":
            raise ConfigError("Production requires a PostgreSQL DATABASE_URL (SQLite is not allowed in production).")
        host = (url.host or "").lower()
        sslmode = str(url.query.get("sslmode", "")).lower()
        if host not in ("localhost", "127.0.0.1", "::1") and sslmode not in ("require", "verify-ca", "verify-full"):
            raise ConfigError("Production DATABASE_URL must enable TLS (add ?sslmode=require).")
    return uri, is_sqlite


def _engine_options(environ, is_sqlite):
    """Connection-pool options. PostgreSQL-only knobs are never applied to SQLite."""
    if is_sqlite:
        # Preserves the pre-Phase-2 behaviour; SQLite uses file/static pools that reject sizing args.
        return {"pool_pre_ping": True}

    options = {
        "pool_pre_ping": True,  # Neon computes suspend when idle; revalidate before use
        "pool_size": _parse_int(environ, "DB_POOL_SIZE", 5, 1, 50),
        "max_overflow": _parse_int(environ, "DB_MAX_OVERFLOW", 5, 0, 50),
        "pool_timeout": _parse_int(environ, "DB_POOL_TIMEOUT", 30, 1, 300),
        # Recycle below Neon's 5-minute idle suspend so stale sockets are not reused.
        "pool_recycle": _parse_int(environ, "DB_POOL_RECYCLE", 280, 30, 3600),
    }
    connect_args = {"connect_timeout": _parse_int(environ, "DB_CONNECT_TIMEOUT", 15, 1, 120)}
    if _parse_bool(environ, "DB_DISABLE_PREPARED_STATEMENTS", False):
        # For pooled (PgBouncer, transaction-mode) endpoints if server-side prepared statements misbehave.
        connect_args["prepare_threshold"] = None
    options["connect_args"] = connect_args
    return options


# ---------------------------------------------------------------- security settings (Step 7)

def _rate_limit(environ, name, default):
    """A Flask-Limiter limit string such as '10 per minute;60 per hour', validated at startup."""
    from limits import parse_many
    raw = _get(environ, name) or default
    try:
        parse_many(raw)
    except Exception:
        raise ConfigError(f"{name} is not a valid rate limit (example: '10 per minute;60 per hour').") from None
    return raw


def _security_settings(environ, env):
    production = env == "production"
    # CSRF protection and rate limiting are always on in development and production and cannot be switched
    # off there. Only the automated test environment defaults them off (tests opt in explicitly).
    default_on = env != "testing"
    csrf = _parse_bool(environ, "CSRF_ENABLED", default_on)
    limiter = _parse_bool(environ, "RATELIMIT_ENABLED", default_on)
    web_retrain = _parse_bool(environ, "ALLOW_WEB_RETRAIN", not production)
    if env != "testing" and not csrf:
        raise ConfigError("CSRF_ENABLED=false is only allowed when APP_ENV=testing.")
    if env != "testing" and not limiter:
        raise ConfigError("RATELIMIT_ENABLED=false is only allowed when APP_ENV=testing.")
    if production and web_retrain:
        raise ConfigError("ALLOW_WEB_RETRAIN must not be enabled in production; retrain from the command line: "
                          "flask --app app train-risk-model")
    return {
        "WTF_CSRF_ENABLED": csrf,
        "WTF_CSRF_TIME_LIMIT": 8 * 3600,   # a form left open for a school day still submits
        "WTF_CSRF_SSL_STRICT": True,       # over HTTPS the Referer must match the host
        "RATELIMIT_ENABLED": limiter,
        "RATELIMIT_STORAGE_URI": "memory://",
        "RATELIMIT_HEADERS_ENABLED": True,
        "RATELIMIT_LOGIN_IP": _rate_limit(environ, "RATELIMIT_LOGIN_IP", "10 per minute;100 per hour"),
        "RATELIMIT_LOGIN_ACCOUNT": _rate_limit(environ, "RATELIMIT_LOGIN_ACCOUNT", "5 per minute;30 per hour"),
        "RATELIMIT_SIGNUP_IP": _rate_limit(environ, "RATELIMIT_SIGNUP_IP", "10 per minute;60 per hour"),
        # Per signed-in user, on the two student endpoints that create rows (a runaway script could otherwise fill the
        # free-tier database or flood the teacher's doubt list). Generous enough for normal use and quiz retakes.
        "RATELIMIT_DOUBT_USER": _rate_limit(environ, "RATELIMIT_DOUBT_USER", "20 per hour"),
        "RATELIMIT_QUIZ_USER": _rate_limit(environ, "RATELIMIT_QUIZ_USER", "60 per hour"),
        "ALLOW_WEB_RETRAIN": web_retrain,
    }


# ---------------------------------------------------------------- operations / privacy settings (Step 8)

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def _host_list(environ):
    """ALLOWED_HOSTS: comma-separated host names (``app.example.com``; a leading dot allows subdomains: ``.example.com``)."""
    raw = _get(environ, "ALLOWED_HOSTS") or ""
    hosts = [h.strip().lower() for h in raw.split(",") if h.strip()]
    for h in hosts:
        if not all(ch.isalnum() or ch in ".-" for ch in h) or "/" in h or h in (".", "-"):
            raise ConfigError("ALLOWED_HOSTS must be a comma-separated list of host names (no scheme, path or port).")
    return hosts


def _operations_settings(environ, env):
    level = (_get(environ, "LOG_LEVEL") or "INFO").upper()
    if level not in LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}.")
    fmt = (_get(environ, "LOG_FORMAT") or ("json" if env == "production" else "text")).lower()
    if fmt not in ("json", "text"):
        raise ConfigError("LOG_FORMAT must be 'json' or 'text'.")
    return {
        "LOG_LEVEL": level,
        "LOG_FORMAT": fmt,
        # Smallest group a class-level statistic may describe (docs/SECURITY.md, "Small-group privacy").
        # 2 is the floor outside production (tests and demos); production refuses anything below 5 (Phase 6),
        # because a smaller group is too easy to identify.
        "MIN_COHORT_SIZE": _parse_int(environ, "MIN_COHORT_SIZE", 5, 5 if env == "production" else 2, 1000),
    }


# ---------------------------------------------------------------- public API

def build_config(environ=None):
    """Validate ``environ`` (default ``os.environ``) and return a Flask config dict."""
    environ = os.environ if environ is None else environ
    env = resolve_environment(environ)
    production = env == "production"

    uri, is_sqlite = _database_settings(environ, env)

    secret = _get(environ, "SECRET_KEY") or ""
    if production:
        problem = _secret_problem(secret)
        if problem:
            raise ConfigError(
                f"{problem}. Production requires a random SECRET_KEY of at least "
                f"{MIN_PRODUCTION_SECRET_LENGTH} characters, e.g. "
                "python -c \"import secrets; print(secrets.token_urlsafe(48))\"."
            )
    else:
        if not is_sqlite and env == "development" and _secret_problem(secret):
            # A development process must not combine a remote/real database with the public default key.
            raise ConfigError(
                "Development with a non-SQLite DATABASE_URL requires a strong SECRET_KEY "
                "(same rules as production). Use SQLite locally or set a random SECRET_KEY."
            )
        secret = secret or DEV_SECRET_KEY

    debug = _parse_bool(environ, "FLASK_DEBUG", default=(env == "development"))
    # Schema is managed by Alembic migrations (`flask db upgrade`). Auto-creation is an explicit,
    # development-only opt-in (AUTO_CREATE_DB=true) and must never be combined with migrations.
    auto_create = _parse_bool(environ, "AUTO_CREATE_DB", default=False)
    public_teacher = _parse_bool(environ, "ALLOW_PUBLIC_TEACHER_SIGNUP", default=not production)

    if production:
        if debug:
            raise ConfigError("FLASK_DEBUG must not be enabled in production.")
        if auto_create:
            raise ConfigError("AUTO_CREATE_DB must not be enabled in production (schema is managed by migrations).")
        if public_teacher:
            raise ConfigError("ALLOW_PUBLIC_TEACHER_SIGNUP must not be enabled in production; create teachers via the CLI.")

    security = _security_settings(environ, env)
    operations = _operations_settings(environ, env)

    return {
        "ENVIRONMENT": env,
        # SQLite ignores foreign keys unless asked; PostgreSQL always enforces them. Enforcing them on
        # SQLite too makes local development behave like production. Set SQLITE_FOREIGN_KEYS=false to opt out.
        "SQLITE_FOREIGN_KEYS": _parse_bool(environ, "SQLITE_FOREIGN_KEYS", True),
        "SECRET_KEY": secret,
        "SQLALCHEMY_DATABASE_URI": uri,
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SQLALCHEMY_ENGINE_OPTIONS": _engine_options(environ, is_sqlite),
        "ALLOW_PUBLIC_TEACHER_SIGNUP": public_teacher,
        "AUTO_CREATE_DB": auto_create,
        "DEBUG": debug,
        # A signed session cookie is accepted for this long after it was issued (Flask checks the signature age for
        # every session cookie, not only "permanent" ones). Default 12 hours: one school day.
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=_parse_int(environ, "SESSION_LIFETIME_HOURS", 12, 1, 168)),
        # Every request here is a small HTML form; there are no uploads. Larger bodies get HTTP 413 before parsing.
        "MAX_CONTENT_LENGTH": _parse_int(environ, "MAX_REQUEST_KB", 256, 16, 4096) * 1024,
        # Optional Host-header allow-list (see services/security.py). Empty = not enforced; set it in production.
        "ALLOWED_HOSTS": _host_list(environ),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": production,
        "REMEMBER_COOKIE_HTTPONLY": True,
        "REMEMBER_COOKIE_SECURE": production,
        "PREFERRED_URL_SCHEME": "https" if production else "http",
        # Number of reverse proxies in front of the app whose X-Forwarded-For / -Proto headers are
        # trusted. 0 (default) trusts none. Render sits behind a proxy: set TRUSTED_PROXY_COUNT explicitly.
        "TRUSTED_PROXY_COUNT": _parse_int(environ, "TRUSTED_PROXY_COUNT", 0, 0, 5),
        **security,
        **operations,
    }
