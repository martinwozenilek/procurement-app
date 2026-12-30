from datetime import UTC, date, datetime
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import Column, CheckConstraint, ForeignKey, Numeric, String, Table, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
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
    id: Mapped[int] = mapped_column(primary_key=True)
    reference_no: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    cost_estimate_cents: Mapped[int] = mapped_column(default=0)  # net
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("19.00"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    # The award is an explicit choice on step 3; the cheapest offer is only a suggestion.
    awarded_supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("supplier.id", ondelete="SET NULL", use_alter=True), index=True
    )
    awarded_at: Mapped[date | None] = mapped_column()
    # Required when the award does not go to the lowest offer or goes to an unusually low one.
    award_reason: Mapped[str] = mapped_column(Text, default="", server_default="")

    created_by: Mapped[User | None] = relationship()
    # post_update breaks the procurement <-> supplier cycle when flushing.
    awarded_supplier: Mapped["Supplier | None"] = relationship(
        foreign_keys=[awarded_supplier_id], post_update=True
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
        CheckConstraint("cost_estimate_cents >= 0", name="cost_estimate_non_negative"),
        CheckConstraint("vat_rate >= 0", name="vat_rate_non_negative"),
    )

    def __repr__(self) -> str:
        return f"<Procurement {self.reference_no}>"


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
    offer: Mapped["Offer | None"] = relationship(
        back_populates="supplier",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    __table_args__ = (
        UniqueConstraint("procurement_id", "name"),
        UniqueConstraint("procurement_id", "company_id"),
    )

    @property
    def is_awarded(self) -> bool:
        return self.procurement is not None and self.procurement.awarded_supplier_id == self.id

    def __repr__(self) -> str:
        return f"<Supplier {self.name}>"


class Offer(db.Model):
    """A supplier without an Offer row is *pending*."""

    STATUS_RECEIVED = "received"
    STATUS_NO_OFFER = "no_offer"

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("supplier.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(16))
    price_cents: Mapped[int | None] = mapped_column()  # net, NULL if no_offer
    received_at: Mapped[date | None] = mapped_column()
    notes: Mapped[str] = mapped_column(Text, default="")

    supplier: Mapped[Supplier] = relationship(back_populates="offer")

    __table_args__ = (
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
