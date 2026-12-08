"""HTTP surface for the forty-screen shift recheck quota batch.

The router declares paths relative to its resource prefix; ``domain.routes``
mounts the same handlers under ``/shifts`` and the vocabulary aliases
``/screen-shifts``, ``/shift-batches``, ``/screen-batches`` and ``/batches``.
Workflow verbs (plan/rank/sort, schedule/run/resume, issue/sign/handoff,
close/complete) and sub-resources (recheck-list, issuances, records) are
additionally aliased so the readback and resume calls are reachable under the
names used by the shift script.
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, Query, Response

from core.access import allow
from core.db import transaction
from domain.shifts import (
    ScheduleForm,
    ShiftCreateForm,
    add_screens,
    close_shift,
    create_shift,
    issuance_reading,
    list_shifts,
    metrics_reading,
    plan_endpoint,
    publish_forecast_version,
    readback,
    record_measurements,
    recheck_reading,
    run_schedule,
)

router = APIRouter(tags=["Shift batch recheck quota and issuance"])


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

@router.post("", status_code=201)
def create_shift_route(form: ShiftCreateForm, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return create_shift(conn, form, _user["username"])


@router.get("")
def list_shift_route(_user=Depends(allow())):
    with transaction() as conn:
        shifts = list_shifts(conn)
        return {"shifts": shifts, "count": len(shifts)}


@router.get("/current")
def current_shift_route(_user=Depends(allow())):
    with transaction() as conn:
        return readback(conn, "current")


# --------------------------------------------------------------------------- #
# Board / readback of one shift
# --------------------------------------------------------------------------- #

@router.get("/{ref}")
@router.get("/{ref}/board")
@router.get("/{ref}/overview")
@router.get("/{ref}/readback")
def shift_board_route(ref: str, _user=Depends(allow())):
    with transaction() as conn:
        return readback(conn, ref)


@router.get("/{ref}/recheck-list")
@router.get("/{ref}/rechecks")
@router.get("/{ref}/retrace-list")
def shift_recheck_list_route(ref: str, _user=Depends(allow())):
    with transaction() as conn:
        return recheck_reading(conn, ref)


@router.get("/{ref}/issuances")
@router.get("/{ref}/issuance-records")
@router.get("/{ref}/records")
@router.get("/{ref}/sign-records")
def shift_issuance_records_route(ref: str, _user=Depends(allow())):
    with transaction() as conn:
        return issuance_reading(conn, ref)


@router.get("/{ref}/metrics")
def shift_metrics_route(ref: str, _user=Depends(allow())):
    with transaction() as conn:
        return metrics_reading(conn, ref)


# --------------------------------------------------------------------------- #
# Roster ingestion and forecast versioning
# --------------------------------------------------------------------------- #

@router.post("/{ref}/screens", status_code=201)
def add_shift_screens_route(ref: str, payload: Any = Body(default=None),
                            _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return add_screens(conn, ref, payload, _user["username"])


@router.post("/{ref}/forecast-versions", status_code=201)
@router.post("/{ref}/forecast-version", status_code=201)
@router.post("/{ref}/forecasts", status_code=201)
def publish_forecast_route(ref: str, payload: Any = Body(default=None),
                           _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return publish_forecast_version(conn, ref, payload, _user["username"])


# --------------------------------------------------------------------------- #
# Ranking (复描排序) and field recheck measurements
# --------------------------------------------------------------------------- #

@router.post("/{ref}/plan")
@router.post("/{ref}/rank")
@router.post("/{ref}/sort")
@router.post("/{ref}/recheck-plan")
def plan_shift_route(ref: str, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return plan_endpoint(conn, ref, _user["username"])


@router.post("/{ref}/rechecks", status_code=201)
def record_rechecks_route(ref: str, payload: Any = Body(default=None),
                          _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return record_measurements(conn, ref, payload, _user["username"])


# --------------------------------------------------------------------------- #
# Resumable batch schedule / issuance
# --------------------------------------------------------------------------- #

def _run_key(form: ScheduleForm | None, header_key: str | None, x_header_key: str | None,
             query_key: str | None) -> str | None:
    body = form or ScheduleForm()
    return (body.run_key or body.idempotency_key or body.order_no
            or header_key or x_header_key or query_key)


@router.post("/{ref}/schedule")
@router.post("/{ref}/run")
@router.post("/{ref}/arrange")
@router.post("/{ref}/dispatch")
@router.post("/{ref}/execute")
@router.post("/{ref}/batch")
@router.post("/{ref}/resume")
def schedule_shift_route(
    ref: str,
    response: Response,
    form: ScheduleForm | None = None,
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
    x_idempotency_header: str | None = Header(default=None, alias="X-Idempotency-Key"),
    idempotency_query: str | None = Query(default=None, alias="idempotency_key"),
    _user=Depends(allow("operator", "admin")),
):
    run_key = _run_key(form, idempotency_header, x_idempotency_header, idempotency_query)
    max_items = (form or ScheduleForm()).max_items
    with transaction() as conn:
        payload, created = run_schedule(
            conn, ref, _user["username"], max_items=max_items, run_key=run_key,
        )
    response.status_code = 201 if created else 200
    return payload


@router.post("/{ref}/issue", status_code=201)
@router.post("/{ref}/issuances")
@router.post("/{ref}/sign")
@router.post("/{ref}/handoff")
def issue_shift_route(
    ref: str,
    response: Response,
    form: ScheduleForm | None = None,
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
    x_idempotency_header: str | None = Header(default=None, alias="X-Idempotency-Key"),
    idempotency_query: str | None = Query(default=None, alias="idempotency_key"),
    _user=Depends(allow("operator", "admin")),
):
    run_key = _run_key(form, idempotency_header, x_idempotency_header, idempotency_query)
    max_items = (form or ScheduleForm()).max_items
    with transaction() as conn:
        payload, created = run_schedule(
            conn, ref, _user["username"], max_items=max_items, run_key=run_key,
        )
    response.status_code = 201 if created else 200
    return payload


# --------------------------------------------------------------------------- #
# Admin final close
# --------------------------------------------------------------------------- #

@router.post("/{ref}/close")
@router.post("/{ref}/complete")
@router.post("/{ref}/finalize")
@router.post("/{ref}/sign-off")
def close_shift_route(ref: str, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return close_shift(conn, ref, _user["username"])
