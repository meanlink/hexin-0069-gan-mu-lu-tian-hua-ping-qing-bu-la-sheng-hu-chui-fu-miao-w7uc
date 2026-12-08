from hashlib import sha256
import json

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.boosting import estimate
from domain.datums import baseline
from domain.layouts import active
from domain.screens import span
from domain.training import history


def curve(conn, layout_id):
    item = conn.execute("SELECT * FROM sag_curves WHERE layout_id=%s", (layout_id,)).fetchone()
    if item is None:
        raise DomainError(404, "Current layout has no trained sag prediction")
    return item


def fit(conn, code, queued_id):
    screen = span(conn, code, lock=True)
    current = active(conn, code)
    if queued_id != current["id"]:
        raise DomainError(409, "Peg positions changed after this forecast was queued")
    baseline(conn, queued_id)
    if conn.execute("SELECT 1 FROM sag_curves WHERE layout_id=%s", (queued_id,)).fetchone():
        return curve(conn, queued_id)
    measurements = history(conn)
    expected, neighboring = estimate(
        measurements, current["right_cm"] - current["left_cm"], screen["fabric_g"],
    )
    digest = sha256(json.dumps(measurements, sort_keys=True, default=str).encode()).hexdigest()
    return conn.execute(
        """INSERT INTO sag_curves (layout_id,sample_count,sample_digest,predicted_mm,neighboring_weights)
           VALUES (%s,%s,%s,%s,%s) RETURNING *""",
        (queued_id, len(measurements), digest, expected, Jsonb(neighboring)),
    ).fetchone()
