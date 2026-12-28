from datetime import date
from decimal import Decimal

from flask import current_app

from flask_babel import lazy_gettext as _l
from flask_wtf import FlaskForm
from sqlalchemy import func, select
from wtforms import (
    BooleanField,
    DateField,
    Field,
    FieldList,
    Form,
    FormField,
    IntegerField,
    PasswordField,
    RadioField,
    SelectField,
    StringField,
    TextAreaField,
)
from wtforms.fields.choices import SelectChoice
from wtforms.validators import (
    DataRequired,
    InputRequired,
    Length,
    NumberRange,
    Optional,
    Regexp,
    ValidationError,
)
from wtforms.widgets import HiddenInput, TextInput

from .extensions import db
from .i18n import format_decimal_input, parse_decimal_input
from .services import reference
from .models import Company, Procurement, Supplier
from .services.directory import normalise_name


class LocaleDecimalField(Field):
    """A text input for a decimal number in the user's locale ("19,5" in de, "19.5" in en)."""

    widget = TextInput()

    def __init__(self, label=None, validators=None, places: int = 2, keep_zeros: bool = False, **kwargs):
        render_kw = {"inputmode": "decimal", **kwargs.pop("render_kw", {})}
        super().__init__(label, validators, render_kw=render_kw, **kwargs)
        self.places = places
        self.keep_zeros = keep_zeros

    def _value(self) -> str:
        if self.raw_data:  # show what the user typed when the form is re-displayed
            return self.raw_data[0]
        if self.data is None:
            return ""
        return format_decimal_input(self.data, self.places, self.keep_zeros)

    def process_formdata(self, valuelist):
        self.data = None
        if valuelist and valuelist[0].strip():
            self.data = parse_decimal_input(valuelist[0], self.places)  # ValueError → field error


class MoneyField(LocaleDecimalField):
    """Money in the user's locale; `data` is integer cents."""

    def __init__(self, label=None, validators=None, **kwargs):
        super().__init__(label, validators, places=2, keep_zeros=True, **kwargs)

    def _value(self) -> str:
        if self.raw_data:
            return self.raw_data[0]
        if self.data is None:
            return ""
        return format_decimal_input(Decimal(self.data) / 100, 2)

    def process_formdata(self, valuelist):
        super().process_formdata(valuelist)
        if self.data is not None:
            self.data = int(self.data * 100)


class LoginForm(FlaskForm):
    username = StringField(_l("Username"), validators=[DataRequired()])
    password = PasswordField(_l("Password"), validators=[DataRequired()])


MAX_MONEY_CENTS = 999_999_999_999  # 9.999.999.999,99 €


def reference_format_hint() -> tuple[str, str]:
    """(format, example) for the configured REFERENCE_PREFIX, e.g. ("VG.Jahr.ID", "VG.2026.114S")."""
    template = current_app.config["REFERENCE_PREFIX"]
    fmt = reference.describe_format(template, {"year": str(_l("year"))}, str(_l("ID")))
    return fmt, reference.render_prefix(template, date.today().year) + "114S"


def normalise_reference_no(value: str) -> str:
    """Trim and upper-case, so "vg.2026.114s" and "VG.2026.114S" are the same number."""
    return (value or "").strip().upper()


def reference_no_template(template: str, year: int) -> str:
    """What the new procurement form is pre-filled with, e.g. "VG.2026."."""
    return reference.render_prefix(template, year)


