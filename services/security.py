"""Application security plumbing (Phase 2 / Step 7): CSRF, rate limiting, response headers, URL safety.

Everything here is configured through ``config.build_config`` (fail-closed) and wired in ``app.create_app``.
"""
import hashlib
import secrets
from urllib.parse import urlsplit

from flask import current_app, g, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect

csrf = CSRFProtect()

# One limiter object; its storage is (re)created by init_app. In-memory storage is per process: see docs/SECURITY.md.
limiter = Limiter(key_func=get_remote_address, default_limits=[], storage_uri="memory://",
                  headers_enabled=True, strategy="fixed-window")


def account_key():
    """Per-account limiter key (hash of the submitted email) so one account cannot be guessed at from many IPs."""
    email = (request.form.get("email") or "").strip().lower()
    return "acct:" + hashlib.sha256(email.encode("utf-8")).hexdigest()


def user_key():
    """Per-signed-in-user limiter key; anonymous callers fall back to their address."""
    from flask_login import current_user
    return f"user:{current_user.id}" if current_user.is_authenticated else get_remote_address()


def host_allowed(host, allowed):
    """``host`` (port ignored) matches an ALLOWED_HOSTS entry exactly, or a ``.example.com`` entry as a subdomain."""
    name = (host or "").lower()
    name = name.split("]")[0] + "]" if name.startswith("[") else name.split(":")[0]
    for entry in allowed:
        if entry.startswith("."):
            if name == entry[1:] or name.endswith(entry):
                return True
        elif name == entry:
            return True
    return False


def cfg(name):
    """Late-bound limit string so tests/operators can change limits through config."""
    return lambda: current_app.config[name]


# ------------------------------------------------------------------ Content-Security-Policy

CDN = "https://cdn.jsdelivr.net"


def build_csp(nonce):
    """Policy matching the app's real resources: Bootstrap + Chart.js from jsDelivr, Inter from Google Fonts,
    local static files, one nonce'd inline script (analytics charts) and inline style="" attributes (progress bars)."""
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' {CDN} 'nonce-{nonce}'",
        "script-src-attr 'none'",                       # no onclick=/onsubmit= handlers anywhere
        f"style-src 'self' {CDN} https://fonts.googleapis.com",
        "style-src-attr 'unsafe-inline'",               # style="width: NN%" progress bars
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def init_security(app):
    csrf.init_app(app)
    limiter.init_app(app)

    @app.before_request
    def _csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.context_processor
    def _inject_nonce():
        return {"csp_nonce": getattr(g, "csp_nonce", "")}

    @app.before_request
    def _host_header_check():
        allowed = app.config["ALLOWED_HOSTS"]
        # Liveness reveals nothing and platforms probe it with their own Host header, so it is exempt.
        if allowed and request.path != "/health/live" and not host_allowed(request.host, allowed):
            from flask import abort
            abort(400)

    @app.after_request
    def _security_headers(response):
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        h.setdefault("Content-Security-Policy", build_csp(getattr(g, "csp_nonce", "")))
        if app.config["ENVIRONMENT"] == "production" and request.is_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response


# ------------------------------------------------------------------ teacher-supplied URLs

ALLOWED_URL_SCHEMES = ("https", "http")
MAX_URL_LENGTH = 500   # matches Topic.video_url / resource_url


def url_problem(value, label="URL"):
    """Return why ``value`` is not an acceptable external link, or None. Empty is allowed (field is optional).

    Only absolute http(s) URLs with a host are accepted. javascript:, data:, file:, vbscript:, ftp:, scheme-less,
    protocol-relative and credential-bearing (user:pass@host) URLs are rejected, as are control characters,
    whitespace and backslashes (which browsers treat as slashes).
    """
    if not value:
        return None
    if len(value) > MAX_URL_LENGTH:
        return f"{label} must be at most {MAX_URL_LENGTH} characters (got {len(value)})."
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value) or "\\" in value:
        return f"{label} must not contain spaces, control characters or backslashes."
    try:
        parts = urlsplit(value)
        port = parts.port  # raises ValueError for a malformed/out-of-range port
    except ValueError:
        return f"{label} is not a valid web address."
    if parts.scheme.lower() not in ALLOWED_URL_SCHEMES:
        return f"{label} must start with https:// (or http://)."
    host = parts.hostname
    if not host or len(host) > 253 or host.startswith(".") or ".." in host:
        return f"{label} is not a valid web address."
    if parts.username is not None or parts.password is not None:
        return f"{label} must not contain a username or password."
    if port == 0:
        return f"{label} is not a valid web address."
    return None


def safe_url(value):
    """Template filter: the URL if it is acceptable, else None (also protects against legacy stored values)."""
    return value if value and url_problem(value) is None else None
