# Procurement App – Plan

Web app for managing procurements (Vergaben) in the German public sector.
Runs on the internal single internal server for now.

## Decisions

| Topic | Decision |
|---|---|
| Stack | Python 3.14, Flask 3, Flask-SQLAlchemy, Flask-Migrate, Flask-WTF, Flask-Login, Flask-Babel, Jinja2, Pico CSS (vendored, no CDN) |
| DB | SQLite (`instance/procurement.db`), can move to PostgreSQL later |
| Packaging | `uv` + `pyproject.toml` |
| Languages | German + English. Switch in the header and remember the choice per user. Uses Flask-Babel. On the login page the choice is kept in the session; after login the user's saved language wins |
| Dark mode | Follows the OS by default. A header button switches System / Light / Dark, remembered per user (`User.theme`) |
| Number format | Depends on language (`1.234,56 €` / `€1,234.56`) |
| Money | Stored as integer cents. All prices are entered **net**; gross is calculated with the procurement's VAT rate (default 19 %) |
| Suppliers | A list per procurement. Entered by hand now, imported from GLPI later |
| Best offer | Lowest net price among the offers received |
| No offer | Each supplier's offer has a status: *pending* (no entry yet), *received* or *no offer submitted*. Only *received* counts in the ranking |
| Unusually low offer | Flagged when the price is **≥ 20 % below the next lowest offer** or **≥ 20 % below the cost estimate**. Both thresholds can be changed in the config. The flag is only a warning; the user has to review the offer (Aufklärung, cf. § 60 VgV / § 44 UVgO) |
| Ranking | Tied prices share a rank and the next rank is skipped (1, 1, 3). Unranked rows are sorted: no offer, then pending, each by name |
| "Next lowest offer" rule | Compared with the next **strictly higher** price, so tied offers are not compared with each other. Applies to every received offer that has a higher one, not only the cheapest |
| Offer date | `Offer.received_at` is a date (no time) |
| Saving step 3 | All rows are validated first; if one row is invalid, nothing is saved. A *received* offer needs a price; the price is ignored for *no offer*; setting a row back to *pending* deletes its offer (including date and notes) |
| Lots | Not supported |
| Hosting | gunicorn as a systemd user service on the server, port 8000, plain HTTP on the internal network. SQLite in WAL mode; `deploy/update.sh` backs up the DB before migrating |
| Auth | Login with username and password (hashed). Users are created with the CLI (`flask user create`). No self-registration and no audit trail |
| Out of scope for now | PDF export, GLPI API, weighted criteria, lots |

## Data model

```
User         id, username (unique), password_hash, display_name, language ('de'|'en'),
             theme ('auto'|'light'|'dark', default 'auto')

Procurement  id, reference_no (Vergabenummer, unique), title, description,
             cost_estimate_cents (net), vat_rate (default 19.00),
             created_by → User, created_at, updated_at

Supplier     id, procurement_id → Procurement (cascade delete),
             name, address, contact_person, email, phone,
             external_source (NULL | 'glpi'), external_id   # for the GLPI import later
             unique(procurement_id, name)

Offer        id, supplier_id → Supplier (unique, cascade delete),
             status ('received' | 'no_offer'),
             price_cents (net, NULL if no_offer),
             received_at (date), notes
```

A supplier with no `Offer` row is shown as *pending*.

## Pages

| Route | Page |
|---|---|
| `/login`, `/logout` | Login |
| `/` | Procurement list: reference no., title, estimate, number of suppliers and offers, best price |
| `/procurements/new`, `/procurements/<id>/edit` | **Step 1**: general information |
| `/procurements/<id>/suppliers` | **Step 2**: list of suppliers with add, edit and delete |
| `/procurements/<id>/offers` | **Step 3**: offer entry and comparison |

A step bar (1 General → 2 Suppliers → 3 Offers) is shown on every procurement page.

### Step 3: offers & comparison

One table with one row per supplier:

| Rank | Supplier | Status | Net | Gross | Δ to estimate (€ / %) | Δ to best (%) | Flags |
|---|---|---|---|---|---|---|---|

