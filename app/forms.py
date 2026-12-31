from decimal import Decimal

from flask import current_app

from flask_babel import lazy_gettext as _l
from flask_wtf import FlaskForm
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
    SelectMultipleField,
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
from wtforms.widgets import CheckboxInput, HiddenInput, ListWidget, TextInput

from .i18n import format_decimal_input, parse_decimal_input
from .models import Company, Procurement, Supplier
from .services import procurements as procurement_service
from .services import reference
from .services.contacts import EMAIL_RE
from .services.errors import ValidationFailed
from .services.product_lines import MAX_TITLE as MAX_PRODUCT_LINE_TITLE
from .services.product_lines import title_error as product_line_title_error
from .services.procurements import MAX_LOTS, MAX_MONEY_CENTS, MAX_NOTES, MAX_REASON, normalise_reference_no
from .services.suppliers import company_name_error, supplier_name_error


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


class CheckboxListField(SelectMultipleField):
    """A list of checkboxes with integer values. Choices are set by the route."""

    widget = ListWidget(prefix_label=False)
    option_widget = CheckboxInput()

    def __init__(self, label=None, validators=None, **kwargs):
        super().__init__(label, validators, coerce=int, **kwargs)


class ProductLinesField(CheckboxListField):
    """The product lines of a company or procurement. Choices (`set_product_line_choices`): active
    product lines plus the ones already linked."""


def set_lot_choices(field: CheckboxListField, procurement: Procurement) -> None:
    field.choices = [(lot.id, lot_label(lot)) for lot in procurement.lots]


def lot_label(lot) -> str:
    """"Los 2 – Notebooks", or "Los 2" without a title."""
    label = str(_l("Lot %(number)s", number=lot.number))
    return f"{label} – {lot.title}" if lot.title else label


def set_product_line_choices(field: ProductLinesField, product_lines) -> None:
    field.choices = [
        (pl.id, pl.title if pl.is_active else f"{pl.title} ({_l('archived')})") for pl in product_lines
    ]


