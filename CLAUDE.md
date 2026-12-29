# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

Milestones 1–7 and 9 (supplier directory and awards) are done, milestone 12a (read-only JSON API) is on branch `api-read-only`, plus dark mode, the reference number format, list filters and the documentation PDF. Milestone 8 (GLPI import) is a draft. `README.md` covers setup, configuration and running on a server; see the milestone list in `PLAN.md`. `PLAN.md` is the source of truth for scope, decisions, data model, routes and milestones. Read it before starting work, and update it when a decision changes. Keep this file describing the code as built.

## Purpose

A Flask web app for managing procurements (Vergaben) in the German public sector. There are three steps per procurement:
1. general information (reference no. `<prefix><ID>`, prefix configurable, e.g. `VG.2026.114S`, title, description, net cost estimate, VAT rate)
2. the supplier list (picked from the shared supplier directory or typed in)
3. offer entry and price comparison, the award (with a reason when needed) and the documentation PDF

The procedure is always the Verhandlungsvergabe ohne Teilnahmewettbewerb (§ 12 Abs. 2 UVgO).

It runs only on a single internal server for now, as a systemd user service with gunicorn (see README).

## Stack

Python 3.14, Flask 3, Flask-SQLAlchemy, Flask-Migrate (Alembic), Flask-WTF, Flask-Login, Flask-Babel, Jinja2 + Pico CSS, SQLite, WeasyPrint (PDF; needs Pango). Packages are managed with `uv` (`pyproject.toml`). Tests use pytest.

## Commands

```bash
uv sync                                    # install deps
uv run flask run --debug                 # dev server (.flaskenv sets FLASK_APP) (add --host 0.0.0.0 for access from other machines)
uv run flask db upgrade          # apply migrations
uv run flask db migrate -m "msg" # create a migration after changing models
uv run flask user create NAME [--display-name ..] [--language de|en]   # prompts for password; no self-registration
uv run flask user list | set-password NAME
uv run flask seed [--user NAME]  # sample procurements (made-up companies); skips those that already exist
uv run pytest                              # all tests
uv run pytest tests/test_comparison.py::test_name   # a single test
uv run pybabel extract -F babel.cfg -k _l -o messages.pot . && uv run pybabel update -i messages.pot -d app/translations
uv run pybabel compile -d app/translations # required after editing .po files (.mo files are not in git)
# tests/test_i18n.py fails if a marked string is missing from the .po file or untranslated
./deploy/update.sh                         # production update on the server: uv sync, DB backup, migrate, compile, restart
systemctl --user status|restart procurement-app; journalctl --user -u procurement-app -f
```

## Code layout (as built)

