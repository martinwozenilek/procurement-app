# Procurement App – Plan

Web app for managing procurements (Vergaben) in the German public sector.
Runs on a single internal server for now.

## Decisions

| Topic | Decision |
|---|---|
| Stack | Python 3.14, Flask 3, Flask-SQLAlchemy, Flask-Migrate, Flask-WTF, Flask-Login, Flask-Babel, Jinja2, Pico CSS (vendored, no CDN) |
| DB | SQLite (`instance/procurement.db`), can move to PostgreSQL later |
| Packaging | `uv` + `pyproject.toml` |
| Languages | German + English. Switch in the header and remember the choice per user. Uses Flask-Babel. On the login page the choice is kept in the session; after login the user's saved language wins |
| Dark mode | Follows the OS by default. A header button switches System / Light / Dark, remembered per user (`User.theme`) |
| Reference no. | `<prefix><ID>`, e.g. `VG.2026.114S`. The prefix is the template `REFERENCE_PREFIX` (default `VG.{year}.`; `{year}` = four-digit year; a plain value like `ITV` means `ITV.{year}.`) (decided 2026-12-26, template 2026-12-28). The ID is letters and digits, with hyphens allowed inside. Stored upper-case. The new form is pre-filled with the prefix for the current year, so only the ID has to be typed, and the year can still be changed |
| Number format | Depends on language (`1.234,56 €` / `€1,234.56`) |
| Money | Stored as integer cents. All prices are entered **net**; gross is calculated with the procurement's VAT rate (default 19 %) |
| Suppliers | A shared supplier directory (`Company`); each procurement keeps a snapshot per supplier (`Supplier`). Picked from the directory or typed in. Other systems (e.g. GLPI) feed the directory through the JSON API via a separate middleware, not from inside this app (decided 2026-12-29) |
| Best offer | Lowest net price among the offers received |
| No offer | Each supplier's offer has a status: *pending* (no entry yet), *received* or *no offer submitted*. Only *received* counts in the ranking |
| Unusually low offer | Flagged when the price is **≥ 20 % below the next lowest offer** or **≥ 20 % below the cost estimate**. Both thresholds can be changed in the config. The flag is only a warning; the user has to review the offer (Aufklärung, cf. § 60 VgV / § 44 UVgO) |
| Ranking | Tied prices share a rank and the next rank is skipped (1, 1, 3). Unranked rows are sorted: no offer, then pending, each by name |
| "Next lowest offer" rule | Compared with the next **strictly higher** price, so tied offers are not compared with each other. Applies to every received offer that has a higher one, not only the cheapest |
| Offer date | `Offer.received_at` is a date (no time) |
| Saving step 3 | All rows are validated first; if one row is invalid, nothing is saved. A *received* offer needs a price; the price is ignored for *no offer*; setting a row back to *pending* deletes its offer (including date and notes) |
| Lots | Supported since milestone 14 (planned 2026-12-31): see that section |
| Hosting | gunicorn as a systemd user service on an internal server, port 8000, plain HTTP on the internal network. SQLite in WAL mode; `deploy/update.sh` backs up the DB before migrating |
| Auth | Login with username and password (hashed). Users are created with the CLI (`flask user create`). No self-registration and no audit trail |
| PDF documentation | After the award, step 3 offers a "Vergabedokumentation" PDF (WeasyPrint, from `pdf/documentation.html`): letterhead (`ORGANISATION_NAME`), general data, every supplier asked for an offer, offers and price comparison, award with reason, and fields for place/date and signature with the exporting user's name. Generated on every request, not stored (no audit-proof archive for now) (decided 2026-12-26) |
| Fewer than three suppliers | Steps 2 and 3 show a hint when 1–2 suppliers were asked (§ 12 Abs. 2 UVgO: in principle at least three). Only a hint; `MIN_SUPPLIERS` in `default_config.py` |
| Award | An explicit choice on step 3 (`Procurement.awarded_supplier_id`, `awarded_at`); the best offer is only pre-selected. Only a received offer can be awarded |
| Award reason | `Procurement.award_reason`, required when the award does not go to the lowest offer or goes to an unusually low one; shown in the PDF |
| Procedure type | The app only handles the Verhandlungsvergabe ohne Teilnahmewettbewerb (§ 12 Abs. 2 UVgO); a Direktauftrag needs no offer comparison. So there is no procedure field: the PDF states this procedure as fixed text (decided 2026-12-26) |
| Development process | Every feature ships on web, API and MCP in the same milestone; rules stay in `app/services/`. Not API first with a JS front end: the web stays server-rendered (decided 2026-12-31) |
| Out of scope for now | Connecting to the GLPI API (a middleware will use our API instead), weighted criteria, other procedure types, stored/audit-proof PDFs |

## Data model

