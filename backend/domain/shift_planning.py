"""Pure shift-batch recheck ranking and issuance planning.

The shift walks forty painted screens in one shift.  Only ``quota`` (twelve by
the demo rules) can receive a physical field re-trace; every other screen is
issued on the shift forecast.  A screen whose forecast misses the field
recheck by more than ``tolerance_mm`` (four millimetres in the script) is
over-limit and must occupy a recheck slot; an over-limit screen that still
cannot be rechecked is blocked from signing.

The ranking is a deterministic risk order: screens with a known field
reference are ranked by the absolute forecast/recheck gap, screens without a
reference fall back to forecast magnitude.  Selecting the largest risks first
minimises the residual forecast error of the screens issued on forecast and
keeps the batch mean absolute difference at or below ``mean_limit_mm``
(three millimetres).

This module is intentionally free of database and web dependencies so the
forty-screen ordering can be timed and tested in isolation.
"""
from __future__ import annotations

import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable

SHIFT_SCREEN_COUNT = 40
RECHECK_QUOTA = 12
BATCH_MEAN_LIMIT_MM = Decimal("3.00")
SCREEN_TOLERANCE_MM = Decimal("4.00")
SORT_BUDGET_SECONDS = 8.0
MM_QUANTUM = Decimal("0.001")

D = Decimal


