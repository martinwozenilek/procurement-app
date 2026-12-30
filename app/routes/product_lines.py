"""Product lines (Produktbereiche): overview, detail, create, edit, archive, delete.

Links are set on the procurement form and the company form, not here; the detail page only shows them.
"""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _

from ..extensions import db
from ..forms import ProductLineForm, apply_service_errors
from ..models import ProductLine
from ..services.errors import ValidationFailed
from ..services.product_lines import (
    STATUS_FILTERS, delete_product_line, link_counts, list_query, save_product_line, set_active,
)

bp = Blueprint("product_lines", __name__, url_prefix="/product-lines")


@bp.get("")
def index():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "active")
    status = status if status in STATUS_FILTERS else "active"
    rows = db.session.execute(list_query(q, status)).all()
    return render_template("product_lines/index.html", rows=rows, q=q, status=status)


@bp.route("/new", methods=["GET", "POST"])
def new():
    form = ProductLineForm()
    if form.validate_on_submit() and (product_line := _save(None, form)):
        flash(_("Product line %(title)s created.", title=product_line.title), "success")
        return redirect(url_for("product_lines.detail", product_line_id=product_line.id))
    return render_template("product_lines/edit.html", product_line=None, form=form)


@bp.get("/<int:product_line_id>")
def detail(product_line_id: int):
    product_line = db.get_or_404(ProductLine, product_line_id)
    return render_template("product_lines/detail.html", product_line=product_line)


@bp.route("/<int:product_line_id>/edit", methods=["GET", "POST"])
def edit(product_line_id: int):
    product_line = db.get_or_404(ProductLine, product_line_id)
    form = ProductLineForm(product_line=product_line, obj=product_line)
    if form.validate_on_submit() and _save(product_line, form):
        flash(_("Product line %(title)s saved.", title=product_line.title), "success")
        return redirect(url_for("product_lines.detail", product_line_id=product_line.id))
    companies, procurements = link_counts(product_line)
    return render_template("product_lines/edit.html", product_line=product_line, form=form,
                           company_count=companies, procurement_count=procurements)


@bp.post("/<int:product_line_id>/archive")
def archive(product_line_id: int):
    product_line = db.get_or_404(ProductLine, product_line_id)
    set_active(product_line, request.form.get("active") == "1")
    if product_line.is_active:
        flash(_("Product line %(title)s reactivated.", title=product_line.title), "success")
    else:
        flash(_("Product line %(title)s archived. It can no longer be assigned.", title=product_line.title),
              "success")
    return redirect(url_for("product_lines.detail", product_line_id=product_line.id))


@bp.post("/<int:product_line_id>/delete")
def delete(product_line_id: int):
    product_line = db.get_or_404(ProductLine, product_line_id)
    title = product_line.title
    delete_product_line(product_line)
    flash(_("Product line %(title)s deleted.", title=title), "success")
    return redirect(url_for("product_lines.index"))


def _save(product_line: ProductLine | None, form: ProductLineForm) -> ProductLine | None:
    try:
        return save_product_line(product_line, form.title.data, form.description.data or "")
    except ValidationFailed as e:
        for msg in apply_service_errors(form, e):
            flash(msg, "error")
        return None
