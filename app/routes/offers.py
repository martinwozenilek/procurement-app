from flask import Blueprint, render_template

from ..extensions import db
from ..models import Procurement

bp = Blueprint("offers", __name__)


@bp.get("/procurements/<int:id>/offers")
def index(id: int):
    # Placeholder until milestone 5.
    procurement = db.get_or_404(Procurement, id)
    return render_template("coming_soon.html", procurement=procurement, step=3)