- Status, price, date and notes can be edited in the row. One "Save" button saves the whole table.
- The best offer is highlighted (★ + green row).
- Δ to estimate is coloured: green ≤ 0 %, yellow up to +10 %, red above +10 % (thresholds in the config).
- ⚠ badge "unusually low" with a tooltip that says which rule applied.
- Suppliers with *pending* or *no offer submitted* appear at the bottom in grey and have no rank.
- Summary box: estimate (net/gross), best offer, savings against the estimate, and offers received/no offer/pending (e.g. "3 / 1 / 1").
- Empty states: no suppliers yet (link to step 2), no offers received yet.

## Comparison logic (`app/services/comparison.py`)

A pure function with no Flask or DB dependency, unit-tested:

```python
compare(estimate_cents, vat_rate, offers: list[OfferInput], cfg) -> ComparisonResult
```

- ranks the *received* offers by net price; tied prices share a rank
- calculates gross, Δ to estimate in € and %, Δ to best
- sets `is_best` (can be more than one when prices tie)
- sets `unusually_low` with reasons: below the next lowest offer by more than the threshold, and/or below the estimate by more than the threshold. The next-offer rule only applies when there are at least 2 offers
- handles an estimate of 0 or missing (no % values)

## Project layout

```
procurement-app/
  pyproject.toml
  babel.cfg
  config.py
  app/
    __init__.py          # app factory
    extensions.py        # db, migrate, csrf, login_manager, babel
    models.py
    forms.py
    auth.py              # login/logout blueprint
    cli.py               # flask user create / list / set-password
    i18n.py              # locale selector, money/percent filters
    services/comparison.py
    routes/procurements.py
    routes/suppliers.py
    routes/offers.py
    templates/  (base, _stepper, auth/, procurements/, suppliers/, offers/)
    static/app.css
    translations/de/LC_MESSAGES/messages.po
  migrations/
  tests/  (test_comparison.py, test_routes.py)
```

## Milestones

1. **Scaffold** ✅ (2026-12-18): pyproject, app factory, config, models, first migration, base layout, Babel setup
2. **Auth** ✅ (2026-12-18): Flask-Login, login page, CLI commands for users, every route requires login
3. **Step 1** ✅ (2026-12-18): create, edit, list and delete procurements, with validation (unique reference no., estimate ≥ 0)
4. **Step 2** ✅ (2026-12-18): add, edit and delete suppliers
5. **Step 3** ✅ (2026-12-18): comparison service with tests, offer entry, comparison table, flags
6. **i18n & polish** ✅ (2026-12-18): German translations, language switch, number formats, sample data command (`flask seed`)
7. **Run on the server** ✅ (2026-12-18): README, run with `flask run --host 0.0.0.0` (dev) or gunicorn and a systemd unit

8. **GLPI supplier import** (draft, open questions below): pick suppliers from GLPI on step 2

## Milestone 8 (draft): import suppliers from GLPI

Sources: `apirest.md`, `src/Supplier.php`, `src/Contact.php` and `src/Glpi/Api/HL/` in github.com/glpi-project/glpi (main).

### Which API

GLPI has two APIs:
- **Legacy REST API** `apirest.php`: documented in `apirest.md`, available in GLPI 9.x–11.x. Auth: `GET /initSession` with `Authorization: user_token <token>` (or Basic) and an optional `App-Token`; it returns a `session_token` that is sent as the `Session-Token` header; `GET /killSession` ends it.
- **High-level API** (GLPI 11+, `src/Glpi/Api/HL`, `/Management/Supplier`): newer, with RSQL filters and OAuth, but the auth flow and the Supplier schema aren't documented clearly in the repo.

**Proposal: use the legacy API.** It is documented, stable and works with GLPI 10 and 11. Keep the client behind a small interface so it can be switched to the HL API later.

### Calls used (read-only)

