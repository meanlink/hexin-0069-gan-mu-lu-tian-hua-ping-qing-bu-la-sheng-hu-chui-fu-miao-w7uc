from fastapi.encoders import jsonable_encoder
from core.errors import DomainError
from domain.projections import fit


def run(conn, kind, payload):
    if kind != "estimate_replica_screen_sag":
        raise DomainError(400, "Worker action is unavailable")
    return jsonable_encoder(fit(conn, payload["span_code"], payload["layout_id"]))
