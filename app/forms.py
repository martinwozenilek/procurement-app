from decimal import Decimal

from flask_babel import lazy_gettext as _l
from flask_wtf import FlaskForm
from sqlalchemy import select
from wtforms import Field, PasswordField, StringField, TextAreaField
from wtforms.validators import DataRequired, InputRequired, Length, NumberRange, ValidationError
from wtforms.widgets import TextInput

from .extensions import db
from .i18n import format_decimal_input, parse_decimal_input
from .models import Procurement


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
        field.data = field.data.strip()
        query = select(Procurement.id).where(Procurement.reference_no == field.data)
        if self._procurement is not None:
            query = query.where(Procurement.id != self._procurement.id)
        if db.session.scalar(query) is not None:
            raise ValidationError(_l("This reference number is already in use."))