```
User         id, username (unique), password_hash, display_name, language ('de'|'en'),
             theme ('auto'|'light'|'dark', default 'auto')

Procurement  id, reference_no (Vergabenummer VG.<year>.<ID>, unique), title, description,
             cost_estimate_cents (net), vat_rate (default 19.00),
             created_by → User, created_at, updated_at,
             awarded_supplier_id → Supplier (NULL, ON DELETE SET NULL), awarded_at (date),
             award_reason (text, default '')

Company      id, name, name_key (normalised name, unique), address, contact_person,
             email, phone, is_active (default true),
             external_source, external_id   # reference in an external system, for a future sync middleware
             created_at, updated_at

Supplier     id, procurement_id → Procurement (cascade delete),
             company_id → Company (NOT NULL, ON DELETE RESTRICT),
             name, address, contact_person, email, phone   # snapshot for this procurement
             unique(procurement_id, name), unique(procurement_id, company_id)

Offer        id, supplier_id → Supplier (unique, cascade delete),
             status ('received' | 'no_offer'),
             price_cents (net, NULL if no_offer),
             received_at (date), notes
```

A supplier with no `Offer` row is shown as *pending*. "Awarded" (won) is derived from
`awarded_supplier_id`; there is no status field.

## Pages

| Route | Page |
|---|---|
| `/login`, `/logout` | Login |
| `/` | Procurement list: reference no., title, estimate, number of suppliers and offers, best price, award. Filters: open (default, no award yet) / awarded / all; no offers received / some offers with others pending; only mine (created by me) |
| `/procurements/new`, `/procurements/<id>/edit` | **Step 1**: general information |
| `/procurements/<id>/suppliers` | **Step 2**: list of suppliers; add from the directory or by hand, edit, delete; "Save and continue" |
| `/procurements/<id>/offers` | **Step 3**: offer entry and comparison, award with reason |
| `/procurements/<id>/offers/documentation.pdf` | Procurement documentation PDF (after the award) |
| `/companies`, `/companies/new`, `/companies/<id>`, `/companies/<id>/edit` | Supplier directory: overview with awards won, add, detail with won procurements, edit/archive/delete (see milestone 9) |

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
  default_config.py      # defaults; instance/config.py (not in git) overrides them
  wsgi.py, gunicorn.conf.py, deploy/  (systemd user unit, update.sh)
  app/
    __init__.py          # app factory, SQLite pragmas
    extensions.py        # db, migrate, csrf, login_manager, babel
    models.py
    forms.py
    auth.py              # login/logout blueprint
    cli.py, seed.py      # flask user …, flask seed
    errors.py
    i18n.py              # locale selector, money/percent/number/date filters
    services/comparison.py
    services/directory.py
    routes/procurements.py, suppliers.py, offers.py, companies.py, settings.py
    templates/  (base, _stepper, _form, _offer_status, _procurement_heading, _min_suppliers,
                 auth/, procurements/, suppliers/, offers/, companies/, pdf/, errors/)
    static/app.css, offers.js, vendor/pico.min.css
    translations/de/LC_MESSAGES/messages.po
  migrations/
  tests/
