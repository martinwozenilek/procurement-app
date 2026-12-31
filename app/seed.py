"""Sample data for `flask seed`. Companies and addresses are made up."""

from datetime import date
from decimal import Decimal

# Reference numbers and texts contain "{prefix}", replaced with the REFERENCE_PREFIX for 2026 when seeding.
# (reference_no, title, description, estimate €, VAT %, [(supplier, status, price €, received_at, notes)])
# status: "received", "no_offer" or None (pending)
SAMPLES = [
    (
        "{prefix}101",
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
        "{prefix}102",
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
        "{prefix}103",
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
        "{prefix}104",
        "Unterhaltsreinigung Sporthalle",
        "Ohne Kostenschätzung: Δ-Prozentwerte werden nicht berechnet.",
        "0", "19",
        [
            ("Glanzwerk Gebäudeservice", "received", "18400", date(2026, 12, 5), ""),
            ("Sauber & Partner", "received", "21000", date(2026, 12, 6), ""),
        ],
    ),
    (
        "{prefix}105",
        "Netzwerkschränke Verwaltungsgebäude",
        "Drei 42-HE-Schränke inkl. Patchfelder. Lieferanten aus {prefix}102 wiederverwendet.",
        "9000", "19",
        [
            ("Netzwerk Service Mitte GmbH", "received", "8450", date(2026, 12, 10), ""),
            ("DataLine Systems GmbH", "received", "8900", date(2026, 12, 11), ""),
            ("Kabel & Co. IT-Dienste", "no_offer", None, date(2026, 12, 9), ""),
        ],
    ),
]

# A procurement with lots: (reference_no, title, description, VAT %, [(lot title, estimate €)],
# [(supplier, {lot number: (status, price €, received_at)})]). Lot 1 is awarded to the lowest offer.
LOT_SAMPLE = (
    "{prefix}106",
    "IT-Ausstattung Grundschule Nord",
    "Drei Lose: Endgeräte, Präsentationstechnik und Netzwerk.",
    "19",
    [("Notebooks", "60000"), ("Interaktive Displays", "45000"), ("WLAN-Ausleuchtung", "15000")],
    [
        ("DataLine Systems GmbH", {1: ("received", "57200", date(2026, 12, 15)), 3: ("received", "14100", date(2026, 12, 15))}),
        ("Office Concept Nord KG", {1: ("received", "59900", date(2026, 12, 16)), 2: ("received", "43800", date(2026, 12, 16))}),
        ("Netzwerk Service Mitte GmbH", {3: ("received", "13650", date(2026, 12, 17))}),
        ("Medientechnik Albers", {2: (None, None, None)}),
    ],
)

# Needed where the award does not go to the lowest offer.
AWARD_REASONS = {
    "{prefix}101": "Das niedrigste Angebot (Möbelhaus Sommer & Söhne) wurde nach Aufklärung ausgeschlossen: "
                    "Der Preis war nicht auskömmlich kalkuliert (§ 60 VgV).",
}

# reference_no -> (awarded supplier, award date). {prefix}101 deliberately skips the
# lowest (unusually low) offer, to show the warning on step 3.
AWARDS = {
    "{prefix}101": ("Holzwerk Brandt GmbH", date(2026, 12, 12)),
    "{prefix}102": ("DataLine Systems GmbH", date(2026, 12, 8)),
    "{prefix}104": ("Glanzwerk Gebäudeservice", date(2026, 12, 14)),
    "{prefix}105": ("Netzwerk Service Mitte GmbH", date(2026, 12, 18)),
}

# Product lines: (title, description, [procurement reference numbers], [company names]).
PRODUCT_LINES = [
    ("Netzwerk", "Aktive Netzwerkkomponenten, Verkabelung und Wartung.",
     ["{prefix}102", "{prefix}105"],
     ["Netzwerk Service Mitte GmbH", "DataLine Systems GmbH", "Kabel & Co. IT-Dienste", "FiberTech Solutions"]),
    ("Möbel und Ausstattung", "Büro- und Schulmöbel.",
     ["{prefix}101"], ["Holzwerk Brandt GmbH", "Office Concept Nord KG", "Tischlerei Petersen"]),
    ("Lernmittel", "", ["{prefix}103"], ["Lernmittel Versand GmbH", "Buchhandlung am Markt"]),
    ("Gebäudedienste", "Reinigung und Hausmeisterdienste.", ["{prefix}104"], ["Glanzwerk Gebäudeservice"]),
]


