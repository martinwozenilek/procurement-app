"""Milestone 9: the hand-written migration links existing suppliers to companies."""

import sqlite3

from flask_migrate import downgrade, upgrade

from app import create_app
from default_config import TestConfig


def test_backfill_keeps_offers_and_merges_names(tmp_path):
    path = tmp_path / "m.db"

    class Cfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"

    app = create_app(Cfg)
    with app.app_context():
        upgrade(revision="e8c80f5cd20f")
        c = sqlite3.connect(path)
        for pid, ref in ((1, "A"), (2, "B")):
            c.execute("INSERT INTO procurement (id, reference_no, title, description, cost_estimate_cents,"
                      " vat_rate, created_at, updated_at) VALUES (?, ?, 't', '', 0, 19, '2026-01-01', '2026-01-01')",
                      (pid, ref))
        for pid, name, ext in ((1, "Müller GmbH", "7"), (1, "müller gmbh", None), (2, "MÜLLER  GmbH", None)):
            sid = c.execute("INSERT INTO supplier (procurement_id, name, address, contact_person, email, phone,"
                            " external_source, external_id) VALUES (?, ?, '', '', '', '', ?, ?)",
                            (pid, name, "glpi" if ext else None, ext)).lastrowid
            c.execute("INSERT INTO offer (supplier_id, status, price_cents, notes) VALUES (?, 'received', 1, '')",
                      (sid,))
        c.commit()

        upgrade()
        assert c.execute("SELECT count(*) FROM offer").fetchone()[0] == 3
        companies = c.execute("SELECT name_key, external_id FROM company ORDER BY id").fetchall()
        # Two suppliers in procurement A differ only in case: they keep separate companies.
        assert len(companies) == 2
        assert c.execute("SELECT count(DISTINCT company_id) FROM supplier").fetchone()[0] == 2
        assert ("7",) in [(e,) for _, e in companies]

        downgrade(revision="e8c80f5cd20f")
        assert c.execute("SELECT count(*) FROM offer").fetchone()[0] == 3
        assert c.execute("SELECT external_id FROM supplier WHERE name = 'Müller GmbH'").fetchone() == ("7",)
        c.close()
