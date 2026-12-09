import os

from flask import Flask, abort, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

from config import Config

db = SQLAlchemy()


def _add_missing_nullable_columns():
    """Add new nullable columns to existing SQLite tables.

    db.create_all() creates missing tables but never alters existing ones, so
    a database made by the November version would fail on the new columns.
    """
    engine = db.engine
    if engine.dialect.name != "sqlite":
        return

    inspector = inspect(engine)
    for table in db.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing or not column.nullable:
                continue
            column_type = column.type.compile(dialect=engine.dialect)
            with engine.begin() as connection:
                connection.execute(text(
                    f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}'
                ))


MAX_TRUSTED_PROXIES = 5


def _trusted_proxy_count(value):
    """Validate TRUSTED_PROXY_COUNT: a whole number from 0 to 5."""
    text = str(value).strip()
    if isinstance(value, bool) or not text.isdigit():
        raise ValueError(f"TRUSTED_PROXY_COUNT must be a whole number from 0 to "
                         f"{MAX_TRUSTED_PROXIES}, not {value!r}.")
    count = int(text)
    if count > MAX_TRUSTED_PROXIES:
        raise ValueError(f"TRUSTED_PROXY_COUNT must be at most {MAX_TRUSTED_PROXIES}.")
    return count


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)

    # Overrides must be applied before db.init_app(): Flask-SQLAlchemy binds
    # the engine there, so changing the URI afterwards has no effect.
    if test_config:
        app.config.update(test_config)

    CORS(app, origins=app.config["CORS_ORIGINS"])

    proxies = _trusted_proxy_count(app.config.get("TRUSTED_PROXY_COUNT", 0))
    app.config["TRUSTED_PROXY_COUNT"] = proxies
    if proxies:
        # Trust only X-Forwarded-For, and only the entries our own proxies
        # appended. Protocol, host, port and prefix headers stay untrusted.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies,
                                x_proto=0, x_host=0, x_port=0, x_prefix=0)

    db.init_app(app)

    from app import models  # noqa: F401
    from app.routes.health import health_bp
    from app.routes.procurement import procurement_bp
    from app.routes.payments import payments_bp
    from app.routes.invoices import invoices_bp

    app.register_blueprint(health_bp, url_prefix="/api")
    app.register_blueprint(procurement_bp, url_prefix="/api")
    app.register_blueprint(payments_bp, url_prefix="/api")
    app.register_blueprint(invoices_bp, url_prefix="/api")

    with app.app_context():
        db.create_all()
        _add_missing_nullable_columns()


    from app.services import workspace
    workspace.register(app)

    from app.services.demo_seed import register_cli
    register_cli(app)

    _serve_frontend(app)

    return app


def _serve_frontend(app):
    """Serve the built React app from the same origin as the API, so one
    service is enough for a public demo. Skipped when there is no build."""
    dist = app.config.get("FRONTEND_DIST")
    if not dist or not os.path.isfile(os.path.join(dist, "index.html")):
        return

    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def frontend(path):
        if path.startswith("api/"):
            abort(404)
        if path and os.path.isfile(os.path.join(dist, path)):
            return send_from_directory(dist, path)
        # Client-side routes such as /payment/success and /simulated-checkout
        return send_from_directory(dist, "index.html")
