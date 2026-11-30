"""Gunicorn settings for production (Render free tier target). Loaded by the Procfile:

    web: gunicorn --config gunicorn.conf.py app:app

``app:app`` is the module-level application built by the ``create_app()`` factory, which validates the
configuration fail-closed (a missing/invalid APP_ENV, SECRET_KEY or DATABASE_URL stops the worker from booting).
Nothing here trains a model or touches models_ml/: training is a CLI-only operation.
Rationale for every value: docs/OPERATIONS.md.
"""
import os


def _int_env(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be an integer between {minimum} and {maximum}.") from None
    if not minimum <= value <= maximum:
        raise SystemExit(f"{name} must be an integer between {minimum} and {maximum}.")
    return value


# --- networking: the platform tells us which port to listen on; listen on all interfaces inside the container.
bind = f"{os.environ.get('HOST', '0.0.0.0')}:{_int_env('PORT', 8000, 1, 65535)}"

# --- concurrency: ONE worker process with a small thread pool.
# The app imports scikit-learn/pandas for risk predictions (~150-250 MB resident per process) and the free tier has
# 512 MB, so a second worker risks an out-of-memory kill. Threads share that memory and cover the I/O waits (database).
# One process also keeps the in-memory rate limiter coherent (see docs/SECURITY.md). Raise GUNICORN_WORKERS only with
# a bigger instance AND a shared rate-limit store.
workers = _int_env("GUNICORN_WORKERS", 1, 1, 8)
threads = _int_env("GUNICORN_THREADS", 4, 1, 32)
worker_class = "gthread"

# --- timeouts: 60 s is longer than any normal request (the slowest page scores every student, linear in class size)
# but short enough that a hung Neon connection (connect_timeout is 15 s) cannot pin the only worker for minutes.
timeout = _int_env("GUNICORN_TIMEOUT", 60, 10, 300)
graceful_timeout = 30
keepalive = 5

# --- startup: do NOT preload. Each worker builds its own app, so database connections are never forked.
preload_app = False
reload = False

# Heartbeat files in memory when available (avoids false worker timeouts on slow container disks).
if os.path.isdir("/dev/shm"):
    worker_tmp_dir = "/dev/shm"

# --- logging: everything to stderr (the platform's log stream). The access log omits the query string and body.
# Application logs come from services/logging_config.py (redacted, one JSON object per line in production).
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
accesslog = "-"
access_log_format = '%(h)s "%(m)s %(U)s %(H)s" %(s)s %(b)s %(M)sms'

# --- proxy headers: deliberately NOT setting forwarded_allow_ips. The application trusts forwarded headers only
# through TRUSTED_PROXY_COUNT (ProxyFix), which must be set from verified evidence of the hosting proxy chain.