- `wsgi.py` + `gunicorn.conf.py`: production entry point. `wsgi.py` refuses to start with the default `SECRET_KEY`. `deploy/procurement-app.service` is a systemd **user** unit (lingering is on for the account); `deploy/update.sh` is the update procedure.
- `default_config.py`: `Config` (defaults, `REFERENCE_PREFIX`, `MIN_SUPPLIERS` (hint on steps 2–3 via `_min_suppliers.html`), `ORGANISATION_NAME` (PDF letterhead; set in `instance/config.py`), comparison thresholds, Δ colour thresholds) and `TestConfig` (in-memory SQLite, no CSRF). Secrets and machine-specific overrides go in `instance/config.py` (not checked in; `instance/config.py.dist` is the example); `SECRET_KEY` and `DATABASE_URL` can also come from the environment.
- `app/__init__.py`: `create_app()` factory. It also sets SQLite pragmas on every connection: `foreign_keys` (the cascade deletes depend on it), `journal_mode=WAL` and `busy_timeout` (for several gunicorn workers).
- `app/extensions.py`: the extension objects and the SQLAlchemy constraint naming convention. Migrations use `render_as_batch=True` so Alembic can alter SQLite tables; keep both.
- `app/models.py`: `User`, `Procurement`, `Company`, `Supplier`, `Offer`, plus the Flask-Login `user_loader`. `Procurement.awarded_supplier` uses `post_update=True` to break the procurement ↔ supplier FK cycle. DB check constraints enforce estimate ≥ 0 and the status/price rule on `Offer`. Alembic autogenerate does not detect check constraints: add them to migrations by hand, named with `op.f('ck_<table>_<name>')` so the naming convention doesn't prefix them twice.
- `app/i18n.py`: locale selector (the logged-in user's `language`, else the language chosen on the login page (stored in the session), else `Accept-Language`, else `de`); the Jinja filters `money` (cents → currency, `signed=True` adds `+`), `percent` (percent units, one decimal, `signed=True` adds `+`), `number`, `date` and `datetime` (no time zone conversion: pass local time); and `parse_decimal_input` / `format_decimal_input` for numbers users type (`12.345,67` in de, `12,345.67` in en; rejects the other locale's format, `NaN`, exponents and too many decimals).
- `app/auth.py`: `/login` (GET/POST) and `/logout` (POST only, CSRF-protected). `require_login()` is registered as a global `before_request` hook, so **new routes are protected automatically**; only endpoints in `PUBLIC_ENDPOINTS` are open. The `next` redirect only accepts local paths.
- `app/forms.py`: WTForms forms. `ProcurementForm` upper-cases the reference number and requires the `REFERENCE_PREFIX` template followed by an ID (`app/services/reference.py`: `{year}` placeholder, plain `VG` means `VG.{year}.`; an invalid template stops `create_app()`); `reference_no_template()` gives the pre-fill for the new form (`VG.2026.`), and `procurements/form.html` puts the cursor after it. `LocaleDecimalField` (a `Decimal`) and `MoneyField` (integer cents) parse and render numbers in the user's locale; use them for every number input. Labels and validator messages use `lazy_gettext` imported as `_l`, which is why extraction needs `-k _l`.
- `app/cli.py`: the `flask user` command group and `flask seed`. The sample data lives in `app/seed.py`.
- `app/errors.py`: translated error pages (`errors/error.html`) for 400/403/404/405/500, and an "expired form" page for CSRF errors.
- `app/api/` (blueprint `api`, prefix `/api/v1`): the read-only JSON API (milestone 12a). `__init__.py` has `_require_token()` (bearer token, sets `g.api_user` / `g.api_token`; the session cookie is not accepted, the blueprint is CSRF-exempt, and `require_login()` skips `api.*`, so **new API routes are protected automatically**; only `api.PUBLIC_ENDPOINTS` (the spec) are open), `ApiError` and `json_error()` (`{"error": {"code", "message", "fields"}}`, English messages, stable codes; `app/errors.py` returns JSON for any error under `/api/`). `views.py` holds thin routes that call `app/services`; `schemas.py` turns models and `ComparisonResult` into JSON (cents, decimal strings, ISO dates, UTC times with `Z`). `openapi.json` is the hand-written spec; `tests/test_api.py` fails if a route is missing from it. The API list defaults to `award=all` and answers unknown filter values with 400 (the web list falls back to defaults). The locale selector uses `g.api_user.language` first (PDF language).
- `app/services/tokens.py`: API tokens `pa_<prefix>_<secret>`; `ApiToken` stores the prefix (unique, for lookup) and the SHA-256 of the whole token, never the token. `verify_token()` writes `last_used_at` at most every 5 minutes. CLI: `flask token create USER --name .. | list [--user] | revoke PREFIX` (`app/cli.py`). There is no token page in the web UI (decided).
- `app/services/procurements.py`: shared by the web and the API: `ListFilters` + `list_query()` (the procurement list with supplier/offer counts and best price; `q` searches reference no. and title), `suppliers_of()`, `compare_procurement()`, `award_hint_codes()` (`not_lowest`, `unusually_low`; `routes/offers.award_hints()` only translates them). `app/services/companies.py`: `list_query()` and `participations()` for the directory. **Put rules and queries that a route needs here, not in the view, so the API and the later MCP server use the same code.**
- `app/services/directory.py`: the supplier directory. `normalise_name()` gives `Company.name_key` (trimmed, whitespace collapsed, case-folded; unique). A `before_flush` hook links every new `Supplier` without a company to one found or created by name, so `Supplier.company_id` is never NULL.
- `app/routes/companies.py` (blueprint `companies`, prefix `/companies`): the overview (awards won, awarded net value, last award; search, active/archived filter, sort), `/new` (add a company without a procurement; shares `companies/edit.html` with `company=None`), `/<company_id>` detail (won and other procurements), `/<company_id>/edit`, `/<company_id>/archive` and `/<company_id>/delete` (POST; only without suppliers, the FK is `RESTRICT`).
- `app/routes/settings.py`: `/settings/theme` and `/settings/language` (DE/EN buttons in the header). The language route is in `PUBLIC_ENDPOINTS` so it works on the login page; for a logged-in user it also saves `User.language`.
- `app/routes/procurements.py` (blueprint `procurements`): `/` list (query filters `award=open|awarded|all`, default `open` = no award yet; `offers=any|none|partial`, where partial = some received and others pending; `mine=1` = created by the current user), `/procurements/new`, `/procurements/<id>/edit`, `/procurements/<id>/delete` (POST, cascades). Creating redirects to step 2. The list's best price is a SQL `MIN` over received offers, for display only.
- `app/routes/suppliers.py` (blueprint `suppliers`, prefix `/procurements/<id>/suppliers`): the list with the add form on the same page (GET/POST `""`; a typed name reuses an existing company unchanged), `/from-directory` (POST, copies a company into a new supplier), `/<supplier_id>/edit`, `/<supplier_id>/delete` (POST, also deletes the offer). The "Save and continue" button in the step navigation submits the add form with `action=continue`: it adds a typed supplier and opens step 3, or just opens step 3 if the form is empty. A supplier ID that belongs to another procurement gives 404. Names are unique per procurement, compared case-insensitively in the form (the DB constraint is case-sensitive).
- `app/services/comparison.py`: `compare(estimate_cents, vat_rate, offers: list[OfferInput], cfg: ComparisonConfig) -> ComparisonResult`. Frozen dataclasses; percentages are exact `Decimal`s (round only for display); gross is rounded half up to cents. `ComparisonConfig.from_mapping(app.config)` reads the thresholds. `tests/test_comparison.py` includes a test that fails if the module imports anything beyond the standard library.
- `app/routes/offers.py` (blueprint `offers`, prefix `/procurements/<id>/offers`): GET shows the comparison and the editable table; POST saves all rows at once. The form is `OffersForm` (a `FieldList` of `OfferRowForm`, one per supplier, matched by a hidden `supplier_id`; IDs of other procurements are ignored). The template looks up each comparison row's form entry in `entries` (dict by supplier ID). POST `/award` saves the award and its reason (`AwardForm`; the reason is required when `award_hints()` is not empty; choices are the received offers, which is also the validation); saving offers clears the award if the winner's offer is no longer received. `app/static/offers.js` only disables inputs that don't apply to the chosen status; the page works without it.
- `/documentation.pdf` (offers blueprint) renders `pdf/documentation.html` with WeasyPrint (imported inside the view because loading it is slow; needs Pango on the machine). `render_documentation_html()` returns the HTML, which the tests check. The PDF template is self-contained (no Pico, black on white, `@page` footer with page numbers) and signs with "im Auftrag" and the exporting user's name.
- `app/templates/base.html`; `_stepper.html` (macro `stepper(procurement, active)`, `procurement=None` on the new page disables steps 2–3); `_form.html` (macro `field(f, **attrs)` renders label, input and errors with `aria-invalid`; use it for every form field); `_offer_status.html` (macro `offer_status(offer)`: the pending / received / no offer badge); `_procurement_heading.html` (macro `procurement_heading(procurement)`: the one-line "Reference no. – Title" heading on steps 1–3).
- Pico CSS is vendored in `app/static/vendor/pico.min.css` (v2.1.1) so the server needs no internet access; app styles are in `app/static/app.css`.
- **Dark mode:** `User.theme` is `auto` (follow the OS), `light` or `dark`. `base.html` renders `data-theme` on `<html>` only for light/dark, so Pico's own OS detection handles `auto`. The header button posts to `/settings/theme` (`app/routes/settings.py` also injects `theme` and `language_names` into every template) and cycles auto → light → dark. **Every colour in `app.css` must go through the `--app-*` tokens at the top of the file**, which have a light and a dark value; don't hard-code colours elsewhere.
- `tests/conftest.py` provides `app`, `client`, `db`, `user` (anna/secret, language `de`) and `auth_client` (logged in) fixtures on `TestConfig`. The `app` fixture keeps one app context open across requests, so Flask-Babel's cached locale on `g` carries over: call `flask_babel.refresh()` in a test after changing the user's language. The `user` fixture uses a cheap password hash to keep the suite fast.

