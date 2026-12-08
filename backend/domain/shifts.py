"""Shift batch: forty painted screens, twelve recheck slots, one sign-off run.

A shift owns a roster of screens with their current shift forecast and (in the
demo simulation) the field recheck reference.  :func:`plan_shift_conn` runs
the deterministic ranking from :mod:`domain.shift_planning` and persists the
ordered twelve-name recheck list.  :func:`run_schedule` then walks the roster
in order, issuing each screen exactly once:

* listed screens are issued on their field recheck value;
* the remaining screens are issued on the frozen shift forecast;
* an over-limit screen without a recheck slot is recorded as ``blocked`` and
  never signed.

Every screen's issuance is its own committed checkpoint, so an interruption
mid-roster leaves durable records.  Re-running skips screens that already have
an issuance and upserts the recheck list without duplicating quota slots;
issuance rows freeze the forecast version/value they were signed with.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable
from uuid import uuid4

from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.shift_planning import (
    BATCH_MEAN_LIMIT_MM,
    RECHECK_QUOTA,
    SCREEN_TOLERANCE_MM,
    plan_shift,
    quantise,
)

SHIFT_CODE_RE = r"^[A-Z][A-Z0-9-]{2,39}$"
SCREEN_CODE_RE = r"^[A-Z][A-Z0-9-]{2,29}$"
KEY_RE = r"^[A-Za-z0-9._:-]{1,120}$"


# --------------------------------------------------------------------------- #
# Forms
# --------------------------------------------------------------------------- #

class ShiftCreateForm(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    code: str = Field(
        pattern=SHIFT_CODE_RE,
        validation_alias=AliasChoices("code", "shift_code", "shiftCode", "batch_code", "batchCode"),
    )
    title: str | None = Field(default=None, min_length=3, max_length=80)
    shift_date: date | None = Field(
        default=None, validation_alias=AliasChoices("shift_date", "shiftDate", "date"),
    )
    recheck_quota: int = Field(
        default=RECHECK_QUOTA, ge=1, le=500,
        validation_alias=AliasChoices("recheck_quota", "quota", "recheck_slots", "quota_limit", "slot_quota"),
    )
    screen_count: int | None = Field(
        default=None, ge=1, le=500,
        validation_alias=AliasChoices("screen_count", "count", "total", "screen_total"),
    )
    mean_limit_mm: Decimal = Field(
        default=BATCH_MEAN_LIMIT_MM, gt=0, le=50,
        validation_alias=AliasChoices("mean_limit_mm", "mean_limit", "mean_diff_limit_mm", "avg_limit_mm"),
    )
    screen_limit_mm: Decimal = Field(
        default=SCREEN_TOLERANCE_MM, gt=0, le=50,
        validation_alias=AliasChoices("screen_limit_mm", "screen_limit", "tolerance_mm", "over_limit_mm", "limit_mm"),
    )
    is_current: bool = Field(
        default=False, validation_alias=AliasChoices("is_current", "current", "isCurrent"),
    )
    screens: list[dict[str, Any]] | None = None


class ScheduleForm(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    max_items: int | None = Field(
        default=None, ge=1, le=500,
        validation_alias=AliasChoices("max_items", "limit", "batch_size", "max_screens", "step"),
    )
    run_key: str | None = Field(
        default=None, min_length=1, max_length=120,
        validation_alias=AliasChoices("run_key", "runKey", "batch_key", "request_id"),
    )
    idempotency_key: str | None = Field(
        default=None, min_length=1, max_length=120,
        validation_alias=AliasChoices("idempotency_key", "idempotencyKey", "idem_key", "idemKey", "idem", "key"),
    )
    order_no: str | None = Field(
        default=None, min_length=1, max_length=80,
        validation_alias=AliasChoices("order_no", "orderNo", "biz_order_no", "ticket_no"),
    )


# --------------------------------------------------------------------------- #
# Tolerant payload normalisation
# --------------------------------------------------------------------------- #

def _pick(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    lowered = {str(k).lower(): v for k, v in data.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value is not None:
            return value
    return None


def _as_decimal(value: Any, field: str) -> Decimal:
    if value is None or value == "":
        raise DomainError(422, f"{field} is required")
    try:
        return Decimal(str(value))
    except Exception:
        raise DomainError(422, f"{field} must be a millimetre number") from None


def normalize_screen(raw: Any) -> dict[str, Any]:
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if not isinstance(raw, dict):
        raise DomainError(422, "Each screen must be an object")
    code = _pick(raw, "screen_code", "screenCode", "code", "screen", "panel_code", "screen_no")
    if not code or not isinstance(code, str):
        raise DomainError(422, "screen_code is required")
    code = code.strip()
    if not _matches(code, SCREEN_CODE_RE):
        raise DomainError(422, f"Invalid screen code: {code}")

    fabric = _pick(raw, "fabric_g", "fabricG", "fabric", "fabric_gram", "weight_g", "cloth_g")
    span = _pick(raw, "span_cm", "spanCm", "span", "length_cm", "span_length_cm", "long_span_cm")
    if fabric is None or span is None:
        raise DomainError(422, f"Screen {code} needs fabric_g and span_cm")
    fabric_g = int(fabric)
    span_cm = int(span)
    if not 50 <= fabric_g <= 180:
        raise DomainError(422, f"Screen {code} fabric_g must stay within 50..180")
    if not 80 <= span_cm <= 200:
        raise DomainError(422, f"Screen {code} span_cm must stay within 80..200")

    forecast = _as_decimal(
        _pick(raw, "forecast_mm", "forecastMm", "forecast", "predicted_mm",
              "prediction_mm", "forecast_value"),
        f"Screen {code} forecast_mm",
    )
    if not 0 <= forecast <= 200:
        raise DomainError(422, f"Screen {code} forecast_mm must stay within 0..200")

    recheck_raw = _pick(raw, "recheck_mm", "recheckMm", "recheck", "field_mm",
                        "actual_mm", "review_mm", "recheck_value")
    recheck = _as_decimal(recheck_raw, f"Screen {code} recheck_mm") if recheck_raw is not None else None
    if recheck is not None and not 0 <= recheck <= 200:
        raise DomainError(422, f"Screen {code} recheck_mm must stay within 0..200")

    version = _pick(raw, "forecast_ref", "forecastRef", "forecast_version", "version", "forecastVersion")
    return {
        "screen_code": code,
        "title": (_pick(raw, "title", "name") or f"画屏 {code}"),
        "fabric_g": fabric_g,
        "span_cm": span_cm,
        "forecast_ref": str(version or "FCST-V1").strip(),
        "forecast_mm": forecast.quantize(Decimal("0.001")),
        "recheck_mm": recheck.quantize(Decimal("0.001")) if recheck is not None else None,
    }


def normalize_screen_list(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        raw_items = _pick(payload, "screens", "items", "screen_list", "roster", "panels")
        if raw_items is None:
            # A single screen object was posted.
            raw_items = [payload]
    else:
        raise DomainError(422, "Expected a screen list or an object with a screens/items array")
    if not isinstance(raw_items, list):
        raise DomainError(422, "screens must be a list")
    screens = [normalize_screen(item) for item in raw_items]
    codes = [s["screen_code"] for s in screens]
    if len(set(codes)) != len(codes):
        raise DomainError(422, "Screen codes must be unique within a shift")
    return screens


def normalize_measurements(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        bulk = _pick(payload, "measurements", "items", "records", "rechecks", "readings")
        items = bulk if isinstance(bulk, list) else [payload]
    else:
        raise DomainError(422, "Expected a recheck measurement or a measurements list")
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise DomainError(422, "Each measurement must be an object")
        code = _pick(item, "screen_code", "screenCode", "code", "screen")
        position = _pick(item, "position", "rank", "order", "seq")
        mm_value = _pick(item, "recheck_mm", "recheckMm", "recheck", "measured_mm",
                         "measurement_mm", "actual_mm", "center_mm", "value_mm")
        if mm_value is None:
            raise DomainError(422, "Each recheck measurement needs recheck_mm")
        value = _as_decimal(mm_value, "recheck_mm")
        if not 0 <= value <= 200:
            raise DomainError(422, "recheck_mm must stay within 0..200")
        out.append({
            "screen_code": str(code).strip() if code else None,
            "position": int(position) if position is not None else None,
            "recheck_mm": value.quantize(Decimal("0.001")),
        })
    return out


def _matches(value: str, pattern: str) -> bool:
    import re
    return re.fullmatch(pattern, value) is not None


def json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


# --------------------------------------------------------------------------- #
# Shift lookup and registration
# --------------------------------------------------------------------------- #

def get_shift(conn, ref: str | int, lock: bool = False):
    lock_clause = " FOR UPDATE" if lock else ""
    if ref is None or str(ref).lower() == "current":
        row = conn.execute(
            f"SELECT * FROM screen_shifts WHERE is_current ORDER BY id DESC LIMIT 1{lock_clause}",
        ).fetchone()
        if row is None:
            row = conn.execute(
                f"SELECT * FROM screen_shifts ORDER BY id DESC LIMIT 1{lock_clause}",
            ).fetchone()
    else:
        try:
            ref_id = int(ref)
        except (TypeError, ValueError):
            ref_id = None
        if ref_id is not None and str(ref) == str(ref_id):
            row = conn.execute(
                f"SELECT * FROM screen_shifts WHERE id=%s{lock_clause}", (ref_id,),
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT * FROM screen_shifts WHERE code=%s{lock_clause}", (str(ref),),
            ).fetchone()
    if row is None:
        raise DomainError(404, f"Shift batch {ref} not found")
    return row


def list_shifts(conn) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT s.*,
                  (SELECT count(*) FROM shift_screens x WHERE x.shift_id=s.id) AS screen_total,
                  (SELECT count(*) FROM shift_rechecks r WHERE r.shift_id=s.id) AS recheck_total,
                  (SELECT count(*) FROM screen_issuances i WHERE i.shift_id=s.id) AS issuance_total,
                  (SELECT count(*) FROM screen_issuances i WHERE i.shift_id=s.id AND i.status='blocked') AS blocked_total
             FROM screen_shifts s
            ORDER BY s.id DESC""",
    ).fetchall()


