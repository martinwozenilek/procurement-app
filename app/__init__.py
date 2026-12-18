from flask import Flask
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import Config

from .extensions import babel, csrf, db, login_manager, migrate


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_connection, connection_record):
    # SQLite ignores ON DELETE CASCADE unless foreign keys are switched on.
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_app(config_class: type = Config) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    if not app.testing:
        app.config.from_pyfile("config.py", silent=True)  # instance/config.py

    from . import i18n, models  # noqa: F401  (models must be imported for migrations)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)
    login_manager.init_app(app)
    babel.init_app(app, locale_selector=i18n.select_locale)
    i18n.init_app(app)

    from .routes.main import bp as main_bp

    app.register_blueprint(main_bp)

    return app
