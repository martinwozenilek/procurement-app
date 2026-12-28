"""flask seed"""

from sqlalchemy import select

from app.models import Offer, Procurement, Supplier
from app.seed import SAMPLES


def test_seed_creates_samples(app, db):
    result = app.test_cli_runner().invoke(args=["seed"])
    assert result.exit_code == 0, result.output
    assert db.session.query(Procurement).count() == len(SAMPLES)
    assert db.session.query(Supplier).count() == sum(len(s[5]) for s in SAMPLES)
    p = db.session.scalar(select(Procurement).where(Procurement.reference_no == "VG.2026.101"))
    assert p.cost_estimate_cents == 4_800_000
    assert {s.offer.status if s.offer else None for s in p.suppliers} == {"received", "no_offer", None}
    assert all(s.email.endswith(".example") for s in p.suppliers)


def test_seed_twice_skips_existing(app, db):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed"])
    result = runner.invoke(args=["seed"])
    assert "Skipped VG.2026.101" in result.output
    assert "Created" not in result.output
    assert db.session.query(Procurement).count() == len(SAMPLES)


def test_seed_with_user(app, db, user):
    app.test_cli_runner().invoke(args=["seed", "--user", "anna"])
    assert {p.created_by_id for p in db.session.scalars(select(Procurement))} == {user.id}


def test_seed_unknown_user(app, db):
    result = app.test_cli_runner().invoke(args=["seed", "--user", "ghost"])
    assert result.exit_code != 0
    assert db.session.query(Procurement).count() == 0


def test_seeded_pages_render(app, db, auth_client):
    app.test_cli_runner().invoke(args=["seed"])
    for p in db.session.scalars(select(Procurement)):
        for step in ("edit", "suppliers", "offers"):
            assert auth_client.get(f"/procurements/{p.id}/{step}").status_code == 200
    page = auth_client.get("/procurements/1/offers").get_data(as_text=True)
    assert "Ungewöhnlich niedrig" in page  # VG.2026.101 has a flagged offer
    assert db.session.query(Offer).filter_by(status="received").count() == 11


def test_seed_shares_companies_and_awards(app, db):
    from app.models import Company
    from app.seed import AWARDS
    from app.services.reference import render_prefix

    app.test_cli_runner().invoke(args=["seed"])
    names = {s[0] for sample in SAMPLES for s in sample[5]}
    assert db.session.query(Company).count() == len(names)  # reused across procurements
    awarded = {p.reference_no: p.awarded_supplier.name for p in db.session.scalars(select(Procurement))
               if p.awarded_supplier}
    assert awarded == {ref.format(prefix=render_prefix(app.config["REFERENCE_PREFIX"], 2026)): name for ref, (name, _) in AWARDS.items()}


def test_seed_uses_configured_prefix(app, db):
    app.config["REFERENCE_PREFIX"] = "vg"
    result = app.test_cli_runner().invoke(args=["seed"])
    assert result.exit_code == 0, result.output
    refs = set(db.session.scalars(select(Procurement.reference_no)))
    assert refs and all(r.startswith("VG.2026.") for r in refs)
    p = db.session.scalar(select(Procurement).where(Procurement.reference_no == "VG.2026.105"))
    assert "VG.2026.102" in p.description
    p = db.session.scalar(select(Procurement).where(Procurement.reference_no == "VG.2026.101"))
    assert p.awarded_supplier.name == "Holzwerk Brandt GmbH" and p.award_reason
