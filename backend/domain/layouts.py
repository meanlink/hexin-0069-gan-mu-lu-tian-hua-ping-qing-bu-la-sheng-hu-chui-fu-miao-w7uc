from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.screens import span


class PegForm(BaseModel):
    left_cm: int = Field(ge=0, le=250)
    right_cm: int = Field(ge=0, le=250)


def active(conn, code):
    row = conn.execute(
        "SELECT * FROM peg_layouts WHERE span_code=%s AND active", (code,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Span has no active peg layout")
    return row


def set_pegs(conn, code, form, actor):
    span(conn, code, lock=True)
    distance = form.right_cm - form.left_cm
    if not 80 <= distance <= 200:
        raise DomainError(409, "Peg spacing lies outside the model training envelope")
    prior = conn.execute(
        "SELECT * FROM peg_layouts WHERE span_code=%s AND active", (code,),
    ).fetchone()
    turn = 1
    if prior:
        if conn.execute("SELECT 1 FROM layout_handoffs WHERE layout_id=%s", (prior["id"],)).fetchone():
            raise DomainError(409, "A handed-off painted span cannot be moved")
        if (prior["left_cm"], prior["right_cm"]) == (form.left_cm, form.right_cm):
            raise DomainError(409, "Positions already define the current layout")
        turn = prior["revision"] + 1
        conn.execute("UPDATE peg_layouts SET active=false WHERE id=%s", (prior["id"],))
    return conn.execute(
        """INSERT INTO peg_layouts (span_code,revision,left_cm,right_cm,set_by)
           VALUES (%s,%s,%s,%s,%s) RETURNING *""", (code, turn, form.left_cm, form.right_cm, actor),
    ).fetchone()


def history(conn, code):
    item = span(conn, code)
    revisions = conn.execute(
        """SELECT p.*,d.sketch_ref,c.result,c.center_mm,h.signed_by FROM peg_layouts p
           LEFT JOIN traced_datums d ON d.layout_id=p.id
           LEFT JOIN flatness_checks c ON c.layout_id=p.id
           LEFT JOIN layout_handoffs h ON h.layout_id=p.id
           WHERE p.span_code=%s ORDER BY p.revision""", (code,),
    ).fetchall()
    return {**item, "layouts": revisions}
