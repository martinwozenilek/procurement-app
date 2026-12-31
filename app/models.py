from contextlib import nullcontext
from datetime import UTC, date, datetime
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import Column, CheckConstraint, ForeignKey, Numeric, String, Table, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, object_session, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager


def _now() -> datetime:
    return datetime.now(UTC)


class User(UserMixin, db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(120), default="")
    language: Mapped[str] = mapped_column(String(2), default="de")
    # 'auto' follows the operating system's light/dark setting.
    theme: Mapped[str] = mapped_column(String(5), default="auto", server_default="auto")

    THEMES = ("auto", "light", "dark")

    __table_args__ = (
        CheckConstraint("language IN ('de', 'en')", name="language"),
        CheckConstraint("theme IN ('auto', 'light', 'dark')", name="theme"),
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:
        return f"<User {self.username}>"


# Many-to-many links to product lines. Deleting either side removes only the link.
company_product_line = Table(
    "company_product_line",
    db.metadata,
    Column("company_id", ForeignKey("company.id", ondelete="CASCADE"), primary_key=True),
    Column("product_line_id", ForeignKey("product_line.id", ondelete="CASCADE"), primary_key=True, index=True),
)

procurement_product_line = Table(
    "procurement_product_line",
    db.metadata,
    Column("procurement_id", ForeignKey("procurement.id", ondelete="CASCADE"), primary_key=True),
    Column("product_line_id", ForeignKey("product_line.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class ProductLine(db.Model):
    """A product line (Produktbereich) that companies and procurements can be assigned to.

    The two kinds of link are independent: assigning a procurement does not assign its suppliers.
    """

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    # Trimmed, whitespace collapsed, case-folded; makes the title unique regardless of case.
    title_key: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Archived product lines are no longer offered for assignment; existing links stay.
    is_active: Mapped[bool] = mapped_column(default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    companies: Mapped[list["Company"]] = relationship(
        secondary=company_product_line, back_populates="product_lines", passive_deletes=True,
        order_by="Company.name_key",
    )
    procurements: Mapped[list["Procurement"]] = relationship(
        secondary=procurement_product_line, back_populates="product_lines", passive_deletes=True,
        order_by="Procurement.reference_no",
    )

    def __repr__(self) -> str:
        return f"<ProductLine {self.title}>"


class Procurement(db.Model):
    """A procurement (Vergabe). It always has at least one `Lot`; with `has_lots` false it has exactly
    one, and the web UI hides it. Estimate, offers and award belong to the lots."""

    id: Mapped[int] = mapped_column(primary_key=True)
    reference_no: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("19.00"))
    # Several lots (Lose). False: exactly one lot, hidden in the web UI.
    has_lots: Mapped[bool] = mapped_column(default=False, server_default="0")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    created_by: Mapped[User | None] = relationship()
    lots: Mapped[list["Lot"]] = relationship(
        back_populates="procurement",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Lot.number",
    )
    suppliers: Mapped[list["Supplier"]] = relationship(
        back_populates="procurement",
        foreign_keys="Supplier.procurement_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Supplier.name",
    )
    product_lines: Mapped[list[ProductLine]] = relationship(
        secondary=procurement_product_line, back_populates="procurements", passive_deletes=True,
        order_by=ProductLine.title_key,
    )

    __table_args__ = (
        CheckConstraint("vat_rate >= 0", name="vat_rate_non_negative"),
    )

    # --- derived from the lots ---

    @property
    def cost_estimate_cents(self) -> int:
        """Net estimate: the sum of the lots' estimates."""
        return sum(lot.cost_estimate_cents or 0 for lot in self.lots)

    @cost_estimate_cents.setter
    def cost_estimate_cents(self, value: int) -> None:
        self._single_lot_for_write().cost_estimate_cents = value

    @property
    def single_lot(self) -> "Lot | None":
        """The one lot of a procurement without lots; None when it has several."""
        session = object_session(self)
        with session.no_autoflush if session is not None else nullcontext():
            if self.has_lots or len(self.lots) != 1:
                return None
            return self.lots[0]

    def _single_lot_for_write(self) -> "Lot":
        if self.has_lots or len(self.lots) > 1:
            raise ValueError("procurement has several lots: change the lot instead")
        if not self.lots:
            self.lots.append(Lot(number=1))
        return self.lots[0]

    @property
    def awarded_lot_count(self) -> int:
        return sum(1 for lot in self.lots if lot.awarded_supplier_id is not None or lot.awarded_supplier is not None)

    @property
    def award_state(self) -> str:
        """open (no lot awarded), partial (some) or awarded (all lots)."""
        done = self.awarded_lot_count
        if done == 0:
            return "open"
        return "awarded" if done == len(self.lots) else "partial"

    # Award of a procurement without lots (the one lot's award). For several lots use the lots.
    @property
    def awarded_supplier(self) -> "Supplier | None":
        lot = self.single_lot
        return lot.awarded_supplier if lot else None

    @awarded_supplier.setter
    def awarded_supplier(self, supplier: "Supplier | None") -> None:
        self._single_lot_for_write().awarded_supplier = supplier

    @property
    def awarded_supplier_id(self) -> int | None:
        lot = self.single_lot
        if lot is None:
            return None
        return lot.awarded_supplier.id if lot.awarded_supplier is not None else lot.awarded_supplier_id

    @property
    def awarded_at(self) -> date | None:
        lot = self.single_lot
        return lot.awarded_at if lot else None

    @awarded_at.setter
    def awarded_at(self, value: date | None) -> None:
        self._single_lot_for_write().awarded_at = value

    @property
    def award_reason(self) -> str:
        lot = self.single_lot
        return lot.award_reason if lot else ""

    @award_reason.setter
    def award_reason(self, value: str) -> None:
        self._single_lot_for_write().award_reason = value

    def __repr__(self) -> str:
        return f"<Procurement {self.reference_no}>"


# Which lots a supplier is asked for. Without lots every supplier is linked to the one lot.
supplier_lot = Table(
    "supplier_lot",
    db.metadata,
    Column("supplier_id", ForeignKey("supplier.id", ondelete="CASCADE"), primary_key=True),
    Column("lot_id", ForeignKey("lot.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Lot(db.Model):
    """A lot (Los) of a procurement, with its own estimate, offers and award."""

    id: Mapped[int] = mapped_column(primary_key=True)
    procurement_id: Mapped[int] = mapped_column(ForeignKey("procurement.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column()  # 1, 2, ... per procurement, kept consecutive
    title: Mapped[str] = mapped_column(String(255), default="", server_default="")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    cost_estimate_cents: Mapped[int] = mapped_column(default=0, server_default="0")  # net
    # The award is an explicit choice on step 3; the cheapest offer is only a suggestion.
    awarded_supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("supplier.id", ondelete="SET NULL", use_alter=True), index=True
    )
    awarded_at: Mapped[date | None] = mapped_column()
    # Required when the award does not go to the lowest offer or goes to an unusually low one.
    award_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    procurement: Mapped[Procurement] = relationship(back_populates="lots")
    # post_update breaks the lot <-> supplier cycle when flushing.
    awarded_supplier: Mapped["Supplier | None"] = relationship(foreign_keys=[awarded_supplier_id], post_update=True)
    suppliers: Mapped[list["Supplier"]] = relationship(
        secondary=supplier_lot, back_populates="lots", passive_deletes=True, order_by="Supplier.name",
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="lot", cascade="all, delete-orphan", passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("procurement_id", "number"),
        CheckConstraint("cost_estimate_cents >= 0", name="cost_estimate_non_negative"),
        CheckConstraint("number >= 1", name="number_positive"),
    )

    def __repr__(self) -> str:
        return f"<Lot {self.number}>"


class Company(db.Model):
    """The supplier directory: one row per company, reused across procurements.

    A procurement's `Supplier` row keeps its own copy (snapshot) of these fields, so editing
    a company later does not change the record of past procurements.
    """

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    # Lower-cased, trimmed name; makes the name unique regardless of case.
    name_key: Mapped[str] = mapped_column(String(255), unique=True)
    address: Mapped[str] = mapped_column(Text, default="")
    contact_person: Mapped[str] = mapped_column(String(255), default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(64), default="")
    # Archived companies are no longer offered on step 2.
    is_active: Mapped[bool] = mapped_column(default=True, server_default="1")
    # Reference in an external system, for a future sync middleware (via the API). Unused for now.
    external_source: Mapped[str | None] = mapped_column(String(32))
    external_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    suppliers: Mapped[list["Supplier"]] = relationship(back_populates="company")
    product_lines: Mapped[list[ProductLine]] = relationship(
        secondary=company_product_line, back_populates="companies", passive_deletes=True,
        order_by=ProductLine.title_key,
    )

    FIELDS = ("name", "address", "contact_person", "email", "phone")

    def __repr__(self) -> str:
        return f"<Company {self.name}>"


class Supplier(db.Model):
    """A company taking part in one procurement, with a snapshot of its details."""

    id: Mapped[int] = mapped_column(primary_key=True)
    procurement_id: Mapped[int] = mapped_column(
        ForeignKey("procurement.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    address: Mapped[str] = mapped_column(Text, default="")
    contact_person: Mapped[str] = mapped_column(String(255), default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(64), default="")
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="RESTRICT"), index=True)

    procurement: Mapped[Procurement] = relationship(
        back_populates="suppliers", foreign_keys=[procurement_id]
    )
    company: Mapped[Company] = relationship(back_populates="suppliers")
    lots: Mapped[list[Lot]] = relationship(
        secondary=supplier_lot, back_populates="suppliers", passive_deletes=True, order_by=Lot.number,
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="supplier",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("procurement_id", "name"),
        UniqueConstraint("procurement_id", "company_id"),
    )

    def offer_for(self, lot: "Lot | int") -> "Offer | None":
        """This supplier's offer for a lot (object or ID); None = pending."""
        for o in self.offers:
            if isinstance(lot, int):
                if o.lot_id == lot or (o.lot is not None and o.lot.id == lot):
                    return o
            elif o.lot is lot or (lot.id is not None and o.lot_id == lot.id):
                return o
        return None

    @property
    def offer(self) -> "Offer | None":
        """The offer of a procurement without lots (for the one lot)."""
        if self.procurement is None:
            return next(iter(self.offers), None)
        lot = self.procurement.single_lot
        return self.offer_for(lot) if lot is not None else None

    @offer.setter
    def offer(self, offer: "Offer | None") -> None:
        if self.procurement is not None and self.procurement.single_lot is None and self.procurement.lots:
            raise ValueError("procurement has several lots: set the offer for a lot")
        lot = self.procurement.single_lot if self.procurement is not None else None
        # Not attached yet: the before_flush hook gives the offer the procurement's one lot.
        current = self.offer_for(lot) if lot is not None else next(iter(self.offers), None)
        if current is not None and current is not offer:
            self.offers.remove(current)
        if offer is not None and offer not in self.offers:
            if lot is not None:
                offer.lot = lot
            self.offers.append(offer)

    @property
    def is_awarded(self) -> bool:
        """Won at least one lot."""
        return self.procurement is not None and any(
            lot.awarded_supplier is self or (lot.awarded_supplier_id == self.id and self.id is not None)
            for lot in self.procurement.lots
        )

    def __repr__(self) -> str:
        return f"<Supplier {self.name}>"


class Offer(db.Model):
    """A supplier without an Offer row is *pending*."""

    STATUS_RECEIVED = "received"
    STATUS_NO_OFFER = "no_offer"

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("supplier.id", ondelete="CASCADE"))
    lot_id: Mapped[int] = mapped_column(ForeignKey("lot.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    price_cents: Mapped[int | None] = mapped_column()  # net, NULL if no_offer
    received_at: Mapped[date | None] = mapped_column()
    notes: Mapped[str] = mapped_column(Text, default="")

    supplier: Mapped[Supplier] = relationship(back_populates="offers")
    lot: Mapped[Lot] = relationship(back_populates="offers")

    __table_args__ = (
        UniqueConstraint("supplier_id", "lot_id"),
        CheckConstraint(
            "(status = 'received' AND price_cents IS NOT NULL AND price_cents >= 0)"
            " OR (status = 'no_offer' AND price_cents IS NULL)",
            name="status_price",
        ),
    )

    def __repr__(self) -> str:
        return f"<Offer {self.status} {self.price_cents}>"


class ApiToken(db.Model):
    """A bearer token for the JSON API. Only a hash is stored; the token is shown once."""

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    # The first characters of the secret part, for lookup and to recognise a token in `flask token list`.
    token_prefix: Mapped[str] = mapped_column(String(16), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 hex of the full token
    created_at: Mapped[datetime] = mapped_column(default=_now)
    last_used_at: Mapped[datetime | None] = mapped_column()
    revoked_at: Mapped[datetime | None] = mapped_column()

    user: Mapped[User] = relationship()

    def __repr__(self) -> str:
        return f"<ApiToken {self.token_prefix} {self.name}>"


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    return db.session.get(User, int(user_id))
