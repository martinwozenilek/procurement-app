# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

Milestones 1 (scaffold) and 2 (auth) are done; see the milestone list in `PLAN.md`. `PLAN.md` is the source of truth for scope, decisions, data model, routes and milestones. Read it before starting work, and update it when a decision changes. Keep this file describing the code as built.

## Purpose

A Flask web app for managing procurements (Vergaben) in the German public sector. There are three steps per procurement:
1. general information (reference no., title, description, net cost estimate, VAT rate)
2. the supplier list
3. offer entry and price comparison

It runs only on the internal single internal server for now.

## Stack

Python 3.14, Flask 3, Flask-SQLAlchemy, Flask-Migrate (Alembic), Flask-WTF, Flask-Login, Flask-Babel, Jinja2 + Pico CSS, SQLite. Packages are managed with `uv` (`pyproject.toml`). Tests use pytest.

## Commands

```bash
uv sync                                    # install deps
uv run flask --app app run --debug         # dev server (add --host 0.0.0.0 for access from other machines)
uv run flask --app app db upgrade          # apply migrations
uv run flask --app app db migrate -m "msg" # create a migration after changing models
uv run flask --app app user create NAME [--display-name ..] [--language de|en]   # prompts for password; no self-registration
uv run flask --app app user list | set-password NAME
uv run flask --app app seed                # sample data (milestone 6, not built yet)
uv run pytest                              # all tests
uv run pytest tests/test_comparison.py::test_name   # a single test
uv run pybabel extract -F babel.cfg -o messages.pot . && uv run pybabel update -i messages.pot -d app/translations
uv run pybabel compile -d app/translations # required after editing .po files
```

## Code layout (as built)

- `config.py`: `Config` (defaults, comparison thresholds, Δ colour thresholds) and `TestConfig` (in-memory SQLite, no CSRF). Secrets and machine-specific overrides go in `instance/config.py` (not checked in); `SECRET_KEY` and `DATABASE_URL` can also come from the environment.
- `app/__init__.py`: `create_app()` factory. It also switches on `PRAGMA foreign_keys` for SQLite, which the cascade deletes depend on.
- `app/extensions.py`: the extension objects and the SQLAlchemy constraint naming convention. Migrations use `render_as_batch=True` so Alembic can alter SQLite tables; keep both.
- `app/models.py`: `User`, `Procurement`, `Supplier`, `Offer`, plus the Flask-Login `user_loader`. DB check constraints enforce estimate ≥ 0 and the status/price rule on `Offer`.
- `app/i18n.py`: locale selector (user's language, else `Accept-Language`, else `de`) and the Jinja filters `money` (cents → currency), `percent` (percent units, one decimal, `signed=True` adds `+`) and `number`.
- `app/auth.py`: `/login` (GET/POST) and `/logout` (POST only, CSRF-protected). `require_login()` is registered as a global `before_request` hook, so **new routes are protected automatically**; only endpoints in `PUBLIC_ENDPOINTS` are open. The `next` redirect only accepts local paths.
- `app/forms.py`: WTForms forms; labels use `lazy_gettext`.
- `app/cli.py`: the `flask user` command group.
- `app/routes/main.py`: placeholder `/` until milestone 3 replaces it with the procurement list.
- `app/templates/base.html`, `_stepper.html` (macro `stepper(procurement, active)`; it links to the `procurements.edit`, `suppliers.index` and `offers.index` endpoints that later milestones must create).
- Pico CSS is vendored in `app/static/vendor/pico.min.css` (v2.1.1) so the server needs no internet access; app styles are in `app/static/app.css`.
- `tests/conftest.py` provides `app`, `client`, `db`, `user` (anna/secret, language `de`) and `auth_client` (logged in) fixtures on `TestConfig`. The `app` fixture keeps one app context open across requests, so Flask-Babel's cached locale on `g` carries over: call `flask_babel.refresh()` in a test after changing the user's language.

## Architecture and rules that span several files

- **Money is stored as integer cents**, never as float. All prices and the estimate are **net**. Gross is always calculated from `Procurement.vat_rate` and never stored.
- **The comparison logic lives in `app/services/comparison.py`** and is a pure function with no Flask or DB imports. Routes and templates only show its result; ranking and flag logic must not go into templates or views. Its unit tests are the main test coverage.
- **Offer status:** a supplier with no `Offer` row is *pending*. `Offer.status` is `received` or `no_offer`, and `price_cents` is NULL when the status is `no_offer`. Only `received` offers are ranked. Tied lowest prices are all marked best.
- **"Unusually low" flag:** the price is ≥ X % below the next lowest offer (only when there are ≥ 2 offers) or ≥ Y % below the estimate. The thresholds and the colour thresholds for "Δ to estimate" are set in `config.py`, not in the code. The flag is only a warning.
- **Suppliers belong to one procurement.** `external_source` / `external_id` are kept for a later GLPI API import (match on `external_id` when importing again). Don't use them for anything else.
- **i18n:** every text the user sees must be marked for translation (`_()` / `gettext`). German and English. The locale comes from `User.language`, and money and percent formatting follow the locale through Jinja filters in `app/i18n.py`.
- **Auth:** every route except `/login` requires login. There is no audit trail.

## Out of scope for now

Lots (Lose), weighted award criteria, PDF export and the GLPI API. Don't build them unless asked.
