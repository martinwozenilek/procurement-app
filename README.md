# Procurement App

A small Flask web app for documenting procurements (Vergaben) in the German public sector:
from the supplier list through the offer comparison to the award and a signed procurement
documentation (Vergabevermerk) as a PDF.

- [Part 1: What the app does](#part-1-what-the-app-does): purpose, workflow, rules
- [Part 2: Installation and operation](#part-2-installation-and-operation): setup, configuration, running on a server

Scope and design decisions are in [PLAN.md](PLAN.md); notes for working on the code are in
[CLAUDE.md](CLAUDE.md).

## Part 1: What the app does

### Purpose

Public authorities have to document how they chose a supplier. For the
**Verhandlungsvergabe ohne Teilnahmewettbewerb** (§ 12 Abs. 2 UVgO) that means: ask several
suppliers for an offer (in principle at least three), compare the offers, award the contract
and record the reasons. The app guides through these steps, does the comparison and produces
the documentation, so that it no longer lives in spreadsheets and Word templates.

The procedure type is fixed. Direct awards (Direktauftrag) need no offer comparison and are not
handled; weighted award criteria and other procedure types are out of scope.

### Workflow: three steps per procurement

A step bar (1 General → 2 Suppliers → 3 Offers) is shown on every procurement page.

1. **General.** Reference number, title, description, net cost estimate and VAT rate. The
   reference number has a configurable prefix, by default `VG.<year>.<ID>` (e.g. `VG.2026.114S`);
   the new form is pre-filled with the prefix for the current year, so only the ID has to be typed.
   With **"Split into lots"** (Lose) the procurement gets several lots, each with its own title,
   description and net estimate; the procurement's estimate is their sum. Lots can be added and
   removed (the rest are renumbered); without the checkmark there is exactly one, hidden lot.
2. **Suppliers.** Who is asked for an offer: picked from the supplier directory or typed in
   (name, address, contact person, email, phone). A hint appears when fewer than three
   suppliers are asked. "Save and continue" adds the typed supplier and opens step 3.
   With lots, each supplier is ticked for the lots it is asked for (by default all).
3. **Offers and award.** With lots, step 3 has a tab per lot and everything below is per lot.
   For each supplier the status is *pending*, *received* (with net price,
   date and notes) or *no offer submitted*. One table shows all offers side by side:

   | Rank | Supplier | Status | Net | Gross | Δ to estimate (€ / %) | Δ to best (%) | Flags |
   |---|---|---|---|---|---|---|---|

   - Received offers are ranked by net price; tied lowest prices are all marked as best (★).
   - Δ to estimate is coloured green (at or below the estimate), yellow (up to 10 % above) or red.
   - A summary shows the estimate (net/gross), the best offer, the savings against the estimate
     and how many offers are received / declined / pending.

   Below the table the user makes the **award**: the lowest offer is pre-selected as a
   suggestion, but the choice is explicit. "Save award" records the winner and the award date;
   next to it, **Documentation (PDF)** exports the procurement documentation. With lots each lot
   gets its own award (and its own supplier); the PDF needs every lot awarded.

### Rules the app applies

- **All amounts are net.** Gross prices are calculated from the procurement's VAT rate and never stored.
- **"Unusually low" warning** (§ 60 VgV, § 44 UVgO): an offer is flagged when it is at least
  20 % below the next higher offer (only with two or more offers) or at least 20 % below the cost
  estimate. The flag is a warning to check the offer, not an exclusion. Thresholds are configurable.
- **Award reason.** A reason is required when the award does not go to the lowest offer or goes
  to an unusually low one (e.g. "the lowest offer was excluded after clarification"). Otherwise it is optional.
- **Only received offers can win.** If the winning offer is later set to *pending* or
  *no offer*, or the supplier is removed, the award is cleared.

### Procurement documentation (PDF)

After the award (with lots: of every lot), step 3 offers one PDF with the letterhead (`ORGANISATION_NAME`), the general
data and the procedure type, every supplier that was asked, the offers and the price comparison,
the award with its reason, and fields for place, date and signature ("im Auftrag" and the name
of the user who exports it). With lots the PDF has a section per lot with its estimate,
comparison and award. The PDF is generated on each download and not stored.

### Procurement list and supplier directory

- **Procurement list** (start page): reference number, title, estimate, number of suppliers and
  offers, best price and award. Filters apply immediately: open (default) / partly awarded (lots) / awarded / all,
  offer state (none received yet, some received with others pending) and "only mine".
- **Supplier directory** (`/companies`): every supplier entered once can be picked again in later
  procurements. The overview shows awards won, the awarded net value and the last award; each
  supplier's page lists the procurements it won and took part in. Suppliers can be added, edited,
  archived (no longer offered on step 2) or deleted if they were never used.
- A procurement keeps a **snapshot** of the supplier's details as they were at the time, so the
  documentation stays correct when the directory entry changes later. Editing a supplier on step 2
  only updates the directory when the user explicitly asks for it.

### Users and interface

- Login with username and password; users are created by an admin on the command line
  (no self-registration). Every page except the login requires a login. There is no audit trail.
- German and English interface, chosen per user (and on the login page); numbers and amounts are
  formatted for the chosen language (`12.345,67 €` / `€12,345.67`).
- Light and dark mode, or follow the operating system.

## Part 2: Installation and operation

### Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/)
- Pango (for the PDF export with WeasyPrint; usually installed with any desktop, e.g. the `pango` package)

### Development

```bash
uv sync                                     # install dependencies into .venv
uv run pybabel compile -d app/translations  # compile the German translations
uv run flask db upgrade                     # create/migrate instance/procurement.db
uv run flask user create anna               # create a login user (asks for the password)
uv run flask seed --user anna               # optional: sample procurements
uv run flask run --debug                    # http://127.0.0.1:5000
```

Add `--host 0.0.0.0` to `flask run` to reach the dev server from other machines.

There is no self-registration. Manage users with:

```bash
uv run flask user create NAME [--display-name "Anna Admin"] [--language de|en]
uv run flask user list
uv run flask user set-password NAME
```

#### Tests

```bash
uv run pytest
uv run pytest tests/test_comparison.py     # the comparison rules
```

#### Translations

Every user-visible text is marked with `_()` (or `_l()` in forms). After adding or changing texts:

```bash
uv run pybabel extract -F babel.cfg -k _l -o messages.pot . && uv run pybabel update -i messages.pot -d app/translations
# translate the new entries in app/translations/de/LC_MESSAGES/messages.po, then:
uv run pybabel compile -d app/translations
```

`tests/test_i18n.py` fails if a marked text is missing from the catalog or untranslated.

### Configuration

Defaults are in `default_config.py`. Override them in `instance/config.py` (not in git; start from `instance/config.py.dist`), which is loaded
after `default_config.py`:

| Setting | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | dev value | **Must be set for production.** Signs sessions and CSRF tokens. gunicorn refuses to start with the default |
| `SQLALCHEMY_DATABASE_URI` | `sqlite:///procurement.db` | Relative SQLite paths are inside `instance/`. Can also come from `DATABASE_URL` |
| `DEFAULT_VAT_RATE` | `19.00` | VAT rate for new procurements |
| `REFERENCE_PREFIX` | `VG.{year}.` | Part of the reference number before the ID. `{year}` stands for a four-digit year, e.g. `ITV-{year}/` gives `ITV-2026/114S`. A plain value like `VG` means `VG.{year}.`. New procurements are pre-filled with the prefix for the current year. The ID is letters and digits, with hyphens inside |
| `MIN_SUPPLIERS` | `3` | Steps 2 and 3 show a hint when fewer suppliers were asked (§ 12 Abs. 2 UVgO). Only a hint |
| `ORGANISATION_NAME` | empty | Letterhead of the documentation PDF, e.g. `"Landkreis Muster – Schul-IT"`. Empty: no letterhead line |
| `UNUSUALLY_LOW_VS_NEXT_PCT` | `20` | Flag an offer that is at least this many % below the next higher offer |
| `UNUSUALLY_LOW_VS_ESTIMATE_PCT` | `20` | Flag an offer that is at least this many % below the cost estimate |
| `DELTA_GREEN_MAX_PCT` / `DELTA_YELLOW_MAX_PCT` | `0` / `10` | Colours for "Δ to estimate": green up to, yellow up to, red above |

### Run on a server

The app runs with gunicorn (2 workers × 4 threads, settings in `gunicorn.conf.py`) as a systemd
**user** service of the account that owns the checkout. Lingering is enabled for that account,
so the service starts at boot without anyone logged in.

1. **Instance config** (once): copy the example file, then set `SECRET_KEY` and `ORGANISATION_NAME`:

   ```bash
   cp instance/config.py.dist instance/config.py
   chmod 600 instance/config.py
   python3 -c 'import secrets; print(secrets.token_hex(32))'   # paste as SECRET_KEY
   ```

2. **Dependencies, database, translations**:

   ```bash
   ./deploy/update.sh
   ```

3. **Install and start the service**:

   ```bash
   mkdir -p ~/.config/systemd/user
   ln -sf "$PWD/deploy/procurement-app.service" ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now procurement-app
   ```

4. Open `http://<server>:8000`. The port is set by `PROCUREMENT_BIND` in the unit file.

Useful commands:

```bash
systemctl --user status procurement-app
journalctl --user -u procurement-app -f       # access and error log
systemctl --user restart procurement-app
```

The app speaks plain HTTP. That is fine on the trusted internal network. If it is ever reachable
from elsewhere, put a reverse proxy with TLS (nginx, Caddy) in front and set
`SESSION_COOKIE_SECURE = True` in `instance/config.py`.

#### Updating

```bash
git pull
./deploy/update.sh    # uv sync, database backup, migrations, translations, restart
```

#### Backups

`deploy/update.sh` copies the database to `instance/backups/` before every migration. To make a
backup by hand while the app is running (safe with SQLite's WAL mode):

```bash
uv run python -c "import sqlite3; sqlite3.connect('instance/procurement.db').backup(sqlite3.connect('backup.db'))"
```

To restore: `systemctl --user stop procurement-app`, copy the backup to
`instance/procurement.db`, delete any `procurement.db-wal` / `procurement.db-shm` next to it,
then start the service again.

### JSON API

The app has a JSON API under `/api/v1`, on the same port as the web pages, so it is reachable from the whole internal network. It is the base for a later MCP server. Calls need an API token; the web login does not work for the API.

```bash
uv run flask token create anna --name "MCP server"   # prints the token once; store it
uv run flask token list [--user anna]
uv run flask token revoke <prefix>
curl -H "Authorization: Bearer pa_..." http://server:8000/api/v1/procurements?award=open
```

Write calls send JSON and follow the same rules as the web pages (reference number format, unique names, award reason, the award is cleared when the winner's offer changes, companies with suppliers can't be deleted):

```bash
H="Authorization: Bearer pa_..."
curl -s -H "$H" -H "Content-Type: application/json" -d '{"reference_no":"VG.2026.115","title":"Beamer"}' http://server:8000/api/v1/procurements
curl -s -H "$H" -H "Content-Type: application/json" -d '{"company_id":3}' http://server:8000/api/v1/procurements/7/suppliers
curl -s -H "$H" http://server:8000/api/v1/procurements/7/lots     # lot IDs (one lot without lots)
curl -s -H "$H" -H "Content-Type: application/json" -X PUT -d '{"status":"received","price_net_cents":123400}' http://server:8000/api/v1/procurements/7/lots/9/offers/12
curl -s -H "$H" -H "Content-Type: application/json" -X PUT -d '{"supplier_id":12,"reason":"..."}' http://server:8000/api/v1/procurements/7/lots/9/award
```

Invalid input gives `422` with a message per field, a clash with the current state `409`. A token acts as its user (`mine=1`, the PDF signature, the PDF language). All endpoints and their fields are described in `/api/v1/openapi.json` (no token needed). Reading: `/me`, `/config`, `/procurements` (filters `award`, `offers`, `mine`, `q`, paging with `limit`/`offset`), `/procurements/<id>`, `/procurements/<id>/lots`, `/procurements/<id>/lots/<lot_id>/comparison`, `/procurements/<id>/documentation.pdf`, `/companies`, `/companies/<id>`. Writing: create, change and delete procurements, suppliers and companies, create, change and delete lots (`has_lots`, `lot_count` on the procurement; `lot_ids` on suppliers), and per lot `PUT` one offer and `PUT`/`DELETE` the award. Every procurement has at least one lot, so offers and awards always go through `/lots/<lot_id>/`. Money is in integer cents (net unless the field says gross).

The API runs over plain HTTP for now, so tokens travel unencrypted on the internal network; a TLS reverse proxy is planned.

### MCP server

`mcp-server/` is an MCP server (package `procurement-mcp`) that gives AI assistants tools over the JSON API: read procurements, comparisons and the directory, and create procurements, add suppliers, record offers and make the award, per lot where a procurement has several (no deletes). Each user runs it on their own machine with their own API token; see `mcp-server/README.md` for the client configuration.

## License

Licensed under the [European Union Public Licence v. 1.2](LICENSE) (EUPL-1.2).
