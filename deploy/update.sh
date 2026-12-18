#!/usr/bin/env bash
# Update the running app after pulling new code: install deps, back up the
# database, migrate, compile translations, restart the service.
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync --frozen

db=instance/procurement.db
if [[ -f $db ]]; then
  mkdir -p instance/backups
  backup="instance/backups/procurement-$(date +%Y%m%d-%H%M%S).db"
  # SQLite's backup API gives a consistent copy even while the app is running (WAL mode).
  uv run python -c "import sqlite3, sys; sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[2]))" "$db" "$backup"
  echo "Backed up database to $backup"
fi

uv run flask db upgrade
uv run pybabel compile -d app/translations

if systemctl --user is-enabled --quiet procurement-app 2>/dev/null; then
  systemctl --user restart procurement-app
  systemctl --user --no-pager status procurement-app | head -5
else
  echo "Service not installed; start the dev server with: uv run flask run --debug"
fi
