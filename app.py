from flask import Flask, g, render_template
from flask_login import LoginManager
from flask_wtf.csrf import CSRFError
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import IntegerConverter

from config import build_config
from models import db, migrate
from models.models import User
from services.health import health_bp
from services.logging_config import configure_logging
from services.security import init_security, safe_url
from services.validation import MAX_DB_ID


def _enable_sqlite_foreign_keys(dbapi_connection, _record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class DbIdConverter(IntegerConverter):
    """<int:...> URL parts only match ids a database can hold, so absurdly large ids are a clean 404
    instead of a SQLite OverflowError (HTTP 500)."""

    def __init__(self, map, **kwargs):
        kwargs.setdefault("max", MAX_DB_ID)
        super().__init__(map, **kwargs)


def create_app(environ=None):
    """Application factory. ``environ`` (default: os.environ) is validated fail-closed by config.py."""
    app = Flask(__name__)
    app.config.from_mapping(build_config(environ))
    app.url_map.converters["int"] = DbIdConverter
    configure_logging(app)  # redacting stderr handler + request ids (services/logging_config.py)

    # Trust forwarded headers only from the configured number of reverse proxies (none by default).
    proxies = app.config["TRUSTED_PROXY_COUNT"]
    if proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=0, x_port=0, x_prefix=0)
    elif app.config["ENVIRONMENT"] == "production":
        app.logger.warning("TRUSTED_PROXY_COUNT=0: client IPs and https scheme come from the proxy, not the user.")

    if app.config["ENVIRONMENT"] == "production" and not app.config["ALLOWED_HOSTS"]:
        app.logger.warning("ALLOWED_HOSTS is not set: the Host header is not validated. Set it to your service host name.")

    db.init_app(app)
    if app.config["SQLITE_FOREIGN_KEYS"]:
        with app.app_context():
            if db.engine.dialect.name == "sqlite":
                event.listen(db.engine, "connect", _enable_sqlite_foreign_keys)
    # render_as_batch: SQLite cannot ALTER constraints in place, so Alembic rebuilds tables in batch mode.
    migrate.init_app(app, db, render_as_batch=True)

    init_security(app)  # CSRF, rate limiting, security headers (services/security.py)
    app.jinja_env.filters["safe_url"] = safe_url

    login_manager = LoginManager()
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please log in to access that page."
    login_manager.login_message_category = "warning"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from routes.auth import auth_bp
    from routes.student import student_bp
    from routes.teacher import teacher_bp
    from routes.intelligence import intelligence_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(intelligence_bp)
    app.register_blueprint(health_bp)  # /health/live (no DB) and /health/ready (DB + migration revision)

    from cli import register_cli

    register_cli(app)

    @app.get("/health")
    def health():
        """Legacy combined check kept for compatibility: database connectivity only. Prefer /health/live and
        /health/ready (see docs/OPERATIONS.md)."""
        try:
            db.session.execute(text("SELECT 1"))
            return {"status": "ok", "database": "connected"}, 200
        except Exception:
            db.session.rollback()
            app.logger.exception("Health check database probe failed")
            return {"status": "degraded", "database": "unavailable"}, 503

    @app.errorhandler(404)
    def not_found(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("errors/403.html"), 403

    @app.errorhandler(CSRFError)
    def csrf_failed(e):
        app.logger.warning("CSRF rejected: %s", e.description)
        return render_template("errors/400.html"), 400

    @app.errorhandler(413)
    def too_large(e):
        return render_template("errors/400.html"), 413

    @app.errorhandler(429)
    def too_many_requests(e):
        # Flask-Limiter adds the Retry-After / X-RateLimit-* headers to this response.
        return render_template("errors/429.html"), 429

    @app.errorhandler(IntegrityError)
    def integrity_error(e):
        # Safety net: a constraint violation must never surface as a raw database error page.
        db.session.rollback()
        app.logger.warning("Integrity error (%s)", type(e.orig).__name__)
        return render_template("errors/409.html"), 409

    @app.errorhandler(500)
    def server_error(e):
        # Flask has already logged the traceback (with the request id) through the redacting handler.
        db.session.rollback()
        return render_template("errors/500.html", request_id=getattr(g, "request_id", None)), 500

    if app.config.get("AUTO_CREATE_DB", True):
        with app.app_context():
            db.create_all()

    return app


app = create_app()

if __name__ == "__main__":
    import os

    app.run(
        debug=app.config["DEBUG"],
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
    )
