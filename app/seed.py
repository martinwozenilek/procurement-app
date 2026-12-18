"""Sample data for `flask seed`. Companies and addresses are made up."""

from datetime import date
from decimal import Decimal

# (reference_no, title, description, estimate €, VAT %, [(supplier, status, price €, received_at, notes)])
# status: "received", "no_offer" or None (pending)
SAMPLES = [
    (
        "V-2026-101",
        "Büromöbel für das Bürgerbüro",
        "Schreibtische, Bürostühle und Rollcontainer für 12 Arbeitsplätze.",
        "48000", "19",
        [
            ("Holzwerk Brandt GmbH", "received", "45200", date(2026, 12, 2), ""),
            ("Office Concept Nord KG", "received", "46900", date(2026, 12, 3), "inkl. Montage"),
            ("Möbelhaus Sommer & Söhne", "received", "34800", date(2026, 12, 4), "Preis bitte aufklären"),
            ("Raumwerk Design AG", "no_offer", None, date(2026, 12, 1), "Lieferzeit nicht einhaltbar"),
            ("Tischlerei Petersen", None, None, None, ""),
        ],
    ),
    (
        "V-2026-102",
        "Wartung der Netzwerkkomponenten 2027",
        "Jahreswartungsvertrag für Switches, Router und WLAN-Access-Points.",
        "25000", "19",
        [
            ("Netzwerk Service Mitte GmbH", "received", "23750", date(2026, 11, 28), ""),
            ("DataLine Systems GmbH", "received", "23750", date(2026, 11, 30), ""),
            ("Kabel & Co. IT-Dienste", "received", "27400", date(2026, 12, 1), ""),
            ("FiberTech Solutions", "received", "29100", date(2026, 12, 2), ""),
        ],
    ),
    (
        "V-2026-103",
        "Schulbücher Grundschule am Park",
        "Klassensätze für das Schuljahr 2027/28.",
        "12000", "7",
        [
            ("Lernmittel Versand GmbH", None, None, None, ""),
            ("Buchhandlung am Markt", None, None, None, ""),
            ("Schulbuchzentrum Süd", None, None, None, ""),
        ],
    ),
    (
        "V-2026-104",
        "Unterhaltsreinigung Sporthalle",
        "Ohne Kostenschätzung: Δ-Prozentwerte werden nicht berechnet.",
        "0", "19",
        [
            ("Glanzwerk Gebäudeservice", "received", "18400", date(2026, 12, 5), ""),
            ("Sauber & Partner", "received", "21000", date(2026, 12, 6), ""),
        ],
    ),
]


def _slug(name: str) -> str:
    return "".join(c for c in name.lower() if c.isascii() and c.isalnum())[:20]


def _cents(euros: str) -> int:
    return int(Decimal(euros) * 100)


def seed(session, created_by_id: int | None = None) -> tuple[list[str], list[str]]:
    """Add the sample procurements that don't exist yet. Returns (created, skipped) reference numbers."""
    from sqlalchemy import select

    from .models import Offer, Procurement, Supplier

    created, skipped = [], []
    for ref, title, description, estimate, vat, suppliers in SAMPLES:
        if session.scalar(select(Procurement.id).where(Procurement.reference_no == ref)):
            skipped.append(ref)
            continue
        p = Procurement(
            reference_no=ref,
            title=title,
            description=description,
            cost_estimate_cents=_cents(estimate),
            vat_rate=Decimal(vat),
            created_by_id=created_by_id,
        )
        for name, status, price, received_at, notes in suppliers:
            s = Supplier(procurement=p, name=name, email=f"vergabe@{_slug(name)}.example")
            if status:
                s.offer = Offer(
                    status=status,
                    price_cents=_cents(price) if price else None,
                    received_at=received_at,
                    notes=notes,
                )
            p.suppliers.append(s)
        session.add(p)
        created.append(ref)
    session.commit()
    return created, skipped