def _insert_screen(conn, shift_id: int, screen: dict[str, Any], actor: str) -> int:
    row = conn.execute(
        """INSERT INTO shift_screens
               (shift_id,screen_code,title,fabric_g,span_cm,forecast_ref,forecast_mm,recheck_mm)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (shift_id, screen["screen_code"], screen["title"], screen["fabric_g"],
         screen["span_cm"], screen["forecast_ref"], screen["forecast_mm"],
         screen.get("recheck_mm")),
    ).fetchone()
    conn.execute(
        """INSERT INTO screen_forecast_versions
               (shift_id,screen_code,version,forecast_mm,source,created_by)
           VALUES (%s,%s,%s,%s,'shift-forecast',%s)
           ON CONFLICT (shift_id,screen_code,version) DO NOTHING""",
        (shift_id, screen["screen_code"], screen["forecast_ref"],
         screen["forecast_mm"], actor),
    )
    return row["id"]


def _form_screens(form: ShiftCreateForm) -> list[dict[str, Any]]:
    if form.screens is not None:
        return form.screens
    extra = form.model_extra or {}
    for key in ("screens", "items", "screen_list", "roster", "panels", "drawings"):
        value = extra.get(key)
        if isinstance(value, list):
            return value
    return []


def create_shift(conn, form: ShiftCreateForm, actor: str) -> dict[str, Any]:
    if conn.execute("SELECT 1 FROM screen_shifts WHERE code=%s", (form.code,)).fetchone():
        raise DomainError(409, f"Shift code {form.code} already exists")
    screens = normalize_screen_list(_form_screens(form))
    if form.is_current:
        conn.execute("UPDATE screen_shifts SET is_current=false WHERE is_current=true")
    row = conn.execute(
        """INSERT INTO screen_shifts
               (code,title,shift_date,screen_count,recheck_quota,mean_limit_mm,
                screen_limit_mm,is_current,status,created_by)
           VALUES (%(code)s,%(title)s,%(shift_date)s,%(screen_count)s,%(quota)s,
                   %(mean)s,%(tol)s,%(current)s,'open',%(actor)s)
           RETURNING *""",
        {
            "code": form.code,
            "title": form.title or f"班次 {form.code}",
            "shift_date": form.shift_date or date.today(),
            "screen_count": form.screen_count or len(screens),
            "quota": form.recheck_quota,
            "mean": form.mean_limit_mm,
            "tol": form.screen_limit_mm,
            "current": form.is_current,
            "actor": actor,
        },
    ).fetchone()
    for screen in screens:
        _insert_screen(conn, row["id"], screen, actor)
    conn.commit()
    return readback(conn, row["code"])


def add_screens(conn, ref: str, payload: Any, actor: str) -> dict[str, Any]:
    shift = get_shift(conn, ref, lock=True)
    screens = normalize_screen_list(payload)
    existing = {
        r["screen_code"]
        for r in conn.execute("SELECT screen_code FROM shift_screens WHERE shift_id=%s", (shift["id"],)).fetchall()
    }
    duplicates = [s["screen_code"] for s in screens if s["screen_code"] in existing]
    if duplicates:
        raise DomainError(409, f"Screens already in this shift: {', '.join(duplicates)}")
    for screen in screens:
        _insert_screen(conn, shift["id"], screen, actor)
    total = conn.execute(
        "SELECT count(*) AS n FROM shift_screens WHERE shift_id=%s", (shift["id"],),
    ).fetchone()["n"]
    conn.execute("UPDATE screen_shifts SET screen_count=%s, updated_at=now() WHERE id=%s",
                 (total, shift["id"]))
    conn.commit()
    return readback(conn, shift["code"])


# --------------------------------------------------------------------------- #
# Planning / ranking persistence
# --------------------------------------------------------------------------- #

def _planner_input(conn, shift_id: int) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT screen_code, fabric_g, span_cm, forecast_ref, forecast_mm, recheck_mm
             FROM shift_screens WHERE shift_id=%s ORDER BY id""",
        (shift_id,),
    ).fetchall()


