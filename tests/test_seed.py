"""flask seed"""

from sqlalchemy import select

from app.models import Offer, Procurement, Supplier
from app.seed import LOT_SAMPLE, SAMPLES

ALL = len(SAMPLES) + 1  # plus the sample with lots


def test_seed_creates_samples(app, db):
    result = app.test_cli_runner().invoke(args=["seed"])
    assert result.exit_code == 0, result.output
    assert db.session.query(Procurement).count() == ALL
    assert db.session.query(Supplier).count() == sum(len(s[5]) for s in SAMPLES) + len(LOT_SAMPLE[5])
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
    assert db.session.query(Procurement).count() == ALL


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
        for lot in p.lots:
            assert auth_client.get(f"/procurements/{p.id}/offers?lot={lot.number}").status_code == 200
    page = auth_client.get("/procurements/1/offers").get_data(as_text=True)
    assert "Ungewöhnlich niedrig" in page  # VG.2026.101 has a flagged offer
    received_in_lots = sum(1 for _, offers in LOT_SAMPLE[5] for status, *_ in offers.values() if status == "received")
    assert db.session.query(Offer).filter_by(status="received").count() == 11 + received_in_lots


def test_seed_shares_companies_and_awards(app, db):
    from app.models import Company
    from app.seed import AWARDS
    from app.services.reference import render_prefix

    app.test_cli_runner().invoke(args=["seed"])
    names = {s[0] for sample in SAMPLES for s in sample[5]} | {name for name, _ in LOT_SAMPLE[5]}
    assert db.session.query(Company).count() == len(names)  # reused across procurements
    awarded = {p.reference_no: p.awarded_supplier.name for p in db.session.scalars(select(Procurement))
               if p.awarded_supplier}  # procurements without lots
    with_lots = db.session.scalar(select(Procurement).where(Procurement.has_lots))
    assert [lot.number for lot in with_lots.lots] == [1, 2, 3] and with_lots.award_state == "partial"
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
