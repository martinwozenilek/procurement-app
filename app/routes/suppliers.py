from flask import Blueprint, render_template

from ..extensions import db
from ..models import Procurement

bp = Blueprint("suppliers", __name__)


@bp.get("/procurements/<int:id>/suppliers")
def index(id: int):
    # Placeholder until milestone 4.
    procurement = db.get_or_404(Procurement, id)
    return render_template("coming_soon.html", procurement=procurement, step=2)