def _persist_plan(conn, shift: dict[str, Any], plan: dict[str, Any]) -> None:
    """Persist ranking columns and the ordered twelve-name recheck list."""
    shift_id = shift["id"]
    by_code = {
        r["screen_code"]: r
        for r in conn.execute("SELECT id, screen_code FROM shift_screens WHERE shift_id=%s", (shift_id,)).fetchall()
    }

    for row in plan["rankings"]:
        code = row["screen_code"]
        conn.execute(
            """UPDATE shift_screens
                  SET gap_mm=%s, risk_score=%s, rank_position=%s, selected=%s,
                      status=CASE
                        WHEN status IN ('issued','blocked') THEN status
                        WHEN %s AND recheck_mm IS NOT NULL THEN 'rechecked'
                        WHEN %s THEN 'ranked'
                        ELSE status
                      END
                WHERE shift_id=%s AND screen_code=%s""",
            (row["gap_mm"], row["risk_score"], row["position"], row["selected"],
             row["selected"], row["selected"], shift_id, code),
        )

    for item in plan["recheck_list"]:
        screen_id = by_code[item["screen_code"]]["id"]
        screen = conn.execute(
            "SELECT recheck_mm FROM shift_screens WHERE id=%s", (screen_id,),
        ).fetchone()
        recheck = screen["recheck_mm"] if screen else None
        conn.execute(
            """INSERT INTO shift_rechecks
                   (shift_id,screen_id,screen_code,position,status,recheck_mm,measured_at)
               VALUES (%s,%s,%s,%s,%s,%s,CASE WHEN %s::numeric IS NOT NULL THEN now() ELSE NULL END)
               ON CONFLICT (shift_id, screen_id) DO UPDATE
                  SET position=EXCLUDED.position,
                      screen_code=EXCLUDED.screen_code,
                      recheck_mm=COALESCE(shift_rechecks.recheck_mm, EXCLUDED.recheck_mm),
                      status=CASE WHEN shift_rechecks.measured_by IS NOT NULL
                                  THEN shift_rechecks.status ELSE EXCLUDED.status END""",
            (shift_id, screen_id, item["screen_code"], item["position"],
             "measured" if recheck is not None else "listed", recheck, recheck),
        )

    quota_rows = conn.execute(
        "SELECT count(*) AS n FROM shift_rechecks WHERE shift_id=%s", (shift_id,),
    ).fetchone()["n"]
    if quota_rows > shift["recheck_quota"]:
        raise DomainError(409, f"Recheck list exceeds the shift quota of {shift['recheck_quota']}")

    metrics = plan["metrics"]
    conn.execute(
        """UPDATE screen_shifts
              SET status=CASE WHEN status='open' THEN 'planned' ELSE status END,
                  plan_json=%s, sort_elapsed_ms=%s,
                  mean_abs_diff_mm=%s, forecast_mean_abs_diff_mm=%s,
                  max_abs_diff_mm=%s, within_mean_limit=%s, updated_at=now()
            WHERE id=%s""",
        (Jsonb(json_safe(plan)), plan["sort_elapsed_ms"],
         metrics["mean_abs_diff_mm"], metrics["forecast_mean_abs_diff_mm"],
         metrics["max_abs_diff_mm"], metrics["within_mean_limit"], shift_id),
    )


