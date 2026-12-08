from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from core.errors import DomainError
from domain.layouts import active
from domain.screens import span


class TraceForm(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    sketch_ref: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,29}$")
    left_mm: Decimal = Field(ge=0, le=200, decimal_places=2)
    right_mm: Decimal = Field(ge=0, le=200, decimal_places=2)


def baseline(conn, layout_id):
    item = conn.execute("SELECT * FROM traced_datums WHERE layout_id=%s", (layout_id,)).fetchone()
    if item is None:
        raise DomainError(409, "Retrace the baseline for the current peg positions first")
    return item


def trace(conn, code, form, actor):
    span(conn, code, lock=True)
    layout = active(conn, code)
    if abs(form.left_mm - form.right_mm) > 4:
        raise DomainError(409, "The simulated datum tilt exceeds four millimeters")
    return conn.execute(
        """INSERT INTO traced_datums (layout_id,sketch_ref,left_mm,right_mm,traced_by)
           VALUES (%s,%s,%s,%s,%s) RETURNING *""",
        (layout["id"], form.sketch_ref, form.left_mm, form.right_mm, actor),
    ).fetchone()
