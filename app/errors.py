"""Translated error pages in the app layout."""

from flask import render_template, request
from flask_babel import lazy_gettext as _l
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException, InternalServerError

from .extensions import db

MESSAGES = {
    400: (_l("Bad request"), _l("The request could not be processed.")),
    403: (_l("Access denied"), _l("You are not allowed to open this page.")),
    404: (_l("Page not found"), _l("This page does not exist. It may have been deleted.")),
    405: (_l("Method not allowed"), _l("This page cannot be opened this way.")),
    500: (_l("Something went wrong"), _l("An unexpected error occurred. Please try again.")),
}


def _render(code: int, title, text):
    return render_template("errors/error.html", code=code, title=title, text=text), code


def _is_api() -> bool:
    # request.blueprint is None for unknown URLs, so check the path too.
    return request.blueprint == "api" or request.path.startswith("/api/")


def init_app(app) -> None:
    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return _render(
            400,
            _l("The form has expired"),
            _l("Please go back, reload the page and try again. Your input was not saved."),
        )

    @app.errorhandler(HTTPException)
    def http_error(e: HTTPException):
        if _is_api():
            from .api import json_error

            return json_error(e.code or 500, e.name.lower().replace(" ", "_"), e.description or e.name)
        if e.code not in MESSAGES:
            return e
        return _render(e.code, *MESSAGES[e.code])

    @app.errorhandler(InternalServerError)
    def server_error(e):
        db.session.rollback()  # the page layout queries the current user
        if _is_api():
            from .api import json_error

            return json_error(500, "internal_server_error", "An unexpected error occurred.")
        return _render(500, *MESSAGES[500])
