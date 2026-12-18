"""gunicorn settings. Override the address with the PROCUREMENT_BIND environment variable."""

import os

wsgi_app = "wsgi:app"
bind = os.environ.get("PROCUREMENT_BIND", "0.0.0.0:8000")
# SQLite allows one writer at a time; a few workers with threads is plenty for a small team.
workers = 2
threads = 4
timeout = 30
accesslog = "-"  # stdout -> journald under systemd
errorlog = "-"
