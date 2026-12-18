"""Display settings: theme and language, saved on the user."""

from flask import Blueprint, abort, current_app, redirect, request, session
from flask_babel import refresh
from flask_babel import lazy_gettext as _l
from flask_login import current_user

from ..auth import safe_next
from ..extensions import db
from ..i18n import LANGUAGE_NAMES
from ..models import User

bp = Blueprint("settings", __name__, url_prefix="/settings")

THEME_LABELS = {"auto": _l("System"), "light": _l("Light"), "dark": _l("Dark")}


def _next_theme(theme: str) -> str:
    themes = User.THEMES
    return themes[(themes.index(theme) + 1) % len(themes)]


@bp.app_context_processor
def inject_theme():
    theme = current_user.theme if current_user.is_authenticated else "auto"
    return {
        "theme": theme,
        "theme_label": THEME_LABELS[theme],
        "next_theme": _next_theme(theme),
        "next_theme_label": THEME_LABELS[_next_theme(theme)],
        "language_names": LANGUAGE_NAMES,
    }


@bp.post("/theme")
def theme():
    value = request.form.get("theme")
    if value not in User.THEMES:
        abort(400)
    current_user.theme = value
    db.session.commit()
    return redirect(safe_next(request.form.get("next")))


@bp.post("/language")
def language():
    """Public, so the language can be switched on the login page (kept in the session there)."""
    value = request.form.get("language")
    if value not in current_app.config["LANGUAGES"]:
        abort(400)
    session["language"] = value
    if current_user.is_authenticated:
        current_user.language = value
        db.session.commit()
    refresh()
    return redirect(safe_next(request.form.get("next")))
