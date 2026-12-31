from flask import Flask
from sqlalchemy import event
from sqlalchemy.engine import Engine

from default_config import Config

from .extensions import babel, csrf, db, login_manager, migrate


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_connection, connection_record):
    # SQLite ignores ON DELETE CASCADE unless foreign keys are switched on.
    # WAL lets readers continue while one gunicorn worker writes (a no-op for :memory:).
    # busy_timeout makes a second writer wait instead of failing at once.
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


def create_app(config_class: type = Config) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    if not app.testing:
        app.config.from_pyfile("config.py", silent=True)  # instance/config.py

    from .services.reference import normalise_template

    normalise_template(app.config["REFERENCE_PREFIX"])  # fail at startup on a broken template

    from . import errors, i18n, models  # noqa: F401  (models must be imported for migrations)
    from .services import directory, lots  # noqa: F401  (register the before_flush hooks)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    babel.init_app(app, locale_selector=i18n.select_locale)
    i18n.init_app(app)
    errors.init_app(app)

    from .auth import bp as auth_bp
    from .auth import require_login
    from .api import bp as api_bp
    from .cli import seed_command, token_cli, user_cli
    from .routes.companies import bp as companies_bp
    from .routes.offers import bp as offers_bp
    from .routes.procurements import bp as procurements_bp
    from .routes.product_lines import bp as product_lines_bp
    from .routes.settings import bp as settings_bp
    from .routes.suppliers import bp as suppliers_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(procurements_bp)
    app.register_blueprint(suppliers_bp)
    app.register_blueprint(offers_bp)
    app.register_blueprint(companies_bp)
    app.register_blueprint(product_lines_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(api_bp)
    csrf.exempt(api_bp)  # token auth, no cookies
    app.before_request(require_login)
    app.cli.add_command(user_cli)
    app.cli.add_command(token_cli)
    app.cli.add_command(seed_command)

    return app
