from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.jobs import enqueue
from domain.datums import baseline
from domain.layouts import active
from domain.projections import curve
from domain.rechecks import FlatForm, ReleaseForm, approve, observe

router = APIRouter(prefix="/spans", tags=["Sag prediction and independent review"])


@router.post("/{code}/forecast", status_code=202)
def queue(code: str, _user=Depends(allow("operator"))):
    with transaction() as conn:
        current = active(conn, code)
        baseline(conn, current["id"])
        return enqueue(conn, "estimate_replica_screen_sag", {"span_code": code, "layout_id": current["id"]})


@router.get("/{code}/forecast")
def projection(code: str, _user=Depends(allow())):
    with transaction() as conn:
        return curve(conn, active(conn, code)["id"])


@router.post("/{code}/flatness", status_code=201)
def record_flatness(code: str, form: FlatForm, user=Depends(allow("operator"))):
    with transaction() as conn:
        return observe(conn, code, form, user["username"])


@router.post("/{code}/handoff", status_code=201)
def release(code: str, form: ReleaseForm, user=Depends(allow("admin"))):
    with transaction() as conn:
        return approve(conn, code, form.layout_id, user["username"])