```

## Milestones

1. **Scaffold** ✅ (2026-12-18): pyproject, app factory, config, models, first migration, base layout, Babel setup
2. **Auth** ✅ (2026-12-18): Flask-Login, login page, CLI commands for users, every route requires login
3. **Step 1** ✅ (2026-12-18): create, edit, list and delete procurements, with validation (unique reference no., estimate ≥ 0)
4. **Step 2** ✅ (2026-12-18): add, edit and delete suppliers
5. **Step 3** ✅ (2026-12-18): comparison service with tests, offer entry, comparison table, flags
6. **i18n & polish** ✅ (2026-12-18): German translations, language switch, number formats, sample data command (`flask seed`)
7. **Run on a server** ✅ (2026-12-18): README, run with `flask run --host 0.0.0.0` (dev) or gunicorn and a systemd unit

8. ~~**GLPI supplier import**~~ dropped (2026-12-29): with our own API, a separate middleware will sync suppliers from GLPI into the directory; this app does not talk to GLPI
9. **Supplier directory and awards** ✅ (2026-12-26): reuse suppliers across procurements, record the award, overview of who won what; add suppliers directly in the directory
10. **UI improvements** ✅ (2026-12-26): reference no. `VG.<year>.<ID>` pre-filled on new procurements, "Save and continue" on step 2, list filters (open by default, offer state, only mine), one-line heading
11. **Procurement documentation** ✅ (2026-12-26): award reason, PDF export with letterhead and signature ("im Auftrag"), fixed procedure type, hint when fewer than three suppliers, heading "Reference no. – Title"
12. **JSON API**: API under `/api/v1` with token auth, as the base for a later MCP server. **12a read-only** ✅ (2026-12-29); **12b writes** ✅ (2026-12-29), **12c MCP server** ✅ (2026-12-29); all on branch `api`, merged into `main` (2026-12-30)
13. **Product lines (Produktbereiche)**: group companies and procurements by product line, with their own pages and a list filter. **13a web** ✅ (2026-12-30), **13b API and MCP** ✅ (2026-12-30); on branch `product-lines`, merged into `main` (2026-12-30)
14. **Lots (Lose)**: a procurement can be split into several lots, each with its own estimate, suppliers, offers, comparison and award. **14a data model, migration and web** ✅ (2026-12-31), **14b PDF** ✅ (2026-12-31), **14c API and MCP** ✅ (2026-12-31); on branch `lots`

## Milestone 9: supplier directory and awards

Goal: a supplier entered once is stored in the DB and can be picked again for later procurements. A new page lists all suppliers with the number of procurements each has won; a supplier's page lists those procurements.

### Decisions (2026-12-26)

| Topic | Decision |
|---|---|
| Directory vs. per-procurement supplier | New table `Company` (the directory). `Supplier` stays the per-procurement entry and gets `company_id`. Its name, address and contact remain a **snapshot** of what applied in that procurement, so later edits to the directory don't change old records (the Vergabevermerk needs the old data) |
| What "won" means | **Decided (2026-12-26):** an **explicit award**: `Procurement.awarded_supplier_id`, set on step 3. Only that counts as won. The cheapest offer is only a suggestion, because the lowest price can be excluded (unusually low offer, § 60 VgV) and an open procurement has no winner yet |
| Award rules | Only a supplier with a *received* offer can be awarded. Changing the offer to *no offer* / *pending* or deleting the supplier clears the award (FK `ON DELETE SET NULL` plus a check in the save logic). One winner per procurement (no lots) |
| Award warnings | "Not the lowest offer" and "flagged as unusually low" are shown in the award section. Since milestone 11 they also make the reason (`award_reason`) required |
| Editing on step 2 | Changes only this procurement's copy by default. A switch "Also update the entry in the supplier directory" copies the details to the company too |
| Procurement status | No status field. "Awarded" is derived from `awarded_supplier_id` |
| Overview value | Total awarded value is shown **net**, like everything else |
| Matching an existing company | Picked explicitly on step 2. When a name is typed by hand, a company with the same name (case-insensitive, trimmed) is reused; otherwise a new one is created. No fuzzy matching |
| Deleting | A company that is linked to any supplier can't be deleted (FK `RESTRICT`); it can be archived (`is_active = false`) so it is no longer offered on step 2. Deleting a procurement leaves the company in place |

### Data model changes

```
Company      id, name (unique, case-insensitive via a normalised column name_key),
             address, contact_person, email, phone,
             is_active (default true), external_source, external_id,
             created_at, updated_at

Supplier     + company_id → Company (NOT NULL after backfill, ON DELETE RESTRICT, index)
             unique(procurement_id, company_id)

Procurement  + awarded_supplier_id → Supplier (NULL, ON DELETE SET NULL)
             + awarded_at (date, NULL)