def build_plan(conn, shift: dict[str, Any]) -> dict[str, Any]:
    screens = _planner_input(conn, shift["id"])
    return plan_shift(
        screens,
        quota=shift["recheck_quota"],
        mean_limit_mm=shift["mean_limit_mm"],
        tolerance_mm=shift["screen_limit_mm"],
    )


def plan_endpoint(conn, ref: str, actor: str) -> dict[str, Any]:
    shift = get_shift(conn, ref, lock=True)
    plan = build_plan(conn, shift)
    _persist_plan(conn, shift, plan)
    conn.commit()
    return {
        "shift_id": shift["id"],
        "shift_code": shift["code"],
        "code": shift["code"],
        "planned": True,
        "actor": actor,
        **{k: v for k, v in plan.items() if k not in ("rankings",)},
        "recheck_list": _recheck_list(conn, shift["id"]),
    }


# --------------------------------------------------------------------------- #
# Field recheck measurements and forecast versions
# --------------------------------------------------------------------------- #

def record_measurements(conn, ref: str, payload: Any, actor: str) -> dict[str, Any]:
    shift = get_shift(conn, ref, lock=True)
    items = normalize_measurements(payload)
    if not items:
        raise DomainError(422, "At least one recheck measurement is required")
    for item in items:
        screen = None
        if item["screen_code"]:
            screen = conn.execute(
                "SELECT * FROM shift_screens WHERE shift_id=%s AND screen_code=%s",
                (shift["id"], item["screen_code"]),
            ).fetchone()
        elif item["position"] is not None:
            row = conn.execute(
                """SELECT s.* FROM shift_rechecks r JOIN shift_screens s ON s.id=r.screen_id
                    WHERE r.shift_id=%s AND r.position=%s""",
                (shift["id"], item["position"]),
            ).fetchone()
            screen = row
        if screen is None:
            raise DomainError(404, "Recheck screen not found in this shift")
        assignment = conn.execute(
            "SELECT 1 FROM shift_rechecks WHERE shift_id=%s AND screen_id=%s",
            (shift["id"], screen["id"]),
        ).fetchone()
        if assignment is None and not screen["selected"]:
            raise DomainError(409, f"{screen['screen_code']} is not on this shift's recheck list")
        gap = abs(screen["forecast_mm"] - item["recheck_mm"])
        conn.execute(
            """UPDATE shift_screens
                  SET recheck_mm=%s, gap_mm=%s, status='rechecked'
                WHERE id=%s""",
            (item["recheck_mm"], quantise(gap), screen["id"]),
        )
        conn.execute(
            """UPDATE shift_rechecks
                  SET recheck_mm=%s, status='measured', measured_by=%s, measured_at=now()
                WHERE shift_id=%s AND screen_id=%s""",
            (item["recheck_mm"], actor, shift["id"], screen["id"]),
        )
    conn.commit()
    return {"shift_code": shift["code"], "recorded": len(items),
            "recheck_list": _recheck_list(conn, shift["id"])}


