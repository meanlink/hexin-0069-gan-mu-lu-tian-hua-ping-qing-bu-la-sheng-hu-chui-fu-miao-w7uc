from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from core.errors import DomainError
from domain.datums import baseline
from domain.layouts import active
from domain.projections import curve
from domain.screens import span


class FlatForm(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    sketch_ref: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,29}$")
    quarter_mm: Decimal = Field(ge=0, le=200, decimal_places=2)
    center_mm: Decimal = Field(ge=0, le=200, decimal_places=2)
    three_quarter_mm: Decimal = Field(ge=0, le=200, decimal_places=2)


class ReleaseForm(BaseModel):
    layout_id: int = Field(gt=0)


def read_check(conn, layout_id):
    return conn.execute("SELECT * FROM flatness_checks WHERE layout_id=%s", (layout_id,)).fetchone()


def observe(conn, code, form, actor):
    limits = span(conn, code, lock=True)
    current = active(conn, code)
    identifier = current["id"]
    if baseline(conn, identifier)["sketch_ref"] != form.sketch_ref:
        raise DomainError(409, "A physical recheck needs the current layout's fresh traceline")
    curve(conn, identifier)
    points = [form.quarter_mm, form.center_mm, form.three_quarter_mm]
    passed = max(points) <= limits["flat_limit_mm"] and abs(points[0] - points[-1]) <= 7
    return conn.execute(
        """INSERT INTO flatness_checks
           (layout_id,sketch_ref,quarter_mm,center_mm,three_quarter_mm,result,operator)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (identifier, form.sketch_ref, *points, "flat_mock" if passed else "reposition", actor),
    ).fetchone()


def approve(conn, code, layout_id, actor):
    span(conn, code, lock=True)
    if active(conn, code)["id"] != layout_id:
        raise DomainError(409, "Only the current peg layout can be handed off")
    trial = read_check(conn, layout_id)
    if not trial or trial["result"] != "flat_mock":
        raise DomainError(409, "The current layout has no passing physical flatness check")
    return conn.execute(
        """INSERT INTO layout_handoffs (layout_id,signed_by) VALUES (%s,%s) RETURNING *""",
        (layout_id, actor),
    ).fetchone()