class ProductLineForm(FlaskForm):
    title = StringField(_l("Title"), filters=[lambda v: " ".join(v.split()) if isinstance(v, str) else v],
                        validators=[DataRequired(), Length(max=MAX_PRODUCT_LINE_TITLE)])
    description = TextAreaField(_l("Description"), render_kw={"rows": 4})

    def __init__(self, *args, product_line=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._product_line = product_line

    def validate_title(self, field):
        if msg := product_line_title_error(field.data, self._product_line.id if self._product_line else None):
            raise ValidationError(msg)


def _strip(value):
    return value.strip() if isinstance(value, str) else value


_strip_value = _strip


class LoginForm(FlaskForm):
    username = StringField(_l("Username"), validators=[DataRequired()])
    password = PasswordField(_l("Password"), validators=[DataRequired()])


def reference_format_hint() -> tuple[str, str]:
    """(format, example) for the configured REFERENCE_PREFIX, e.g. ("VG.Jahr.ID", "VG.2026.114S")."""
    return procurement_service.reference_format_hint(current_app.config["REFERENCE_PREFIX"])


def reference_no_template(template: str, year: int) -> str:
    """What the new procurement form is pre-filled with, e.g. "VG.2026."."""
    return reference.render_prefix(template, year)


def apply_service_errors(form, error: ValidationFailed, field_map: dict[str, str] | None = None) -> list:
    """Show a service's field errors on the form's fields; returns messages without a field."""
    unplaced = []
    for name, messages in error.fields.items():
        field = getattr(form, (field_map or {}).get(name, name), None)
        if field is not None and hasattr(field, "errors"):
            field.errors = list(field.errors) + [m for m in messages if m not in field.errors]
        else:
            unplaced.extend(messages)
    return unplaced


class LotRowForm(Form):
    """One lot on step 1. Plain Form: CSRF is on the parent form."""

    id = IntegerField(widget=HiddenInput(), validators=[Optional()])
    title = StringField(_l("Title"), filters=[_strip_value], validators=[Length(max=255)])
    description = TextAreaField(_l("Description"), filters=[_strip_value], render_kw={"rows": 2})
    cost_estimate = MoneyField(
        _l("Cost estimate (net, €)"),
        validators=[InputRequired(), NumberRange(min=0, max=MAX_MONEY_CENTS, message=_l("Must not be negative."))],
    )


class ProcurementForm(FlaskForm):
    reference_no = StringField(_l("Reference no."), validators=[DataRequired(), Length(max=64)])
    title = StringField(_l("Title"), validators=[DataRequired(), Length(max=255)])
    description = TextAreaField(_l("Description"), render_kw={"rows": 5})
    has_lots = BooleanField(_l("Several lots"))
    lot_count = IntegerField(
        _l("Number of lots"), default=2,
        validators=[Optional(), NumberRange(min=2, max=MAX_LOTS, message=_l("Between 2 and %(max)s lots.", max=MAX_LOTS))],
    )
    lots = FieldList(FormField(LotRowForm))
    # Without lots: the one lot's estimate, required then. Checked in validate_cost_estimate.
    cost_estimate = MoneyField(_l("Cost estimate (net, €)"))
    vat_rate = LocaleDecimalField(
        _l("VAT rate (%)"),
        places=2,
        validators=[InputRequired(), NumberRange(min=0, max=100, message=_l("Must be between 0 and 100."))],
    )
    product_line_ids = ProductLinesField(_l("Product lines"))

    def __init__(self, *args, procurement: Procurement | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._procurement = procurement

    def validate_cost_estimate(self, field):
        if self.has_lots.data:
            return  # the lots have their own estimates
        if field.data is None:
            raise ValidationError(field.gettext("This field is required."))  # same text as InputRequired
        if not 0 <= field.data <= MAX_MONEY_CENTS:
            raise ValidationError(_l("Must not be negative."))

    def validate(self, extra_validators=None):
        if not self.has_lots.data or not (self._procurement and self._procurement.has_lots):
            # The lot rows are only shown (and posted) for a procurement that already has lots.
            while self.lots.entries:
                self.lots.pop_entry()
        return super().validate(extra_validators)

    def validate_reference_no(self, field):
        field.data = normalise_reference_no(field.data)
        msg = procurement_service.reference_no_error(
            field.data, current_app.config["REFERENCE_PREFIX"], self._procurement.id if self._procurement else None
        )
        if msg:
            raise ValidationError(msg)




_EMAIL_RE = EMAIL_RE.pattern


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
    # Only with lots: which lots the supplier is asked for. Choices by the route (set_lot_choices).
    lot_ids = CheckboxListField(_l("Asked for lots"))
    # Only shown when editing: by default only this procurement's copy changes.
    update_company = BooleanField(_l("Also update the entry in the supplier directory"))

    def __init__(self, *args, procurement: Procurement, supplier: Supplier | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._procurement = procurement
        self._supplier = supplier

    def validate_name(self, field):
        # Case-insensitive, so "Müller GmbH" and "müller gmbh" are not both added by mistake.
        if msg := supplier_name_error(self._procurement, field.data, self._supplier.id if self._supplier else None):
            raise ValidationError(msg)

    def validate_update_company(self, field):
        # Renaming the directory entry must not clash with another company.
        if field.data and self._supplier is not None and self.name.data:
            if msg := company_name_error(self.name.data, self._supplier.company_id):
                raise ValidationError(msg)


class DirectoryPickForm(FlaskForm):
    """Step 2: add a supplier from the directory. Choices are set by the route."""

    company_id = SelectField(_l("From the supplier directory"), coerce=int, validators=[DataRequired()])
    lot_ids = CheckboxListField(_l("Asked for lots"))


class CompanyForm(_ContactFieldsForm):
    product_line_ids = ProductLinesField(_l("Product lines"))

    def __init__(self, *args, company: Company | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._company = company

    def validate_name(self, field):
        if msg := company_name_error(field.data, self._company.id if self._company else None):
            raise ValidationError(msg)


class AwardForm(FlaskForm):
    """Step 3: the award. Choices (suppliers with a received offer) are set by the route."""

    # "" means no award (yet).
    supplier_id = RadioField(_l("Award to"), validators=[Optional()], validate_choice=True)
    awarded_at = DateField(_l("Award date"), validators=[Optional()])
    # Required by the route when the chosen offer is not the lowest or is unusually low.
    reason = TextAreaField(
        _l("Reason for the award"), filters=[_strip], validators=[Length(max=MAX_REASON)], render_kw={"rows": 3}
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
    notes = StringField(_l("Notes"), filters=[_strip], validators=[Length(max=MAX_NOTES)])

    def validate_price(self, field):
        if self.status.data != "received":
            return  # the price is ignored for pending and "no offer"
        if field.data is None:
            raise ValidationError(_l("Enter the net price."))
        if not 0 <= field.data <= MAX_MONEY_CENTS:
            raise ValidationError(_l("Must not be negative."))


class OffersForm(FlaskForm):
    rows = FieldList(FormField(OfferRowForm))
