"""Entry point for gunicorn: `gunicorn wsgi:app` (see gunicorn.conf.py)."""

import logging
from pathlib import Path

from app import create_app

app = create_app()

if app.config["SECRET_KEY"] == "dev-only-change-me":
    raise RuntimeError(
        "SECRET_KEY is still the development default. Set it in instance/config.py "
        "or the SECRET_KEY environment variable (see README)."
    )

if not (Path(app.root_path) / "translations/de/LC_MESSAGES/messages.mo").exists():
    logging.getLogger("gunicorn.error").warning(
        "German translations are not compiled; the UI will be English only. "
        "Run: uv run pybabel compile -d app/translations"
    )