```

`Procurement.awarded_supplier_id` must point to a supplier of the same procurement; the DB can't check that cheaply, so the route checks it and a test covers it. `Supplier.external_*` are dropped after copying.

**Migration (by hand, `b7f3c2a91d40`):** create `company`; for every existing supplier, find or create a company by `lower(trim(name))` (taking the fields of the most recently updated supplier); set `company_id`; then make it NOT NULL. Two suppliers of one procurement whose names differ only in case keep separate companies. Downgrade copies the external fields back and drops the columns and the table.

**SQLite and batch migrations:** `migrations/env.py` turns `PRAGMA foreign_keys` off while migrating and runs `PRAGMA foreign_key_check` afterwards. Otherwise recreating `supplier` in batch mode would cascade-delete its offers.

### Pages

| Route | Page |
|---|---|
| `/companies` | **Supplier overview**: name, town, number of procurements taken part in, **number won**, total awarded net value, last award date. Sort by won (default) or name; search box; filter active / archived. Link in the header ("Lieferantenverzeichnis", next to "Vergaben") |
| `/companies/<id>` | **Supplier detail**: master data, then the **list of won procurements** (reference no., title, award date, awarded net and gross price, link to step 3); below it, procurements taken part in without winning (offer status, net price, "open" / "awarded to another supplier") |
| `/companies/new` | Add a supplier to the directory directly, without a procurement |
| `/companies/<id>/edit` | Edit master data, archive / reactivate, delete (only without suppliers) |
| Step 2 | A "From the supplier directory" select (active companies not yet in this procurement; POST `/procurements/<id>/suppliers/from-directory`) above the manual form. Picking a company copies its data into the new `Supplier` snapshot. Option "Also update the directory" when editing a supplier |
| Step 3 | Award section under the comparison: radio buttons on received offers, pre-selected suggestion = best offer, warning if the chosen one is flagged as unusually low or isn't the cheapest, plus award date (default today). Saved with its own POST `/procurements/<id>/offers/award` |
| `/` list | New column "Zuschlag" (winner's name) |

### Code

- `app/models.py`: `Company`, the new FKs, `Procurement.awarded_supplier` relationship.
- `app/services/directory.py`: `normalise_name()`, `find_or_create_company()`, copy helpers, and a `before_flush` hook that links any new `Supplier` without a company by name (so seed data and tests need no extra code).
- Overview counts are one SQL query (`COUNT` of procurements whose `awarded_supplier_id` belongs to the company, `SUM` of the awarded offer's price, `MAX(awarded_at)`), not Python loops.
- `app/routes/companies.py` (blueprint `companies`); templates `companies/index.html`, `detail.html`, `edit.html`. Protected by the global login hook automatically.
- `app/routes/offers.py`: award POST, and clearing the award when the winner's offer stops being *received*.
- All new texts translated (de/en), money via the `money` filter, colours only via `--app-*` tokens.
- `flask seed`: reuse companies across sample procurements and award some.

### Tests

Migration backfill (duplicates differing only in case merge into one company); find-or-create; step 2 pick from directory and duplicate check per procurement; award only for received offers of the same procurement; award cleared on status change / supplier delete; overview counts and sums (ties, no awards, archived); detail lists only won procurements; company with suppliers can't be deleted; i18n test stays green.

### Questions (closed)

All answered on 2026-12-26 (see the decisions above): explicit award; a warning first, a required reason since milestone 11; edits change only the snapshot unless the switch is set; no status field; total awarded value, net.

## Milestone 12 (draft): JSON API, later an MCP server

Goal: a small JSON API over the same data and rules as the web pages, designed so that an MCP server can later be a thin layer on top of it (one MCP tool ≈ one API call).

### Decided (2026-12-29)

- Read-only first (12a), writes later (12b).
- Tokens only on the command line (`flask token create|list|revoke`), no settings page.
- Reachable from the whole internal network (same gunicorn bind as the web, `0.0.0.0:8000`).
- Plain HTTP for now; a TLS reverse proxy comes later.
- Rules and queries the API needs are moved into `app/services` (done for the procurement list, suppliers, comparison, award hints, directory list and participations).

As built in 12a, differing from the proposal below: error messages are English (stable `code` for clients; not translated), the spec is `app/api/openapi.json` (JSON, not YAML, no extra dependency), the API list defaults to `award=all` and rejects unknown filter values with 400, `/comparison` adds `hints_by_supplier` (whether awarding each received offer would need a reason). `q` uses SQLite `lower()`, so the search is case-insensitive only for ASCII letters.

### Decisions (proposed)

| Topic | Proposal |
|---|---|
| Style | REST + JSON under `/api/v1`, blueprint `api` in `app/api/`. Version in the path so MCP clients don't break later |
| Auth | Per-user API tokens (`Authorization: Bearer <token>`), no session cookies, so no CSRF on the API. Tokens are created with the CLI (`flask token create USER --name ..`), shown once, stored as a SHA-256 hash with a prefix for lookup. Revocable, `last_used_at`. Calls act as that user (e.g. `created_by`, `mine=1`) |
| Login hook | `require_login()` skips `api.*`; the API blueprint has its own `before_request` that requires a valid token (401 JSON otherwise). New API routes are protected automatically, like the web routes |
| Shared rules | Move the write logic now in the views (create/edit procurement, add supplier from directory or by name, save offers, award + reason, clear award when the winner's offer changes) into `app/services/procurements.py` etc. Web views, API and MCP all call these; no rule is implemented twice. Validation errors are raised as a `ValidationError(field -> messages)` |
| Validation | Plain functions/dataclasses in the services (no WTForms in the API). Web forms keep WTForms for rendering but call the same service checks |
| Numbers | Machine format, not locale: money as integer cents (`estimate_net_cents`), VAT and percentages as decimal strings (`"19.00"`), dates ISO 8601. Gross and the comparison are returned computed, never accepted as input |
| Comparison | `GET .../comparison` returns `compare()`'s result as JSON (ranks, best, unusually-low flags, Δ to estimate, award hints) so an AI client never re-implements the ranking |
| Errors | JSON `{"error": {"code", "message", "fields"}}` with 400/401/403/404/409/422. Messages in the token user's language |
| Lists | `?limit=&offset=` (default 50, max 200), same filters as the web list (`award`, `offers`, `mine`, `q`) |
| Docs | OpenAPI 3.1 spec as a checked-in `app/api/openapi.yaml`, served at `/api/v1/openapi.json`; a test checks every route is in it. The MCP tool descriptions are later taken from it |
| Deletes | Allowed with the same rules as the web (company only without suppliers). The MCP server will expose only read and non-destructive write tools at first |
| Rate limits / audit | None for now (internal network, no audit trail, as for the web) |

### Endpoints

```
GET    /api/v1/me
GET    /api/v1/procurements                       ?award=&offers=&mine=&q=&limit=&offset=
POST   /api/v1/procurements                       {reference_no, title, description, estimate_net_cents, vat_rate}
GET    /api/v1/procurements/<id>                  incl. suppliers, offers, award
PATCH  /api/v1/procurements/<id>
DELETE /api/v1/procurements/<id>
GET    /api/v1/procurements/<id>/suppliers
POST   /api/v1/procurements/<id>/suppliers        {company_id} or {name, address, ...}
PATCH  /api/v1/procurements/<id>/suppliers/<sid>  {..., update_company: false}
DELETE /api/v1/procurements/<id>/suppliers/<sid>
PUT    /api/v1/procurements/<id>/offers/<sid>     {status: pending|received|no_offer, price_net_cents, received_at, notes}
GET    /api/v1/procurements/<id>/comparison
PUT    /api/v1/procurements/<id>/award            {supplier_id, reason}   (422 if reason required and missing)
DELETE /api/v1/procurements/<id>/award
GET    /api/v1/procurements/<id>/documentation.pdf
GET    /api/v1/companies                          ?q=&archived=&sort=
POST   /api/v1/companies
GET    /api/v1/companies/<cid>                    incl. won procurements
PATCH  /api/v1/companies/<cid>                    (incl. archived)
DELETE /api/v1/companies/<cid>                    (409 if it has suppliers)
GET    /api/v1/config                             reference template, MIN_SUPPLIERS, thresholds (read-only)
```

Offers are saved per supplier (`PUT`), unlike the web page's all-rows form; the all-or-nothing rule stays for the web form. `pending` deletes the offer row, as on the web.

### MCP server (later)

- Separate process (`mcp/` package, Python MCP SDK, stdio for desktop clients, streamable HTTP on the server), calling the HTTP API with a user's token, so it needs no DB access and the API stays the only entry point.
- Tools: `list_procurements`, `get_procurement`, `get_comparison`, `search_companies`, `create_procurement`, `add_supplier`, `record_offer`, `set_award`; resources for procurements and the OpenAPI spec. Delete tools only if asked.
- `set_award` returns the award hints, so the client has to supply a reason, just like the web.

### Data model

```
ApiToken     id, user_id (FK, CASCADE), name, token_prefix (unique), token_hash,
             created_at, last_used_at, revoked_at
