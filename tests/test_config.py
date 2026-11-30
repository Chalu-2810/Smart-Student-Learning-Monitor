"""Phase 2 / Step 2: fail-closed configuration, secrets, pool settings and ProxyFix."""
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app import create_app
from config import ConfigError, DEV_SECRET_KEY, build_config

ROOT = Path(__file__).resolve().parent.parent
MEM = "sqlite:///:memory:"
PG = "postgresql://user:pw-not-real@ep-example-123.us-east-2.aws.neon.tech/neondb?sslmode=require"


def strong():
    return secrets.token_urlsafe(48)


def prod(**overrides):
    env = {"APP_ENV": "production", "SECRET_KEY": strong(), "DATABASE_URL": PG}
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


def dev(**overrides):
    env = {"APP_ENV": "development", "DATABASE_URL": MEM}
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


# ------------------------------------------------------------------ APP_ENV

@pytest.mark.parametrize("env", [{}, {"APP_ENV": ""}, {"APP_ENV": "   "}])
def test_missing_or_empty_app_env_is_rejected(env):
    with pytest.raises(ConfigError, match="APP_ENV is not set"):
        build_config(env)
    with pytest.raises(ConfigError):
        create_app(env)


@pytest.mark.parametrize("value", ["prod", "dev", "staging", "production1", "prodction", "local", "true", "0"])
def test_invalid_app_env_is_rejected(value):
    with pytest.raises(ConfigError, match="invalid value"):
        build_config({"APP_ENV": value, "DATABASE_URL": MEM})


def test_misspelled_app_env_suggests_correction_and_never_enables_dev():
    with pytest.raises(ConfigError, match="Did you mean 'production'"):
        build_config({"APP_ENV": "prodction", "DATABASE_URL": MEM})


def test_app_env_is_case_and_whitespace_insensitive():
    cfg = build_config(dev(APP_ENV="  Development "))
    assert cfg["ENVIRONMENT"] == "development"
    assert build_config(prod(APP_ENV="PRODUCTION"))["ENVIRONMENT"] == "production"


# ------------------------------------------------------------------ explicit development

def test_explicit_development_keeps_local_sqlite_workflow():
    cfg = build_config({"APP_ENV": "development"})  # no DATABASE_URL: local SQLite file
    assert cfg["SQLALCHEMY_DATABASE_URI"] == "sqlite:///" + os.path.join(str(ROOT), "database.db")
    assert cfg["DEBUG"] is True
    assert cfg["AUTO_CREATE_DB"] is False  # schema comes from migrations (flask db upgrade); opt-in only
    assert cfg["ALLOW_PUBLIC_TEACHER_SIGNUP"] is True
    assert cfg["SECRET_KEY"] == DEV_SECRET_KEY
    assert cfg["SESSION_COOKIE_SECURE"] is False and cfg["REMEMBER_COOKIE_SECURE"] is False
    assert cfg["PREFERRED_URL_SCHEME"] == "http"
    assert cfg["TRUSTED_PROXY_COUNT"] == 0


def test_development_app_runs_end_to_end_on_sqlite():
    app = create_app(dev())
    client = app.test_client()
    assert client.get("/health").get_json() == {"status": "ok", "database": "connected"}
    assert client.get("/login").status_code == 200


def test_testing_environment_is_not_debug():
    cfg = build_config({"APP_ENV": "testing", "DATABASE_URL": MEM})
    assert cfg["ENVIRONMENT"] == "testing" and cfg["DEBUG"] is False


def test_development_flags_can_be_overridden():
    cfg = build_config(dev(FLASK_DEBUG="false", AUTO_CREATE_DB="1", ALLOW_PUBLIC_TEACHER_SIGNUP="no"))
    assert (cfg["DEBUG"], cfg["AUTO_CREATE_DB"], cfg["ALLOW_PUBLIC_TEACHER_SIGNUP"]) == (False, True, False)


def test_development_with_remote_database_needs_strong_secret():
    with pytest.raises(ConfigError, match="non-SQLite"):
        build_config(dev(DATABASE_URL=PG))
    assert build_config(dev(DATABASE_URL=PG, SECRET_KEY=strong()))["SQLALCHEMY_DATABASE_URI"].startswith("postgresql+psycopg://")