def publish_forecast_version(conn, ref: str, payload: Any, actor: str) -> dict[str, Any]:
    shift = get_shift(conn, ref, lock=True)
    if not isinstance(payload, dict):
        raise DomainError(422, "Forecast version payload must be an object")
    version = str(_pick(payload, "version", "forecast_version", "ref") or "").strip()
    if not _matches(version, KEY_RE):
        raise DomainError(422, "A forecast version (e.g. FCST-V2) is required")
    items = _pick(payload, "items", "screens", "forecasts")
    if items is None:
        screens = conn.execute(
            "SELECT screen_code, forecast_mm FROM shift_screens WHERE shift_id=%s ORDER BY id",
            (shift["id"],),
        ).fetchall()
        updates = [(s["screen_code"], s["forecast_mm"]) for s in screens]
    else:
        if not isinstance(items, list):
            raise DomainError(422, "Forecast items must be a list")
        updates = []
        for item in items:
            code = _pick(item, "screen_code", "code")
            value = _pick(item, "forecast_mm", "forecast", "predicted_mm")
            if not code or value is None:
                raise DomainError(422, "Each forecast item needs screen_code and forecast_mm")
            updates.append((str(code).strip(), _as_decimal(value, "forecast_mm").quantize(Decimal("0.001"))))

    updated = 0
    for code, value in updates:
        screen = conn.execute(
            "SELECT id FROM shift_screens WHERE shift_id=%s AND screen_code=%s",
            (shift["id"], code),
        ).fetchone()
        if screen is None:
            raise DomainError(404, f"Screen {code} not found in this shift")
        conn.execute(
            """INSERT INTO screen_forecast_versions
                   (shift_id,screen_code,version,forecast_mm,source,created_by)
               VALUES (%s,%s,%s,%s,'forecast-revision',%s)
               ON CONFLICT (shift_id,screen_code,version)
               DO UPDATE SET forecast_mm=EXCLUDED.forecast_mm""",
            (shift["id"], code, version, value, actor),
        )
        conn.execute(
            "UPDATE shift_screens SET forecast_ref=%s, forecast_mm=%s, updated_at=now() WHERE id=%s",
            (version, value, screen["id"]),
        )
        updated += 1
    conn.commit()
    return {"shift_code": shift["code"], "version": version, "updated": updated,
            "forecast_ref": version,
            "note": "Issuance records keep the forecast version and value frozen at signing time"}


# --------------------------------------------------------------------------- #
# Resumable batch schedule / issuance loop
# --------------------------------------------------------------------------- #