| Purpose | Request |
|---|---|
| Log in | `GET /apirest.php/initSession` (headers `Authorization: user_token …`, `App-Token: …`) |
| Search by name | `GET /apirest.php/Supplier/?searchText[name]=<text>&is_deleted=false&range=0-49&expand_dropdowns=true` |
| One supplier | `GET /apirest.php/Supplier/<id>` |
| Its contacts | `GET /apirest.php/Supplier/<id>/Contact_Supplier` → `GET /apirest.php/Contact/<id>` (verify on the live server; sub-item listing per `apirest.md`) |
| Log out | `GET /apirest.php/killSession` (always, in `finally`) |

GET requests must have an empty body. Pagination uses `range=0-49` and the `Content-Range: 0-49/200` response header (status 206 if partial). `searchText[name]` returns DB column names, so we don't need the numeric search-option ids that `/search/Supplier` uses.

### Field mapping (`glpi_suppliers` → `Supplier`)

| App | GLPI |
|---|---|
| `name` | `name` |
| `address` | `address`, then `postcode town`, then `country` (multi-line) |
| `phone` | `phonenumber` |
| `email` | `email` |
| `contact_person` | first linked contact: `firstname name` (empty if none) |
| `external_source` / `external_id` | `'glpi'` / GLPI `id` (as a string) |

Only suppliers with `is_active = 1` and not deleted are offered. Not imported: `fax`, `website`, `comment`, `registration_number`, `suppliertypes_id`.

### Code

- `config.py`: `GLPI_URL` (e.g. `https://glpi.example/apirest.php`), `GLPI_APP_TOKEN`, `GLPI_USER_TOKEN`, `GLPI_VERIFY_TLS` (true or a CA bundle path), `GLPI_TIMEOUT` (5 s). The tokens only go in `instance/config.py` or the environment. If `GLPI_URL` is not set, the feature is hidden.
- `app/services/glpi.py`: `GlpiClient` (httpx; a context manager that opens and closes the session), `search_suppliers(text) -> list[GlpiSupplier]`, `get_supplier(id) -> GlpiSupplier`, and a pure `to_supplier_fields(GlpiSupplier) -> dict` mapping. Errors become a `GlpiError` with a message the user can read (unreachable, timeout, 401 bad token, 403 missing right).
- Step 2 (`suppliers/index.html`): a "Search in GLPI" box next to the manual form. A GET with `?glpi_q=` shows the matches (name, town, email, "already in list") with checkboxes; a POST "Take over" imports the selected ones. The browser never talks to GLPI; the tokens stay on the server.
- Import rules: skip a supplier whose `external_id` is already in this procurement; skip one whose name exists (case-insensitive) and say so. Imported suppliers stay editable.
- "Update from GLPI" button on an imported supplier: fetches it again by `external_id` and overwrites name, address, contact, email and phone.
- `flask glpi check`: logs in, reads one supplier page and prints the count, to test the URL, tokens and rights on the app server.
- New dependency: `httpx`.

### GLPI side (admin)

- Enable the API (Setup → General → API), add an API client with an App-Token, and restrict it to the app server's IP.
- A dedicated read-only user whose profile has the right **`contact_enterprise`** (Management → Suppliers/Contacts) set to *Read*, in the entity (recursive) that holds the suppliers. Its "Remote access key" is the `user_token`.

### Tests

There are no live calls in tests. Client tests use `httpx.MockTransport` with JSON shaped like GLPI responses (login, search, 206 with `Content-Range`, 401, timeout, session always killed). There are mapping tests, and route tests with a fake client (import, duplicates, GLPI down → flash message and manual entry still works, feature hidden without `GLPI_URL`).

### Open questions

1. Which GLPI version runs, at which URL, and does the app server reach it (HTTPS, internal CA)?
2. Can an API client, App-Token and read-only API user be set up (who does it)?
3. Import flow: search and pick per procurement (proposed), or also import the whole GLPI supplier list at once?
4. Should "Update from GLPI" overwrite local edits, or should imported fields be read-only in the app?
5. Contact person: first linked contact, or let the user choose when there are several?

## Later

- PDF export of the comparison for the record (Vergabevermerk)
- Weighted award criteria