def test_testing_environment_may_use_postgres_without_strong_secret():  # CI service container
    cfg = build_config({"APP_ENV": "testing", "DATABASE_URL": "postgresql://u:p@localhost/db"})
    assert cfg["SQLALCHEMY_DATABASE_URI"].startswith("postgresql+psycopg://")


@pytest.mark.parametrize("flag", ["FLASK_DEBUG", "AUTO_CREATE_DB", "ALLOW_PUBLIC_TEACHER_SIGNUP"])
@pytest.mark.parametrize("bad", ["ture", "2", "enabled"])
def test_invalid_boolean_values_are_rejected(flag, bad):
    with pytest.raises(ConfigError, match=flag):
        build_config(dev(**{flag: bad}))


# ------------------------------------------------------------------ production secrets

def test_production_missing_or_empty_secret_rejected():
    with pytest.raises(ConfigError, match="not set"):
        build_config(prod(SECRET_KEY=None))
    with pytest.raises(ConfigError, match="not set"):
        build_config(prod(SECRET_KEY="   "))


@pytest.mark.parametrize("secret,why", [
    ("short-but-random-A1b2C3", "shorter than 32"),
    (DEV_SECRET_KEY, "default or placeholder"),
    ("replace-with-a-random-local-secret", "default or placeholder"),
    ("Xk9fQ2mZ7vB4nR8tL1wC5yH3jD6sG0aPchangeme", "default or placeholder"),
    ("MyPasswordIsAbsolutelyLongEnough12345678", "default or placeholder"),
    ("your-secret-key-goes-here-1234567890abc", "default or placeholder"),
    ("a" * 64, "little randomness"),
    ("abcd" * 16, "little randomness"),
    ("ab12" * 12 + "zq", "little randomness"),
])
def test_production_weak_secrets_rejected(secret, why):
    with pytest.raises(ConfigError, match=why):
        build_config(prod(SECRET_KEY=secret))


def test_production_accepts_random_secrets():
    # The randomness heuristic is statistical: about 1 in 10,000 genuinely random keys is (safely) rejected
    # as "too little randomness" / "placeholder-like" and the operator simply generates another. So this asserts a near-zero
    # rejection rate, and that any rejection is that specific, fail-closed one, instead of an
    # all-or-nothing check that would fail about 5% of runs by chance.
    rejected = 0
    for _ in range(200):
        for s in (secrets.token_urlsafe(48), secrets.token_hex(32), secrets.token_hex(16), secrets.token_urlsafe(32)):
            try:
                assert build_config(prod(SECRET_KEY=s))["SECRET_KEY"] == s
            except ConfigError as exc:
                assert "SECRET_KEY" in str(exc) and ("randomness" in str(exc) or "placeholder" in str(exc))
                rejected += 1
    assert rejected <= 4, f"{rejected}/800 random secrets rejected"


def test_errors_never_leak_secrets_or_database_urls():
    weak = "weakpassword-weakpassword-weakpassword"
    url = "postgresql://admin:Sup3rS3cretDbPw@db.example.com/x"
    for env in (prod(SECRET_KEY=weak), prod(DATABASE_URL=url), prod(DATABASE_URL="not a url at all")):
        with pytest.raises(ConfigError) as exc:
            build_config(env)
        text = str(exc.value)
        assert weak not in text and "Sup3rS3cretDbPw" not in text and "db.example.com" not in text


# ------------------------------------------------------------------ production configuration