def compute_metrics(conn, shift_id: int) -> dict[str, Any]:
    rows = conn.execute(
        """SELECT i.status AS issuance_status, i.issued_mm, i.basis,
                  s.recheck_mm AS recheck_mm
             FROM screen_issuances i
             JOIN shift_screens s ON s.id=i.screen_id
            WHERE i.shift_id=%s""",
        (shift_id,),
    ).fetchall()
    errors_all: list[Decimal] = []
    errors_forecast: list[Decimal] = []
    for row in rows:
        if row["issuance_status"] != "signed" or row["issued_mm"] is None or row["recheck_mm"] is None:
            continue
        error = abs(row["issued_mm"] - row["recheck_mm"])
        errors_all.append(error)
        if row["basis"] == "forecast":
            errors_forecast.append(error)

    def mean(values: list[Decimal]) -> Decimal | None:
        return quantise(sum(values, Decimal(0)) / Decimal(len(values))) if values else None

    shift = conn.execute("SELECT mean_limit_mm FROM screen_shifts WHERE id=%s", (shift_id,)).fetchone()
    mean_all = mean(errors_all)
    return {
        "evaluated_count": len(errors_all),
        "mean_abs_diff_mm": mean_all,
        "batch_mean_diff_mm": mean_all,
        "forecast_mean_abs_diff_mm": mean(errors_forecast),
        "max_abs_diff_mm": quantise(max(errors_all)) if errors_all else None,
        "mean_limit_mm": shift["mean_limit_mm"],
        "within_mean_limit": mean_all is not None and mean_all <= shift["mean_limit_mm"],
    }


def _next_seq(conn, shift_id: int) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(seq),0)+1 AS next_seq FROM screen_issuances WHERE shift_id=%s",
        (shift_id,),
    ).fetchone()["next_seq"]