```

### Code

`app/api/__init__.py` (blueprint, auth hook, error handlers), `app/api/schemas.py` (to/from JSON), `app/api/procurements.py`, `app/api/companies.py`, `app/services/procurements.py` / `suppliers.py` / `offers.py` (extracted from the views), `app/cli.py` (`flask token create|list|revoke`), migration for `api_token`.

### Tests

Token auth (missing, wrong, revoked → 401; session cookie alone does not work); every rule already tested on the web also through the API (unique reference no., award only for received offers, reason required, award cleared on status change, company delete 409); JSON number formats; pagination; OpenAPI covers all routes; web tests stay green after the service extraction.

### 12b as built (2026-12-29)

All write endpoints of the list below, plus `GET .../suppliers/<sid>`. The rules moved from the views and forms into `app/services` (`save_procurement`, `add_supplier`, `add_supplier_from_company`, `update_supplier`, `delete_supplier`, `save_offers`, `set_award`, `remove_award`, `save_company`, `set_active`, `delete_company`); the web pages call the same functions. Offers are saved per supplier in the API (`PUT`); the web keeps its all-rows form, which uses `save_offers()` with every row (all validated first). JSON input is strict: unknown fields and wrong types give 422. Adding an archived company to a procurement gives 422, adding one that is already there 409 `already_added`. All deletes the web allows are in the API (procurement, supplier, company without suppliers).

### Open questions

None.

### 12c as built (2026-12-29)

- `mcp-server/` is its own package (`procurement-mcp`) in a uv workspace, so client machines can install it without Flask: `uvx --from git+…#subdirectory=mcp-server procurement-mcp`. MCP Python SDK 2.x.
- It only calls the HTTP API with the user's token (`PROCUREMENT_API_URL`, `PROCUREMENT_API_TOKEN`); each user runs it locally over stdio with their own token, so actions stay attributed to the right user. Streamable HTTP is available but binds localhost by default, because it has no auth of its own.
- Tools: `whoami`, `get_config`, `list_procurements`, `get_procurement`, `get_comparison`, `list_companies`, `get_company`, `create_procurement`, `update_procurement`, `add_supplier`, `update_supplier`, `record_offer`, `set_award`, `remove_award`, `create_company`, `update_company`; since 13b also `list_product_lines`, `get_product_line`, `create_product_line`, `update_product_line`. **No delete tools** (use the web or the API). Resources: the OpenAPI spec and single procurements.
- Money stays in integer cents (same as the API); the server instructions and tool descriptions say so with an example. The instructions tell the model to ask the user for an award reason instead of inventing one, and to confirm before changing data.
- Not included: the PDF (binary; download it from the app or the API).

## Milestone 13: product lines (Produktbereiche)

Goal: product lines (e.g. "Notebooks", "Netzwerk") that companies from the directory and procurements can be assigned to, so you can see which suppliers and procurements belong to one area. A company or procurement can belong to several product lines.

### Decisions (2026-12-30)

