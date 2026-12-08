from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from core.errors import DomainError


class SpanForm(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    code: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,23}$")
    setting: str = Field(min_length=3, max_length=60)
    fabric_g: int = Field(ge=50, le=180)
    flat_limit_mm: Decimal = Field(gt=0, le=200, decimal_places=2)


def span(conn, code, lock=False):
    query = "SELECT * FROM painted_spans WHERE code=%s"
    row = conn.execute(query + (" FOR UPDATE" if lock else ""), (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Replica painted span not found")
    return row


def create(conn, form):
    return conn.execute(
        """INSERT INTO painted_spans (code,setting,fabric_g,flat_limit_mm)
           VALUES (%(code)s,%(setting)s,%(fabric_g)s,%(flat_limit_mm)s) RETURNING *""", form.model_dump(),
    ).fetchone()