def run_schedule(
    conn,
    ref: str,
    actor: str,
    *,
    max_items: int | None = None,
    progress: Callable[[int, int, dict[str, Any]], None] | None = None,
    run_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Plan if needed, then issue pending screens one committed checkpoint each.

    Returns ``(payload, created)`` where ``created`` is False for a replayed
    run key or a no-op resume.  ``progress(roster_no, total, screen)`` is
    invoked immediately before each pending screen is processed; raising from
    it simulates an interruption at that screen while earlier checkpoints stay
    durable.
    """
    shift = get_shift(conn, ref, lock=True)
    shift_id = shift["id"]

    if run_key:
        receipt_row = conn.execute(
            "SELECT receipt FROM shift_run_receipts WHERE shift_id=%s AND run_key=%s",
            (shift_id, run_key),
        ).fetchone()
        if receipt_row is not None:
            receipt = dict(receipt_row["receipt"])
            receipt["replayed"] = True
            return receipt, False

    assignment_count = conn.execute(
        "SELECT count(*) AS n FROM shift_rechecks WHERE shift_id=%s", (shift_id,),
    ).fetchone()["n"]
    if assignment_count == 0:
        plan = build_plan(conn, shift)
        _persist_plan(conn, shift, plan)
        conn.commit()
        shift = get_shift(conn, shift_id)

    conn.execute("UPDATE screen_shifts SET status='scheduling', updated_at=now() WHERE id=%s", (shift_id,))

    screens = conn.execute(
        "SELECT * FROM shift_screens WHERE shift_id=%s ORDER BY id", (shift_id,),
    ).fetchall()
    total = len(screens)
    processed_this_run = 0
    already_issued = 0
    waiting_recheck: list[str] = []
    blocked_now: list[str] = []

    for roster_no, screen in enumerate(screens, start=1):
        existing = conn.execute(
            "SELECT id, status FROM screen_issuances WHERE shift_id=%s AND screen_id=%s",
            (shift_id, screen["id"]),
        ).fetchone()
        if existing is not None:
            already_issued += 1
            continue

        if progress is not None:
            progress(roster_no, total, dict(screen))

        if max_items is not None and processed_this_run >= max_items:
            break

        gap = screen["gap_mm"]
        if gap is None and screen["forecast_mm"] is not None and screen["recheck_mm"] is not None:
            gap = abs(screen["forecast_mm"] - screen["recheck_mm"])

        if screen["selected"]:
            if screen["recheck_mm"] is None:
                waiting_recheck.append(screen["screen_code"])
                continue
            issued_value = screen["recheck_mm"]
            basis = "recheck"
            block_reason = None
            status = "signed"
        elif gap is not None and gap > shift["screen_limit_mm"]:
            issued_value = None
            basis = None
            status = "blocked"
            block_reason = (
                f"Forecast/recheck gap {quantise(gap)} mm exceeds the "
                f"{quantise(shift['screen_limit_mm'])} mm single-screen limit; cannot sign"
            )
            blocked_now.append(screen["screen_code"])
        else:
            issued_value = screen["forecast_mm"]
            basis = "forecast"
            block_reason = None
            status = "signed"

        seq = _next_seq(conn, shift_id)
        issuance = conn.execute(
            """INSERT INTO screen_issuances
                   (shift_id,screen_id,screen_code,seq,status,issued_mm,basis,
                    forecast_ref,forecast_mm_snapshot,recheck_mm_snapshot,gap_mm,
                    block_reason,idem_key,signed_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING id""",
            (shift_id, screen["id"], screen["screen_code"], seq, status,
             issued_value, basis, screen["forecast_ref"], screen["forecast_mm"],
             screen["recheck_mm"], quantise(gap) if gap is not None else None,
             block_reason, run_key, actor),
        ).fetchone()

        conn.execute(
            """UPDATE shift_screens
                  SET status=%s, issued_mm=%s, issue_basis=%s, issuance_id=%s,
                      processed_at=now()
                WHERE id=%s""",
            ("issued" if status == "signed" else "blocked", issued_value, basis,
             issuance["id"], screen["id"]),
        )
        # Durable checkpoint: an interruption at a later screen must not roll
        # back the screens already signed in this run.
        conn.commit()
        processed_this_run += 1

    metrics = compute_metrics(conn, shift_id)
    counts = _counts(conn, shift_id)
    all_processed = counts["screens"] > 0 and counts["issuances"] >= counts["screens"]
    if all_processed and not waiting_recheck:
        conn.execute(
            "UPDATE screen_shifts SET status='completed', completed_at=COALESCE(completed_at,now()), "
            "mean_abs_diff_mm=%s, forecast_mean_abs_diff_mm=%s, max_abs_diff_mm=%s, "
            "within_mean_limit=%s, updated_at=now() WHERE id=%s",
            (metrics["mean_abs_diff_mm"], metrics["forecast_mean_abs_diff_mm"],
             metrics["max_abs_diff_mm"], metrics["within_mean_limit"], shift_id),
        )
    else:
        conn.execute(
            "UPDATE screen_shifts SET status='scheduling', "
            "mean_abs_diff_mm=%s, forecast_mean_abs_diff_mm=%s, max_abs_diff_mm=%s, "
            "within_mean_limit=%s, updated_at=now() WHERE id=%s",
            (metrics["mean_abs_diff_mm"], metrics["forecast_mean_abs_diff_mm"],
             metrics["max_abs_diff_mm"], metrics["within_mean_limit"], shift_id),
        )
    conn.commit()

    payload = {
        "replayed": False,
        "run_key": run_key,
        "shift_id": shift_id,
        "shift_code": shift["code"],
        "code": shift["code"],
        "kind": "shift_screen_batch_schedule",
        "actor": actor,
        "processed_this_run": processed_this_run,
        "already_issued": already_issued,
        "waiting_recheck": waiting_recheck,
        "blocked_this_run": blocked_now,
        "max_items": max_items,
        "completed": all_processed and not waiting_recheck,
        "counts": counts,
        "metrics": metrics,
        "recheck_list": _recheck_list(conn, shift_id),
        "issuance_records": _issuance_records(conn, shift_id),
    }

    if run_key:
        conn.execute(
            """INSERT INTO shift_run_receipts (shift_id,run_key,receipt,created_by)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (shift_id,run_key) DO UPDATE SET receipt=EXCLUDED.receipt""",
            (shift_id, run_key, Jsonb(json_safe(payload)), actor),
        )
        conn.commit()
    return payload, processed_this_run > 0


def close_shift(conn, ref: str, actor: str) -> dict[str, Any]:
    shift = get_shift(conn, ref, lock=True)
    counts = _counts(conn, shift["id"])
    pending = conn.execute(
        """SELECT screen_code FROM shift_screens s
            WHERE s.shift_id=%s
              AND NOT EXISTS (SELECT 1 FROM screen_issuances i
                               WHERE i.shift_id=s.shift_id AND i.screen_id=s.id)
            ORDER BY id""",
        (shift["id"],),
    ).fetchall()
    if pending:
        raise DomainError(
            409,
            f"Shift {shift['code']} still has {len(pending)} unscheduled screens; "
            "resume POST /shifts/{code}/schedule before closing",
        )
    metrics = compute_metrics(conn, shift["id"])
    conn.execute(
        """UPDATE screen_shifts SET status='completed', completed_at=COALESCE(completed_at,now()),
              mean_abs_diff_mm=%s, forecast_mean_abs_diff_mm=%s, max_abs_diff_mm=%s,
              within_mean_limit=%s, updated_at=now() WHERE id=%s""",
        (metrics["mean_abs_diff_mm"], metrics["forecast_mean_abs_diff_mm"],
         metrics["max_abs_diff_mm"], metrics["within_mean_limit"], shift["id"]),
    )
    conn.commit()
    return {
        "closed": True,
        "shift_code": shift["code"],
        "code": shift["code"],
        "signed_by": actor,
        "counts": counts,
        "metrics": metrics,
        "rule": {"recheck_quota": shift["recheck_quota"],
                 "mean_limit_mm": shift["mean_limit_mm"],
                 "screen_limit_mm": shift["screen_limit_mm"]},
    }


# --------------------------------------------------------------------------- #
# Readback
# --------------------------------------------------------------------------- #

def _counts(conn, shift_id: int) -> dict[str, int]:
    row = conn.execute(
        """SELECT
             (SELECT count(*) FROM shift_screens WHERE shift_id=%s) AS screens,
             (SELECT count(*) FROM shift_rechecks WHERE shift_id=%s) AS recheck_list,
             (SELECT count(*) FROM screen_issuances WHERE shift_id=%s) AS issuances,
             (SELECT count(*) FROM screen_issuances WHERE shift_id=%s AND status='signed') AS signed,
             (SELECT count(*) FROM screen_issuances WHERE shift_id=%s AND status='blocked') AS blocked""",
        (shift_id, shift_id, shift_id, shift_id, shift_id),
    ).fetchone()
    return dict(row)


def _recheck_list(conn, shift_id: int) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT r.position, r.status AS list_status,
                  r.recheck_mm AS list_recheck_mm, r.measured_by, r.measured_at,
                  s.id AS screen_id, s.screen_code, s.title, s.fabric_g, s.span_cm,
                  s.forecast_ref, s.forecast_mm, s.recheck_mm AS recheck_mm,
                  s.gap_mm, s.rank_position, s.selected, s.status AS screen_status,
                  s.issued_mm AS screen_issued_mm, s.issue_basis,
                  i.id AS issuance_id, i.status AS issuance_status,
                  i.issued_mm AS issuance_mm, i.basis AS issuance_basis
             FROM shift_rechecks r
             JOIN shift_screens s ON s.id = r.screen_id
             LEFT JOIN screen_issuances i ON i.screen_id = s.id
            WHERE r.shift_id=%s
            ORDER BY r.position""",
        (shift_id,),
    ).fetchall()


def _issuance_records(conn, shift_id: int) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT i.id, i.shift_id, i.screen_id, i.screen_code, i.seq, i.status,
                  i.issued_mm, i.basis, i.forecast_ref, i.forecast_mm_snapshot,
                  i.recheck_mm_snapshot, i.gap_mm, i.block_reason, i.idem_key,
                  i.signed_by, i.signed_at,
                  s.fabric_g, s.span_cm
             FROM screen_issuances i
             JOIN shift_screens s ON s.id = i.screen_id
            WHERE i.shift_id=%s
            ORDER BY i.seq, i.id""",
        (shift_id,),
    ).fetchall()


def readback(conn, ref: str | int) -> dict[str, Any]:
    shift = get_shift(conn, ref)
    shift_id = shift["id"]
    recheck_list = _recheck_list(conn, shift_id)
    issuances = _issuance_records(conn, shift_id)
    screens = conn.execute(
        "SELECT * FROM shift_screens WHERE shift_id=%s ORDER BY id", (shift_id,),
    ).fetchall()
    counts = _counts(conn, shift_id)
    metrics = compute_metrics(conn, shift_id)
    return {
        "shift": shift,
        "shift_id": shift_id,
        "id": shift_id,
        "code": shift["code"],
        "shift_code": shift["code"],
        "title": shift["title"],
        "status": shift["status"],
        "is_current": shift["is_current"],
        "quota": shift["recheck_quota"],
        "recheck_quota": shift["recheck_quota"],
        "limits": {
            "mean_limit_mm": shift["mean_limit_mm"],
            "screen_limit_mm": shift["screen_limit_mm"],
        },
        "recheck_list": recheck_list,
        "rechecks": recheck_list,
        "recheck_roster": recheck_list,
        "issuance_records": issuances,
        "issuances": issuances,
        "records": issuances,
        "sign_records": issuances,
        "screens": screens,
        "counts": counts,
        "metrics": metrics,
        "completed": shift["status"] == "completed",
    }


def recheck_reading(conn, ref: str) -> dict[str, Any]:
    board = readback(conn, ref)
    return {
        "shift_code": board["shift_code"],
        "code": board["code"],
        "quota": board["quota"],
        "recheck_quota": board["recheck_quota"],
        "count": len(board["recheck_list"]),
        "recheck_list": board["recheck_list"],
        "rechecks": board["recheck_list"],
    }


def issuance_reading(conn, ref: str) -> dict[str, Any]:
    board = readback(conn, ref)
    return {
        "shift_code": board["shift_code"],
        "code": board["code"],
        "count": len(board["issuance_records"]),
        "issuance_records": board["issuance_records"],
        "issuances": board["issuance_records"],
        "records": board["issuance_records"],
        "counts": board["counts"],
        "metrics": board["metrics"],
    }


def metrics_reading(conn, ref: str) -> dict[str, Any]:
    board = readback(conn, ref)
    return {"shift_code": board["shift_code"], "code": board["code"],
            "counts": board["counts"], "metrics": board["metrics"],
            "status": board["status"], "completed": board["completed"]}


def new_run_key() -> str:
    return f"RUN-{uuid4().hex[:12].upper()}"
