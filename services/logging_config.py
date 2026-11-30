"""Production logging with automatic secret/PII redaction (Phase 2 / Step 8).

Uses only the standard ``logging`` module. One handler on the root logger writes to stderr (Render, Docker and
Gunicorn all capture it). Redaction is applied to the FINAL text of every record (message, arguments and exception
traceback), so it covers the application, Flask, SQLAlchemy and third-party libraries alike.

Redacted: credentials in URLs, SECRET_KEY and the database password (exact values), password/secret/token/csrf/
session/cookie/authorization fields, bearer tokens, and email addresses. Request bodies and query strings are
never logged by this module.
"""
import json
import logging
import re
import sys
import traceback
import uuid
from datetime import datetime, timezone

from flask import g, has_request_context, request
from sqlalchemy.engine import make_url

REDACTED = "[REDACTED]"
_MARK = "_smart_student_handler"

_PATTERNS = [
    # scheme://user:password@host  ->  scheme://[REDACTED]@host
    (re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)[^\s/@:]*:[^\s/@]*@"), lambda m: f"{m['scheme']}{REDACTED}@"),
    # Authorization / bearer tokens
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{8,}"), lambda m: f"{m[1]} {REDACTED}"),
    # Cookie / Set-Cookie header values
    (re.compile(r"(?i)\b(set-cookie|cookie)\b(\s*[:=]\s*)[^\r\n]+"), lambda m: f"{m[1]}{m[2]}{REDACTED}"),
    # key=value, key: value, "key": "value", 'key': 'value'  for sensitive keys
    (re.compile(r"""(?ix)
        (?P<key>["']?[\w.\-]*(?:password|passwd|pwd|secret|token|csrf|session|api[_-]?key|authorization|credential)[\w.\-]*["']?)
        (?P<sep>\s*[:=]\s*)
        (?P<val>"[^"]*"|'[^']*'|[^\s,;&}\]]+)"""),
     lambda m: f"{m['key']}{m['sep']}{REDACTED}"),
    # email addresses (personal information)
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), lambda m: "[email]"),
]


class Redactor:
    """Scrubs text. ``secrets`` are exact values (SECRET_KEY, database password) that must never appear."""

    def __init__(self, secrets=()):
        self.secrets = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)

    def __call__(self, text):
        text = str(text)
        for secret in self.secrets:
            text = text.replace(secret, REDACTED)
        for pattern, repl in _PATTERNS:
            text = pattern.sub(repl, text)
        return text


class _Base(logging.Formatter):
    def __init__(self, redact):
        super().__init__()
        self.redact = redact

    def _exc_text(self, record):
        if record.exc_info:
            return "".join(traceback.format_exception(*record.exc_info)).rstrip()
        return record.exc_text or None

    def _context(self):
        ctx = {}
        if has_request_context():
            ctx["request_id"] = getattr(g, "request_id", None)
            ctx["method"] = request.method
            ctx["path"] = request.path          # never the query string or body
            ctx["endpoint"] = request.endpoint
        return {k: v for k, v in ctx.items() if v is not None}


class JsonFormatter(_Base):
    def format(self, record):
        out = {"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
               "level": record.levelname, "logger": record.name, "message": self.redact(record.getMessage())}
        out.update({k: self.redact(v) for k, v in self._context().items()})
        exc = self._exc_text(record)
        if exc:
            out["exception"] = self.redact(exc)
        return json.dumps(out, ensure_ascii=False)


class TextFormatter(_Base):
    def format(self, record):
        ctx = self._context()
        prefix = f"[{ctx['request_id']}] " if "request_id" in ctx else ""
        line = f"{datetime.fromtimestamp(record.created, timezone.utc):%Y-%m-%d %H:%M:%S} {record.levelname} " \
               f"{record.name}: {prefix}{record.getMessage()}"
        exc = self._exc_text(record)
        return self.redact(line + ("\n" + exc if exc else ""))


def _secrets_from(app):
    secrets = [app.config.get("SECRET_KEY")]
    uri = app.config.get("SQLALCHEMY_DATABASE_URI")
    if uri:
        try:
            u = make_url(uri)
            secrets += [u.password, u.username if u.password else None]
        except Exception:
            pass
    return secrets


def configure_logging(app, stream=None):
    """Install (idempotently) the redacting handler on the root logger and wire request ids."""
    redact = Redactor(_secrets_from(app))
    formatter = (JsonFormatter if app.config["LOG_FORMAT"] == "json" else TextFormatter)(redact)
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, _MARK, False):
            root.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(formatter)
    setattr(handler, _MARK, True)
    root.addHandler(handler)
    root.setLevel(app.config["LOG_LEVEL"])
    # Flask's own logger would add a second (default) handler; let records flow to the root handler only.
    app.logger.handlers.clear()
    app.logger.propagate = True
    logging.getLogger("werkzeug").setLevel(logging.WARNING if app.config["ENVIRONMENT"] == "production" else logging.INFO)

    @app.before_request
    def _request_id():
        g.request_id = uuid.uuid4().hex[:12]

    @app.after_request
    def _echo_request_id(response):
        rid = getattr(g, "request_id", None)
        if rid:
            response.headers["X-Request-ID"] = rid
        return response

    return handler