| Topic | Decision |
|---|---|
| What is linked | **`Company`** (the directory), not the per-procurement `Supplier` snapshot. A company keeps its product lines in every procurement |
| Company vs. procurement links | **Independent.** Assigning a product line to a procurement does not touch its suppliers' companies, and the other way round |
| Link tables | Two separate tables, `company_product_line` and `procurement_product_line` (many-to-many) |
| Title / description | Title required and **unique, case-insensitive** (normalised `title_key`, like `Company.name_key`); description optional |
| Archive / delete | Archive (`is_active = false`): no longer offered in the select fields, existing links stay and are still shown. Delete is allowed even with links; the links are removed (`ON DELETE CASCADE` on the link tables), after a confirmation that shows how many companies and procurements are linked |
| Where links are set | Multi-select on the procurement form (step 1) and on the company edit page (also `/companies/new`). **Not** on the product line page, which only shows them |
| Filter | One product line at a time, plus "none" (no product line) and "all" (default), on the procurement list and the supplier directory |
| PDF | Product lines are **not** shown in the documentation PDF |

### Data model

```
ProductLine               id, title, title_key (unique), description (NULL),
                          is_active (default true), created_at, updated_at

company_product_line      company_id → Company (ON DELETE CASCADE),
                          product_line_id → ProductLine (ON DELETE CASCADE),
                          primary key (company_id, product_line_id), index on product_line_id

procurement_product_line  procurement_id → Procurement (ON DELETE CASCADE),
                          product_line_id → ProductLine (ON DELETE CASCADE),
                          primary key (procurement_id, product_line_id), index on product_line_id
```

`Company.product_lines` and `Procurement.product_lines` are `relationship(secondary=...)`, ordered by title. Deleting a procurement or company removes only its links.

### Pages

| Route | Page |
|---|---|
| `/product-lines` | **Overview**: title, number of companies, number of procurements (open / total); search box (title); filter active / archived. Link in the header ("Produktbereiche", next to "Lieferantenverzeichnis") |
| `/product-lines/new` | Create (title, description) |
| `/product-lines/<id>` | **Detail**: title, description, linked companies (link to the company page) and linked procurements (reference no., title, award state, link to step 3) |
| `/product-lines/<id>/edit` | Edit title and description, archive / reactivate, delete (POST, with confirmation and link counts) |
| Step 1 | Multi-select "Produktbereiche" (active product lines plus any already linked archived ones) |
| `/companies/<id>/edit`, `/companies/new` | Same multi-select |
| `/` list, `/companies` | Filter `product_line=<id>|none` (default all); unknown values fall back to the default. Product lines shown on the company and procurement detail / step headings where it fits |

### Code (13a)

- `app/models.py`: `ProductLine`, the two association tables. Migration by hand where needed (check constraints none; FKs with the naming convention, `render_as_batch`).
- `app/services/product_lines.py`: `normalise_title()`, `title_error()`, `save_product_line()`, `set_active()`, `delete_product_line()`, `link_counts()`, `list_query()`, `resolve_ids()` (validates that the IDs exist and are active, or are already linked). Validation errors as `ValidationFailed`, so the API can reuse them.
- `save_procurement()` / `save_company()` take an optional `product_line_ids`; `procurements.ListFilters` and `companies.list_query()` get `product_line` (`None` = all, `"none"`, or an ID).
- `app/routes/product_lines.py` (blueprint `product_lines`, prefix `/product-lines`); templates `product_lines/index.html`, `detail.html`, `edit.html`. Protected by the global login hook.
- `flask seed`: a few sample product lines, linked to some companies and procurements.
- All new texts translated (de/en), colours only via `--app-*` tokens.

### 13a as built (2026-12-30)

Migration `04351aa9097f`. The multi-select is a list of checkboxes (`ProductLinesField`); with no product lines yet it shows a link to create one. The list filter select is only shown once a product line exists. `save_procurement()` / `save_company()` take `product_line_ids` (None = unchanged, so the current API keeps working). The product line overview links its counts to the filtered lists. `flask seed` adds four sample product lines.

### 13b: API and MCP

- Endpoints: `GET/POST /api/v1/product-lines`, `GET/PATCH/DELETE /api/v1/product-lines/<id>` (delete 204, removes the links); `product_lines` (id and title) in the procurement and company JSON; `product_line_ids` writable on procurement and company create/update (replaces the whole set); list filter `product_line=<id>|none` (unknown → 400, like the other API filters). `openapi.json` updated.
- MCP tools: `list_product_lines`, `get_product_line`, `create_product_line`, `update_product_line` (no delete tool), plus `product_line_ids` on the procurement and company tools and the filter on the list tools.

### 13b as built (2026-12-30)

`app/api/product_lines.py` holds the product line routes. `product_lines` (id, title, is_active, url) is in every procurement and company JSON; the product line detail adds `companies` and `procurements`, the list `company_count`, `procurement_count`, `open_procurement_count`. `product_line_ids` on PATCH is optional (left out = unchanged); on POST it defaults to []. Unknown or newly picked archived IDs → 422 with `fields.product_line_ids`. Tests in `tests/test_api_product_lines.py` (API and MCP).