def _seed_lots(session, prefix: str, created: list, skipped: list, created_by_id: int | None) -> None:
    from sqlalchemy import select

    from .models import Lot, Offer, Procurement, Supplier

    ref, title, description, vat, lots, suppliers = LOT_SAMPLE
    ref = ref.format(prefix=prefix)
    if session.scalar(select(Procurement.id).where(Procurement.reference_no == ref)):
        skipped.append(ref)
        return
    p = Procurement(reference_no=ref, title=title, description=description, vat_rate=Decimal(vat),
                    has_lots=True, created_by_id=created_by_id)
    p.lots = [Lot(number=i, title=t, cost_estimate_cents=_cents(e)) for i, (t, e) in enumerate(lots, start=1)]
    by_number = {lot.number: lot for lot in p.lots}
    for name, offers in suppliers:
        s = Supplier(procurement=p, name=name, email=f"vergabe@{_slug(name)}.example",
                     lots=[by_number[n] for n in sorted(offers)])
        for n, (status, price, received_at) in offers.items():
            if status:
                s.offers.append(Offer(lot=by_number[n], status=status,
                                      price_cents=_cents(price) if price else None, received_at=received_at))
        p.suppliers.append(s)
    winner = next(s for s in p.suppliers if s.name == "DataLine Systems GmbH")
    by_number[1].awarded_supplier, by_number[1].awarded_at = winner, date(2026, 12, 20)
    session.add(p)
    created.append(ref)


def _seed_product_lines(session, prefix: str) -> None:
    """Create the sample product lines that don't exist yet and add their links (never removes any)."""
    from sqlalchemy import select

    from .models import Company, Procurement, ProductLine
    from .services.directory import normalise_name

    session.flush()  # so the hook has created the companies
    for title, description, refs, names in PRODUCT_LINES:
        key = normalise_name(title)
        pl = session.scalar(select(ProductLine).where(ProductLine.title_key == key))
        if pl is None:
            pl = ProductLine(title=title, title_key=key, description=description)
            session.add(pl)
        for ref in refs:
            p = session.scalar(select(Procurement).where(Procurement.reference_no == ref.format(prefix=prefix)))
            if p is not None and pl not in p.product_lines:
                p.product_lines.append(pl)
        for name in names:
            c = session.scalar(select(Company).where(Company.name_key == normalise_name(name)))
            if c is not None and pl not in c.product_lines:
                c.product_lines.append(pl)


def _slug(name: str) -> str:
    return "".join(c for c in name.lower() if c.isascii() and c.isalnum())[:20]


def _cents(euros: str) -> int:
    return int(Decimal(euros) * 100)


def seed(session, prefix: str, created_by_id: int | None = None) -> tuple[list[str], list[str]]:
    """Add the sample procurements that don't exist yet. Returns (created, skipped) reference numbers.

    `prefix` is the configured REFERENCE_PREFIX template; rendered for 2026, it replaces "{prefix}".

    Suppliers with the same name share one directory company (linked by the before_flush hook).
    """
    from sqlalchemy import select

    from .models import Offer, Procurement, Supplier

    created, skipped = [], []
    from .services.reference import render_prefix

    prefix = render_prefix(prefix, 2026)
    awards = {k.format(prefix=prefix): v for k, v in AWARDS.items()}
    reasons = {k.format(prefix=prefix): v for k, v in AWARD_REASONS.items()}
    for ref, title, description, estimate, vat, suppliers in SAMPLES:
        ref, description = ref.format(prefix=prefix), description.format(prefix=prefix)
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
            if awards.get(ref, (None,))[0] == name:
                p.awarded_supplier = s
                p.awarded_at = awards[ref][1]
                p.award_reason = reasons.get(ref, "")
        session.add(p)
        created.append(ref)
    _seed_lots(session, prefix, created, skipped, created_by_id)
    _seed_product_lines(session, prefix)
    session.commit()
    return created, skipped