## Architecture and rules that span several files

- **Money is stored as integer cents**, never as float. All prices and the estimate are **net**. Gross is always calculated from `Procurement.vat_rate` and never stored.
- **The comparison logic lives in `app/services/comparison.py`** and is a pure function with no Flask or DB imports. Routes and templates only show its result; ranking and flag logic must not go into templates or views. Its unit tests are the main test coverage.
- **Offer status:** a supplier with no `Offer` row is *pending*. `Offer.status` is `received` or `no_offer`, and `price_cents` is NULL when the status is `no_offer`. Only `received` offers are ranked. Tied lowest prices are all marked best.
- **"Unusually low" flag:** the price is ≥ X % below the next lowest offer (only when there are ≥ 2 offers) or ≥ Y % below the estimate. The thresholds and the colour thresholds for "Δ to estimate" are set in `default_config.py`, not in the code. The flag is only a warning.
- **Suppliers belong to one procurement; companies are shared.** A `Supplier` is a snapshot of a `Company` for one procurement. Editing a company never changes existing suppliers, and editing a supplier changes the company only with the explicit switch. `Company.external_source` / `external_id` are kept for the GLPI import (match on `external_id` when importing again). Don't use them for anything else.
- **Award:** `Procurement.awarded_supplier_id` is an explicit choice on step 3 and is what "won" means; the best offer is only pre-selected. Only a supplier of the same procurement with a received offer can be awarded. When the award does not go to the lowest offer or goes to an unusually low one, `Procurement.award_reason` is required; otherwise these warnings are hints only. Clearing the award also clears the reason.
- **Migrations on SQLite:** `migrations/env.py` turns foreign keys off while migrating (batch mode recreates tables and would otherwise cascade-delete child rows) and runs `foreign_key_check` afterwards.
- **i18n:** every text the user sees must be marked for translation (`_()` / `gettext`). In templates, `_()` always %-formats, so a literal `%` in a msgid breaks rendering: write `%%` or avoid it. German and English. The locale comes from `User.language`, and money and percent formatting follow the locale through Jinja filters in `app/i18n.py`.
- **Auth:** every route except `/login` requires login; the API requires a bearer token instead. There is no audit trail.

## Out of scope for now

Lots (Lose), weighted award criteria, other procedure types (the app only handles the Verhandlungsvergabe ohne Teilnahmewettbewerb, stated as fixed text in the PDF), stored PDFs and the GLPI API. Don't build them unless asked.