### Tests

Unique title (case-insensitive); archive hides from the selects but keeps links; delete removes the links but not companies or procurements; deleting a company / procurement removes only its links; multi-select saves and replaces links, rejects unknown and newly picked archived IDs; filters (an ID, "none", all) on both lists; overview counts; detail lists; i18n test stays green. 13b: API CRUD, validation errors, filter 400, spec covers the routes, MCP tools against the app.

## Milestone 14: lots (Lose)

Goal: a procurement can be split into several lots (Lose). Each lot has its own cost estimate, the suppliers asked for it, their offers, the price comparison and its own award. A procurement without lots works and looks exactly as before: internally it has one lot.

### Decisions (2026-12-31)

| Topic | Decision |
|---|---|
| Lots table | New table `Lot`. **Every procurement has at least one lot**; a procurement created without the checkmark has exactly one |
| Several lots | `Procurement.has_lots` (bool) is **stored**. Step 1 has a checkmark "Mehrere Lose" and, when ticked, the number of lots. Without it the lot is hidden everywhere in the web UI |
| Suppliers | **Per procurement, as today** (one contact snapshot per company and procurement). A link table `supplier_lot` records **which lots each supplier is asked for** (variant b). Without lots every supplier is linked to the one lot automatically |
| Offers | Per **supplier and lot**: `Offer.lot_id`, unique (supplier_id, lot_id). Only for a lot the supplier is asked for. Removing a supplier from a lot deletes its offer for that lot |
| Lot fields | Number (1, 2, … per procurement), title, optional description, **own net cost estimate**. The procurement's estimate is the **sum of its lots** (derived, not stored). The VAT rate stays per procurement |
| Comparison | Per lot, with the lot's estimate; `comparison.py` stays unchanged (it already compares one set of offers against one estimate) |
| Changing the number | Lots can be added and removed after creation. Deleting a lot that has suppliers, offers or an award needs a confirmation (it deletes the offers of that lot). Later lots are renumbered so the numbers stay consecutive |
| Switching back | Unticking "Mehrere Lose" is only possible once a single lot is left |
| Award | **Per lot**: `Lot.awarded_supplier_id`, `awarded_at`, `award_reason`. Same rules as now, per lot: only a supplier asked for this lot with a received offer for it; reason required when not the lowest or unusually low. The award fields move from `Procurement` to `Lot` |
| Award state of a procurement | Derived: **open** (no lot awarded), **partially awarded** (some), **awarded** (all lots). List filter `award=open|partial|awarded|all`; the default `open` means "not fully awarded" (includes partially awarded) so the list still shows what needs work |
| Supplier directory | **Each won lot counts as one award**; the awarded value is the sum of the won lots' offers |
| Fewer than three suppliers | The hint is per lot |
| PDF | **One document** for the whole procurement with a section per lot (estimate, suppliers asked, offers and comparison, award and reason). Can be exported once **all** lots are awarded. Without lots it looks as today |
| API | **Per lot only**: offers, comparison and award move under `/procurements/<id>/lots/<lot_id>/...`; the old procurement-level offer, comparison and award endpoints are removed (no compatibility layer; the middleware does not exist yet). The procurement JSON has `has_lots` and `lots` |
| Existing data | Only test data. The migration still keeps it: every procurement gets lot 1 with its estimate and award, every supplier is linked to it, offers get its `lot_id` |
| Product lines | Stay per procurement (not per lot) |

### Data model

```
Procurement  + has_lots (bool, default false)
             - cost_estimate_cents, awarded_supplier_id, awarded_at, award_reason   (moved to Lot)

Lot          id, procurement_id → Procurement (ON DELETE CASCADE, index),
             number (int ≥ 1), title (default ''), description (default ''),
             cost_estimate_cents (net, ≥ 0),
             awarded_supplier_id → Supplier (NULL, ON DELETE SET NULL), awarded_at (date), award_reason,
             created_at, updated_at
             unique(procurement_id, number)

supplier_lot supplier_id → Supplier (CASCADE), lot_id → Lot (CASCADE), primary key (supplier_id, lot_id)

Offer        + lot_id → Lot (ON DELETE CASCADE)
             unique(supplier_id) → unique(supplier_id, lot_id)
```

`Lot.awarded_supplier_id` must belong to the same procurement and be linked to the lot; the services check it (as now). `Procurement.lots` is ordered by number. With `has_lots = false` there is exactly one lot; the services keep that true.

### Pages (14a)

