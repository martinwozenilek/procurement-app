# Procurement App

A small Flask web app for managing procurements (Vergaben) in the German public sector.
Each procurement goes through three steps:

1. **General**: reference no. (`VG.<year>.<ID>`), title, description, net cost estimate, VAT rate
2. **Suppliers**: who is asked for an offer, picked from the supplier directory or typed in
   (with a hint when fewer than three are asked, § 12 Abs. 2 UVgO)
3. **Offers**: enter the offers and compare them (ranking, gross prices, Δ to the estimate,
   "unusually low" warnings according to § 60 VgV / § 44 UVgO), then make the award (with a
   reason when it does not go to the lowest offer) and export the procurement documentation as a PDF

The app covers the Verhandlungsvergabe ohne Teilnahmewettbewerb (§ 12 Abs. 2 UVgO); direct
awards need no offer comparison and are not handled here.

Further pages: the procurement list (filters: open / awarded, offer state, only mine) and the
supplier directory (`/companies`: awards won per supplier, the procurements each one won).
German and English UI, light and dark mode. Scope and decisions are in [PLAN.md](PLAN.md);
notes for working on the code are in [CLAUDE.md](CLAUDE.md).

## Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/)
- Pango (for the PDF export with WeasyPrint; usually installed with any desktop, e.g. the `pango` package)

## Development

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

### Tests

```bash
uv run pytest
uv run pytest tests/test_comparison.py     # the comparison rules
```

### Translations

Every user-visible text is marked with `_()` (or `_l()` in forms). After adding or changing texts:

```bash
uv run pybabel extract -F babel.cfg -k _l -o messages.pot . && uv run pybabel update -i messages.pot -d app/translations
# translate the new entries in app/translations/de/LC_MESSAGES/messages.po, then:
uv run pybabel compile -d app/translations
```

`tests/test_i18n.py` fails if a marked text is missing from the catalog or untranslated.

## Configuration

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

## Run on a server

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

### Updating

```bash
git pull
./deploy/update.sh    # uv sync, database backup, migrations, translations, restart
```

### Backups

`deploy/update.sh` copies the database to `instance/backups/` before every migration. To make a
backup by hand while the app is running (safe with SQLite's WAL mode):

```bash
uv run python -c "import sqlite3; sqlite3.connect('instance/procurement.db').backup(sqlite3.connect('backup.db'))"
```

To restore: `systemctl --user stop procurement-app`, copy the backup to
`instance/procurement.db`, delete any `procurement.db-wal` / `procurement.db-shm` next to it,
then start the service again.

## License

Licensed under the [European Union Public Licence v. 1.2](LICENSE) (EUPL-1.2).