def test_valid_production_configuration():
    secret = strong()
    cfg = build_config(prod(SECRET_KEY=secret))
    assert cfg["ENVIRONMENT"] == "production"
    assert cfg["SECRET_KEY"] == secret
    assert cfg["SQLALCHEMY_DATABASE_URI"].startswith("postgresql+psycopg://")
    assert cfg["DEBUG"] is False and cfg["AUTO_CREATE_DB"] is False and cfg["ALLOW_PUBLIC_TEACHER_SIGNUP"] is False
    assert cfg["SESSION_COOKIE_SECURE"] is True and cfg["REMEMBER_COOKIE_SECURE"] is True
    assert cfg["SESSION_COOKIE_HTTPONLY"] is True and cfg["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert cfg["PREFERRED_URL_SCHEME"] == "https"


def test_valid_production_app_boots_without_touching_a_database():
    app = create_app(prod())  # engine is lazy; AUTO_CREATE_DB is off so no connection is attempted
    assert app.config["ENVIRONMENT"] == "production"


def test_production_requires_postgres_database_url():
    with pytest.raises(ConfigError, match="DATABASE_URL is required"):
        build_config(prod(DATABASE_URL=None))
    with pytest.raises(ConfigError, match="DATABASE_URL is required"):
        build_config(prod(DATABASE_URL="  "))
    for url in ("sqlite:///database.db", MEM, "mysql://u:p@h/db"):
        with pytest.raises(ConfigError, match="PostgreSQL"):
            build_config(prod(DATABASE_URL=url))
    with pytest.raises(ConfigError, match="not a valid"):
        build_config(prod(DATABASE_URL="not a url at all"))


def test_production_requires_tls_for_remote_postgres():
    no_ssl = "postgresql://u:p@ep-x.neon.tech/neondb"
    for url in (no_ssl, no_ssl + "?sslmode=disable", no_ssl + "?sslmode=prefer"):
        with pytest.raises(ConfigError, match="TLS"):
            build_config(prod(DATABASE_URL=url))
    for mode in ("require", "verify-ca", "verify-full"):
        build_config(prod(DATABASE_URL=f"{no_ssl}?sslmode={mode}"))
    build_config(prod(DATABASE_URL="postgres://u:p@localhost/db"))  # local Postgres needs no TLS


def test_production_rejects_unsafe_flags():
    for flag in ("FLASK_DEBUG", "AUTO_CREATE_DB", "ALLOW_PUBLIC_TEACHER_SIGNUP"):
        with pytest.raises(ConfigError, match=flag):
            build_config(prod(**{flag: "true"}))
        build_config(prod(**{flag: "false"}))  # explicit "off" is fine


def test_postgres_url_schemes_are_normalized():
    for scheme in ("postgres", "postgresql"):
        uri = build_config(prod(DATABASE_URL=PG.replace("postgresql", scheme, 1)))["SQLALCHEMY_DATABASE_URI"]
        assert uri.startswith("postgresql+psycopg://")
    explicit = PG.replace("postgresql://", "postgresql+psycopg://", 1)
    assert build_config(prod(DATABASE_URL=explicit))["SQLALCHEMY_DATABASE_URI"] == explicit


# ------------------------------------------------------------------ pool settings

def test_sqlite_never_receives_postgres_pool_settings():
    opts = build_config(dev(DB_POOL_SIZE="9", DB_MAX_OVERFLOW="9", DB_POOL_RECYCLE="99",
                            DB_CONNECT_TIMEOUT="9", DB_DISABLE_PREPARED_STATEMENTS="true"))["SQLALCHEMY_ENGINE_OPTIONS"]
    assert opts == {"pool_pre_ping": True}
    create_engine(MEM, **opts)  # SQLite accepts exactly these options


def test_postgres_default_pool_settings():
    opts = build_config(prod())["SQLALCHEMY_ENGINE_OPTIONS"]
    assert opts == {"pool_pre_ping": True, "pool_size": 5, "max_overflow": 5, "pool_timeout": 30,
                    "pool_recycle": 280, "connect_args": {"connect_timeout": 15}}
    create_engine(build_config(prod())["SQLALCHEMY_DATABASE_URI"], **opts)  # accepted by SQLAlchemy+psycopg (lazy)


def test_postgres_pool_settings_are_configurable():
    opts = build_config(prod(DB_POOL_SIZE="2", DB_MAX_OVERFLOW="0", DB_POOL_TIMEOUT="10", DB_POOL_RECYCLE="120",
                             DB_CONNECT_TIMEOUT="5", DB_DISABLE_PREPARED_STATEMENTS="true"))["SQLALCHEMY_ENGINE_OPTIONS"]
    assert (opts["pool_size"], opts["max_overflow"], opts["pool_timeout"], opts["pool_recycle"]) == (2, 0, 10, 120)
    assert opts["connect_args"] == {"connect_timeout": 5, "prepare_threshold": None}


@pytest.mark.parametrize("name,bad", [("DB_POOL_SIZE", "0"), ("DB_POOL_SIZE", "abc"), ("DB_POOL_SIZE", "500"),
                                      ("DB_MAX_OVERFLOW", "-1"), ("DB_POOL_RECYCLE", "5"),
                                      ("DB_CONNECT_TIMEOUT", "0"), ("DB_POOL_TIMEOUT", "1.5")])
def test_invalid_pool_values_rejected(name, bad):
    with pytest.raises(ConfigError, match=name):
        build_config(prod(**{name: bad}))


def test_psycopg_accepts_prepare_threshold_connect_argument():
    import inspect
    import psycopg
    assert "prepare_threshold" in inspect.signature(psycopg.Connection.connect).parameters


# ------------------------------------------------------------------ ProxyFix

def _probe_app(count):
    env = dev() if count is None else dev(TRUSTED_PROXY_COUNT=str(count))
    app = create_app(env)

    @app.get("/_probe")
    def _probe():
        from flask import request
        return {"remote_addr": request.remote_addr, "scheme": request.scheme, "host": request.host}

    return app


HEADERS = {"X-Forwarded-For": "203.0.113.7, 10.1.1.1", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"}


def test_proxyfix_not_applied_by_default_and_headers_ignored():
    app = _probe_app(None)
    from werkzeug.middleware.proxy_fix import ProxyFix
    assert not isinstance(app.wsgi_app, ProxyFix)
    data = app.test_client().get("/_probe", headers=HEADERS).get_json()
    assert data == {"remote_addr": "127.0.0.1", "scheme": "http", "host": "localhost"}


def test_proxyfix_zero_is_same_as_default():
    assert _probe_app(0).test_client().get("/_probe", headers=HEADERS).get_json()["remote_addr"] == "127.0.0.1"


def test_proxyfix_trusts_exactly_one_proxy():
    data = _probe_app(1).test_client().get("/_probe", headers=HEADERS).get_json()
    assert data["remote_addr"] == "10.1.1.1"  # last hop = what the trusted proxy observed
    assert data["scheme"] == "https"
    assert data["host"] == "localhost"  # X-Forwarded-Host is never trusted


def test_proxyfix_client_cannot_spoof_through_one_trusted_proxy():
    spoof = {"X-Forwarded-For": "6.6.6.6, 198.51.100.9"}  # client prepended 6.6.6.6; proxy appended real IP
    assert _probe_app(1).test_client().get("/_probe", headers=spoof).get_json()["remote_addr"] == "198.51.100.9"


def test_proxyfix_two_trusted_proxies():
    hdr = {"X-Forwarded-For": "203.0.113.7, 198.51.100.9, 10.1.1.1"}
    assert _probe_app(2).test_client().get("/_probe", headers=hdr).get_json()["remote_addr"] == "198.51.100.9"


@pytest.mark.parametrize("bad", ["-1", "6", "abc", "1.5"])
def test_invalid_proxy_count_rejected(bad):
    with pytest.raises(ConfigError, match="TRUSTED_PROXY_COUNT"):
        build_config(dev(TRUSTED_PROXY_COUNT=bad))


def test_production_without_trusted_proxy_logs_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        create_app(prod())
    assert any("TRUSTED_PROXY_COUNT=0" in r.getMessage() for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        create_app(prod(TRUSTED_PROXY_COUNT="1"))
    assert not any("TRUSTED_PROXY_COUNT" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------ import-time behaviour (gunicorn app:app)

def _import_app(env):
    base = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-c", "import app"], cwd=ROOT, env={**base, **env},
                          capture_output=True, text=True)


def test_importing_app_without_app_env_fails_closed():
    r = _import_app({})
    assert r.returncode != 0 and "APP_ENV is not set" in r.stderr


def test_importing_app_with_invalid_app_env_fails_closed():
    r = _import_app({"APP_ENV": "prodution"})
    assert r.returncode != 0 and "ConfigError" in r.stderr


def test_importing_app_in_production_with_weak_secret_fails():
    r = _import_app({"APP_ENV": "production", "DATABASE_URL": PG, "SECRET_KEY": "x" * 40})
    assert r.returncode != 0 and "SECRET_KEY" in r.stderr


def test_importing_app_with_valid_production_env_succeeds():
    r = _import_app({"APP_ENV": "production", "DATABASE_URL": PG, "SECRET_KEY": strong()})
    assert r.returncode == 0, r.stderr