class ProcurementForm(FlaskForm):
    reference_no = StringField(_l("Reference no."), validators=[DataRequired(), Length(max=64)])
    title = StringField(_l("Title"), validators=[DataRequired(), Length(max=255)])
    description = TextAreaField(_l("Description"), render_kw={"rows": 5})
    cost_estimate = MoneyField(
        _l("Cost estimate (net, €)"),
        validators=[
            InputRequired(),
            NumberRange(min=0, max=MAX_MONEY_CENTS, message=_l("Must not be negative.")),
        ],
    )
    vat_rate = LocaleDecimalField(
        _l("VAT rate (%)"),
        places=2,
        validators=[InputRequired(), NumberRange(min=0, max=100, message=_l("Must be between 0 and 100."))],
    )

    def __init__(self, *args, procurement: Procurement | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._procurement = procurement

    def validate_reference_no(self, field):
        field.data = normalise_reference_no(field.data)
        if not reference.reference_re(current_app.config["REFERENCE_PREFIX"]).match(field.data):
            fmt, example = reference_format_hint()
            raise ValidationError(_l("Use the format %(format)s, e.g. %(example)s.", format=fmt, example=example))
        query = select(Procurement.id).where(Procurement.reference_no == field.data)
        if self._procurement is not None:
            query = query.where(Procurement.id != self._procurement.id)
        if db.session.scalar(query) is not None:
            raise ValidationError(_l("This reference number is already in use."))


def _strip(value):
    return value.strip() if isinstance(value, str) else value


# Deliberately loose: one @, something on both sides, a dot in the domain.
_EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class _ContactFieldsForm(FlaskForm):
    """Name and contact details, shared by a procurement's supplier and a directory company."""

    name = StringField(_l("Name"), filters=[_strip], validators=[DataRequired(), Length(max=255)])
    contact_person = StringField(_l("Contact person"), filters=[_strip], validators=[Optional(), Length(max=255)])
    email = StringField(
        _l("Email"),
        filters=[_strip],
        validators=[Optional(), Length(max=255), Regexp(_EMAIL_RE, message=_l("Not a valid email address."))],
        render_kw={"type": "email"},
    )
    phone = StringField(_l("Phone"), filters=[_strip], validators=[Optional(), Length(max=64)], render_kw={"type": "tel"})
    address = TextAreaField(_l("Address"), filters=[_strip], render_kw={"rows": 3})


class SupplierForm(_ContactFieldsForm):
    # Only shown when editing: by default only this procurement's copy changes.
    update_company = BooleanField(_l("Also update the entry in the supplier directory"))

    def __init__(self, *args, procurement: Procurement, supplier: Supplier | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._procurement = procurement
        self._supplier = supplier

    def validate_name(self, field):
        # Case-insensitive, so "Müller GmbH" and "müller gmbh" are not both added by mistake.
        query = select(Supplier.id).where(
            Supplier.procurement_id == self._procurement.id,
            func.lower(Supplier.name) == field.data.lower(),
        )
        if self._supplier is not None:
            query = query.where(Supplier.id != self._supplier.id)
        if db.session.scalar(query) is not None:
            raise ValidationError(_l("This procurement already has a supplier with this name."))

    def validate_update_company(self, field):
        # Renaming the directory entry must not clash with another company.
        if not field.data or self._supplier is None:
            return
        other = db.session.scalar(
            select(Company.id).where(
                Company.name_key == normalise_name(self.name.data or ""),
                Company.id != self._supplier.company_id,
            )
        )
        if other is not None:
            raise ValidationError(_l("Another supplier in the directory already has this name."))


class DirectoryPickForm(FlaskForm):
    """Step 2: add a supplier from the directory. Choices are set by the route."""

    company_id = SelectField(_l("From the supplier directory"), coerce=int, validators=[DataRequired()])


class CompanyForm(_ContactFieldsForm):
    def __init__(self, *args, company: Company | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._company = company

    def validate_name(self, field):
        other = db.session.scalar(
            select(Company.id).where(
                Company.name_key == normalise_name(field.data),
                Company.id != (self._company.id if self._company else -1),
            )
        )
        if other is not None:
            raise ValidationError(_l("Another supplier in the directory already has this name."))


class AwardForm(FlaskForm):
    """Step 3: the award. Choices (suppliers with a received offer) are set by the route."""

    # "" means no award (yet).
    supplier_id = RadioField(_l("Award to"), validators=[Optional()], validate_choice=True)
    awarded_at = DateField(_l("Award date"), validators=[Optional()])
    # Required by the route when the chosen offer is not the lowest or is unusually low.
    reason = TextAreaField(
        _l("Reason for the award"), filters=[_strip], validators=[Length(max=5000)], render_kw={"rows": 3}
    )


class OfferRowForm(Form):
    """One supplier's row in the offers table. Plain Form: CSRF is on the parent form."""

    supplier_id = IntegerField(widget=HiddenInput())
    status = SelectField(
        _l("Status"),
        choices=[
            SelectChoice("pending", _l("Pending")),
            SelectChoice("received", _l("Received")),
            SelectChoice("no_offer", _l("No offer")),
        ],
    )
    # No Optional(): it would stop the chain before validate_price can require a price.
    price = MoneyField(_l("Net price"))
    received_at = DateField(_l("Received on"), validators=[Optional()])
    notes = StringField(_l("Notes"), filters=[_strip], validators=[Length(max=2000)])

    def validate_price(self, field):
        if self.status.data != "received":
            return  # the price is ignored for pending and "no offer"
        if field.data is None:
            raise ValidationError(_l("Enter the net price."))
        if not 0 <= field.data <= MAX_MONEY_CENTS:
            raise ValidationError(_l("Must not be negative."))


class OffersForm(FlaskForm):
    rows = FieldList(FormField(OfferRowForm))