| Page | Change |
|---|---|
| Step 1 | Checkmark "Mehrere Lose"; without it the estimate field as today (it is lot 1's estimate). With it a table of lots (number, title, estimate, description), "Add lot", and remove per lot (confirmation if it has offers or an award). The total estimate is shown |
| Step 2 | Per supplier, checkboxes for the lots it is asked for (only with lots; new suppliers are ticked for all lots by default). The list shows the lots per supplier |
| Step 3 | With lots: a lot switcher (Los 1, Los 2, …, each with its award state) and the current page per lot: comparison, offers table and award of that lot (`/procurements/<id>/offers?lot=<n>` or `/procurements/<id>/lots/<n>/offers`). Without lots exactly as today |
| `/` list | Estimate = sum of lots; offers and best price per procurement only without lots, otherwise "n lots"; award column: winner, "partially awarded (2 of 3)" or "n lots awarded" |
| Supplier directory | Counts won lots; the detail page lists won lots ("VG.2026.114 – Los 2") |

### Code (14a)

- `app/models.py`: `Lot`, `supplier_lot`, changed `Procurement`, `Supplier.lots`, `Offer.lot`.
- `app/services/procurements.py`: lot functions (`add_lot`, `update_lots`, `delete_lot`, `set_has_lots`), `save_offers(lot, ...)`, `set_award(lot, ...)` / `remove_award(lot)`, `compare_lot()`, `award_state()`; the list query with the derived estimate and award state. `app/services/suppliers.py`: `set_supplier_lots()`. `app/services/companies.py`: won counts per lot.
- Routes and templates for steps 1–3, the list and the directory; all new texts translated.
- Migration by hand (data copy as above; FKs off while migrating, as usual).
- `flask seed`: one sample procurement with three lots.

### 14a as built (2026-12-31)

Migration `c4e1a7d2b9f3`. A `before_flush` hook (`app/services/lots.py`) fills in what callers leave out: a new procurement without lots gets lot 1, a new supplier without lots is asked for all lots, a new offer without a lot gets the one lot. For procurements without lots, `Procurement.cost_estimate_cents` (sum, settable), `awarded_supplier` / `awarded_supplier_id` / `awarded_at` / `award_reason` and `Supplier.offer` are convenience properties for the one lot (they raise or return None with several lots). Step 3 uses `?lot=<number>`. On step 1 a lot is deleted with a button (`formaction`) that posts to `/procurements/<id>/lots/<lot_id>/delete`; "Save and add lot" saves and appends one. Until 14c the API's offer, comparison and award endpoints answer 409 `has_lots` for procurements with lots. `flask seed` adds `{prefix}106` with three lots.

### 14b: PDF

`pdf/documentation.html` with a section per lot; export only when every lot is awarded.

As built (2026-12-31): `render_documentation_html()` builds one `LotSection` (lot, comparison, awarded row) per lot. With lots the general part shows the total estimate and each lot's winner, the supplier list a column with the lot numbers, and each lot its own heading with estimate, comparison and award (the legend once, after the last lot). Without lots the document reads as before. Step 3 explains that the PDF needs every lot awarded.

### 14c: API and MCP

- Procurement JSON: `has_lots`, `estimate_net_cents` (sum), `award_state`, `lots` (id, number, title, estimate, award). POST/PATCH procurement: `has_lots` and, for one lot, `estimate_net_cents` as now.
- `GET/POST /procurements/<id>/lots`, `GET/PATCH/DELETE /procurements/<id>/lots/<lot_id>`, `GET .../lots/<lot_id>/comparison`, `PUT .../lots/<lot_id>/offers/<supplier_id>`, `PUT/DELETE .../lots/<lot_id>/award`. Suppliers get `lot_ids` (POST/PATCH). The procurement-level offers, comparison and award endpoints are removed. List filter `award=partial`.
- MCP: `get_comparison`, `record_offer`, `set_award`, `remove_award` take `lot_id`; new `add_lot`, `update_lot` (no delete); `add_supplier` / `update_supplier` take `lot_ids`; instructions explain lots.

As built (2026-12-31): `app/api/lots.py` holds the lot routes; the old procurement-level offers, comparison and award routes are gone (no compatibility layer, only test data exists). The procurement JSON has `has_lots`, `award_state` (open/partial/awarded), `lot_count`, `lots_awarded` and `lots` (references in the list, full lots with award and per-lot offers in the detail); the procurement-level `award` key is removed. Suppliers carry `lot_ids`, `awarded_lot_ids` and `offers` (one per lot). `estimate_net_cents` on POST/PATCH is 422 with lots; `lot_count` (default 2) only when creating with lots or switching them on. Supplier PATCH with `lot_ids` returns `awards_removed_lot_ids`. An offer PUT for a supplier not asked for the lot is 422. The documentation PDF is 409 until every lot is awarded. MCP: `lot_id` is optional on the per-lot tools; without it the server uses the procurement's only lot and otherwise fails listing the lot IDs. Tests in `tests/test_api_lots.py`.

### Tests

Migration (one lot per procurement, offers and award moved); single-lot procurement behaves as before (existing tests adapted); several lots: add, remove with renumbering, untick only with one lot; supplier–lot links and offers only for linked lots; removing a link deletes the offer and clears the lot's award; award per lot with reason; award state and list filter; directory counts per lot; PDF sections; API and MCP per lot.

## Later

- Maybe a separate step 4 for the award (step 3 is now "Offers and award"; raised 2026-12-31)

- Weighted award criteria