def mm(value: Any) -> Decimal | None:
    """Coerce a numeric-like value to a quantised Decimal millimetre value."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def quantise(value: Decimal | float | int | None, quantum: Decimal = MM_QUANTUM) -> Decimal | None:
    if value is None:
        return None
    return mm(value).quantize(quantum, rounding=ROUND_HALF_UP)


def absolute_gap(forecast_mm: Any, recheck_mm: Any) -> Decimal | None:
    forecast, recheck = mm(forecast_mm), mm(recheck_mm)
    if forecast is None or recheck is None:
        return None
    return abs(forecast - recheck)


def _screen_code(screen: dict[str, Any]) -> str:
    return str(screen.get("screen_code") or screen.get("code") or screen.get("id") or "").strip()


def rank_screens(
    screens: Iterable[dict[str, Any]],
    quota: int = RECHECK_QUOTA,
    tolerance_mm: Decimal = SCREEN_TOLERANCE_MM,
) -> dict[str, Any]:
    """Return the deterministic recheck priority order for the batch.

    The timed ``order`` list contains every screen with its ranking fields;
    ``recheck_order`` is the ordered list of the ``quota`` selected codes
    (position 1 is the highest recheck priority).  The whole sort over forty
    screens is expected to take milliseconds; the caller checks the
    eight-second budget.
    """
    started = time.perf_counter()
    rows = list(screens)
    tolerance = mm(tolerance_mm) or SCREEN_TOLERANCE_MM

    ranked: list[dict[str, Any]] = []
    for index, screen in enumerate(rows):
        code = _screen_code(screen)
        forecast = mm(screen.get("forecast_mm", screen.get("forecast")))
        recheck = mm(screen.get("recheck_mm", screen.get("recheck", screen.get("actual_mm"))))
        gap = absolute_gap(forecast, recheck)
        over_limit = gap is not None and gap > tolerance
        # Known discrepancy is the strongest risk signal; without a field
        # reference the forecast magnitude is the available risk proxy.
        risk = gap if gap is not None else (forecast or Decimal("0"))
        ranked.append({
            "screen_code": code,
            "roster_index": index,
            "fabric_g": screen.get("fabric_g"),
            "span_cm": screen.get("span_cm"),
            "forecast_ref": screen.get("forecast_ref", screen.get("version")),
            "forecast_mm": forecast,
            "recheck_mm": recheck,
            "gap_mm": quantise(gap),
            "risk_mm": quantise(risk),
            "risk_score": float(risk),
            "over_limit": bool(over_limit),
        })

    over = [r for r in ranked if r["over_limit"]]
    normal = [r for r in ranked if not r["over_limit"]]
    # Over-limit screens are forced to the front; within each group the
    # largest risk first, with the code as a stable tie-breaker.
    over.sort(key=lambda r: (-r["risk_mm"] if r["risk_mm"] is not None else Decimal(0), r["screen_code"]))
    normal.sort(key=lambda r: (-r["risk_mm"] if r["risk_mm"] is not None else Decimal(0), r["screen_code"]))
    priority = over + normal

    selected_codes: list[str] = []
    for position, row in enumerate(priority[: max(0, quota)], start=1):
        row["selected"] = True
        row["position"] = position
        selected_codes.append(row["screen_code"])
    for row in priority[max(0, quota):]:
        row["selected"] = False
        row["position"] = None
    # Roster-level rank (1..N by priority) for debugging/readback.
    for rank, row in enumerate(priority, start=1):
        row["priority_rank"] = rank

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "order": priority,
        "recheck_order": selected_codes,
        "over_limit_codes": [r["screen_code"] for r in over],
        "sort_elapsed_ms": round(elapsed_ms, 3),
        "sort_budget_seconds": SORT_BUDGET_SECONDS,
        "within_sort_budget": elapsed_ms / 1000.0 <= SORT_BUDGET_SECONDS,
    }


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return quantise(sum(values, Decimal(0)) / Decimal(len(values)))


def plan_shift(
    screens: Iterable[dict[str, Any]],
    *,
    quota: int = RECHECK_QUOTA,
    mean_limit_mm: Decimal = BATCH_MEAN_LIMIT_MM,
    tolerance_mm: Decimal = SCREEN_TOLERANCE_MM,
) -> dict[str, Any]:
    """Build the full ranking, per-screen issuance decisions and batch KPI."""
    started = time.perf_counter()
    screens = list(screens)
    mean_limit = mm(mean_limit_mm) or BATCH_MEAN_LIMIT_MM
    tolerance = mm(tolerance_mm) or SCREEN_TOLERANCE_MM
    ranking = rank_screens(screens, quota=quota, tolerance_mm=tolerance)
    by_code = {row["screen_code"]: row for row in ranking["order"]}

    decisions: dict[str, dict[str, Any]] = {}
    all_errors: list[Decimal] = []
    forecast_errors: list[Decimal] = []
    signed_count = 0
    blocked_codes: list[str] = []

    for screen in screens:
        code = _screen_code(screen)
        row = by_code.get(code)
        forecast = mm(screen.get("forecast_mm", screen.get("forecast")))
        recheck = mm(screen.get("recheck_mm", screen.get("recheck", screen.get("actual_mm"))))
        gap = absolute_gap(forecast, recheck)
        selected = bool(row and row["selected"])

        if selected:
            if recheck is None:
                action, basis, issued = "recheck", "recheck", None
                reason = "Awaiting the field re-trace measurement"
            else:
                action, basis, issued = "recheck", "recheck", quantise(recheck)
                reason = "Listed for field re-trace; issued on the recheck value"
        elif gap is not None and gap > tolerance:
            action, basis, issued = "blocked", None, None
            reason = (
                f"Forecast misses field recheck by {quantise(gap)} mm, "
                f"over the {quantise(tolerance)} mm single-screen limit; "
                "no recheck slot is available"
            )
            blocked_codes.append(code)
        else:
            action, basis, issued = "forecast", "forecast", quantise(forecast)
            reason = "Outside the recheck quota; issued on the shift forecast"

        decisions[code] = {
            "screen_code": code,
            "action": action,
            "basis": basis,
            "issued_mm": issued,
            "forecast_mm": quantise(forecast),
            "recheck_mm": quantise(recheck),
            "gap_mm": quantise(gap),
            "selected": selected,
            "position": row["position"] if row else None,
            "reason": reason,
        }

        if issued is not None and recheck is not None:
            error = abs(issued - recheck)
            all_errors.append(error)
            signed_count += 1
            if basis == "forecast":
                forecast_errors.append(error)

    mean_all = _mean(all_errors)
    mean_forecast = _mean(forecast_errors)
    max_gap = quantise(max(all_errors)) if all_errors else None
    over_limit_codes = ranking["over_limit_codes"]
    quota_overflow = len(over_limit_codes) > quota
    kpi_ok = mean_all is not None and mean_all <= mean_limit

    metrics = {
        "screen_count": len(screens),
        "recheck_quota": quota,
        "recheck_count": len(ranking["recheck_order"]),
        "signed_count": signed_count,
        "forecast_issue_count": len(forecast_errors),
        "blocked_count": len(blocked_codes),
        "evaluated_count": len(all_errors),
        "mean_abs_diff_mm": mean_all,
        "batch_mean_diff_mm": mean_all,
        "mean_abs_diff_all_mm": mean_all,
        "forecast_mean_abs_diff_mm": mean_forecast,
        "mean_limit_mm": quantise(mean_limit),
        "max_abs_diff_mm": max_gap,
        "within_mean_limit": bool(kpi_ok),
        "over_limit_codes": over_limit_codes,
        "blocked_codes": blocked_codes,
        "quota_overflow": quota_overflow,
        "sort_elapsed_ms": ranking["sort_elapsed_ms"],
        "within_sort_budget": ranking["within_sort_budget"],
    }
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "quota": quota,
        "tolerance_mm": quantise(tolerance),
        "mean_limit_mm": quantise(mean_limit),
        "recheck_list": [
            {
                "position": row["position"],
                "screen_code": row["screen_code"],
                "fabric_g": row["fabric_g"],
                "span_cm": row["span_cm"],
                "forecast_ref": row["forecast_ref"],
                "forecast_mm": row["forecast_mm"],
                "recheck_mm": row["recheck_mm"],
                "gap_mm": row["gap_mm"],
                "risk_score": row["risk_score"],
                "over_limit": row["over_limit"],
            }
            for row in ranking["order"] if row["selected"]
        ],
        "rankings": ranking["order"],
        "recheck_order": ranking["recheck_order"],
        "decisions": decisions,
        "metrics": metrics,
        "feasible": not quota_overflow and kpi_ok and not blocked_codes,
        "sort_elapsed_ms": ranking["sort_elapsed_ms"],
        "elapsed_ms": round(elapsed_ms, 3),
    }
