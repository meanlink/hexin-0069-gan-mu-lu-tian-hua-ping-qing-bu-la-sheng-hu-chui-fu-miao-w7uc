from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.datums import TraceForm, baseline, trace
from domain.layouts import PegForm, active, history, set_pegs
from domain.screens import SpanForm, create
from domain.training import history as examples

router = APIRouter(tags=["Replica screen pegs and traced baselines"])


@router.post("/spans", status_code=201)
def register_span(form: SpanForm, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return create(conn, form)


@router.get("/spans/{code}")
def overview(code: str, _user=Depends(allow())):
    with transaction() as conn:
        return history(conn, code)


@router.post("/spans/{code}/pegs", status_code=201)
def set_layout(code: str, form: PegForm, user=Depends(allow("operator"))):
    with transaction() as conn:
        return set_pegs(conn, code, form, user["username"])


@router.post("/spans/{code}/baseline", status_code=201)
def trace_layout(code: str, form: TraceForm, user=Depends(allow("operator"))):
    with transaction() as conn:
        return trace(conn, code, form, user["username"])


@router.get("/spans/{code}/baseline")
def active_baseline(code: str, _user=Depends(allow())):
    with transaction() as conn:
        return baseline(conn, active(conn, code)["id"])


@router.get("/fixture-history")
def synthetic_samples(_user=Depends(allow())):
    with transaction() as conn:
        records = examples(conn)
        return {"sample_count": len(records), "first_twelve": records[:12]}
