"""Canonical forty-screen shift dataset for the recheck-quota script.

The numbers are fixed so the acceptance story is reproducible:

* one shift ``SHIFT-C40`` with exactly 40 painted screens and quota 12;
* screen ``HP-2612-07`` is 95 g light cloth on a 200 cm long span; its
  shift forecast (21.80 mm) is 4.60 mm *below* the field recheck (26.40 mm),
  i.e. more than the 4 mm single-screen limit — it is forced onto the
  recheck list as priority 1;
* eleven further screens carry gaps between 2.92 and 3.80 mm and fill the
  remaining recheck slots;
* the last twenty-eight gaps stay within 0.30..2.50 mm, so issuing them on
  the V1 forecast leaves the batch mean absolute difference around 1 mm,
  comfortably inside the 3 mm batch limit.

Seeding is idempotent: once ``SHIFT-C40`` exists the seed touches nothing, so
re-running ``scripts.seed_demo`` preserves plans, quota lists and issuances.
"""
from decimal import Decimal
from random import Random

from domain.shift_planning import RECHECK_QUOTA, SCREEN_TOLERANCE_MM

SHIFT_CODE = "SHIFT-C40"
SHIFT_TITLE = "一班四十块画屏复描签发示范"
FORECAST_VERSION = "FCST-V1"

# The opening beat: 95 g light cloth, long span, forecast >4 mm low.
OUTLIER_CODE = "HP-2612-07"
OUTLIER_FABRIC_G = 95
OUTLIER_SPAN_CM = 200
OUTLIER_FORECAST_MM = Decimal("21.80")
OUTLIER_RECHECK_MM = Decimal("26.40")
OUTLIER_GAP_MM = Decimal("4.60")

# Eleven high-risk gaps that take recheck positions 2..12 (roster indices
# 1..6 and 8..12; the outlier occupies roster index 7).
HIGH_GAPS_BY_ROSTER_INDEX = {
    1: Decimal("3.80"),
    2: Decimal("3.62"),
    3: Decimal("3.48"),
    4: Decimal("3.31"),
    5: Decimal("3.17"),
    6: Decimal("3.05"),
    8: Decimal("3.70"),
    9: Decimal("3.55"),
    10: Decimal("3.27"),
    11: Decimal("3.10"),
    12: Decimal("2.92"),
}

SCREEN_COUNT = 40


def canonical_screens() -> list[dict]:
    """Return the forty deterministic screen records in roster order."""
    rng = Random(6230069)
    screens: list[dict] = []
    for index in range(1, SCREEN_COUNT + 1):
        code = f"HP-2612-{index:02d}"
        if index == 7:
            screens.append({
                "screen_code": code,
                "title": "95克轻布长跨度画屏",
                "fabric_g": OUTLIER_FABRIC_G,
                "span_cm": OUTLIER_SPAN_CM,
                "forecast_ref": FORECAST_VERSION,
                "forecast_mm": OUTLIER_FORECAST_MM,
                "recheck_mm": OUTLIER_RECHECK_MM,
            })
            continue

        fabric_g = rng.randint(50, 180)
        span_cm = rng.randint(80, 200)
        base = Decimal(str(round(
            12.0 + (span_cm - 80) * 0.16 + (fabric_g - 50) * 0.08 + rng.uniform(-0.6, 0.6),
            2,
        )))

        if index in HIGH_GAPS_BY_ROSTER_INDEX:
            gap = HIGH_GAPS_BY_ROSTER_INDEX[index]
        else:
            # Residual tier (roster 13..40): deterministic gaps in 0.30..2.50.
            gap = Decimal(f"{0.30 + ((index * 29) % 23) / 10:.2f}")

        forecast_low = index % 2 == 1  # odd roster screens: forecast under-reads
        if forecast_low:
            forecast = base
            recheck = (base + gap).quantize(Decimal("0.01"))
        else:
            recheck = base
            forecast = (base - gap).quantize(Decimal("0.01"))
            if forecast < 0:  # pragma: no cover - base is always well above gap
                forecast = Decimal("0.00")

        screens.append({
            "screen_code": code,
            "title": f"示范画屏 {index:02d}",
            "fabric_g": fabric_g,
            "span_cm": span_cm,
            "forecast_ref": FORECAST_VERSION,
            "forecast_mm": forecast.quantize(Decimal("0.01")),
            "recheck_mm": recheck.quantize(Decimal("0.01")),
        })
    return screens


def seed_shift_batch(conn) -> bool:
    """Insert the canonical shift and its forty screens.

    Returns ``True`` when the seed was installed, ``False`` when the shift
    already existed (repeat seed preserves all run records).
    """
    existing = conn.execute(
        "SELECT id FROM screen_shifts WHERE code=%s", (SHIFT_CODE,),
    ).fetchone()
    if existing is not None:
        return False

    shift = conn.execute(
        """INSERT INTO screen_shifts
               (code,title,shift_date,screen_count,recheck_quota,mean_limit_mm,
                screen_limit_mm,is_current,status,created_by)
           VALUES (%s,%s,CURRENT_DATE,%s,%s,3.00,%s,true,'open','admin')
           RETURNING id""",
        (SHIFT_CODE, SHIFT_TITLE, SCREEN_COUNT, RECHECK_QUOTA, SCREEN_TOLERANCE_MM),
    ).fetchone()
    shift_id = shift["id"]

    for screen in canonical_screens():
        conn.execute(
            """INSERT INTO shift_screens
                   (shift_id,screen_code,title,fabric_g,span_cm,
                    forecast_ref,forecast_mm,recheck_mm)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (shift_id, screen["screen_code"], screen["title"], screen["fabric_g"],
             screen["span_cm"], screen["forecast_ref"], screen["forecast_mm"],
             screen["recheck_mm"]),
        )
        conn.execute(
            """INSERT INTO screen_forecast_versions
                   (shift_id,screen_code,version,forecast_mm,source,created_by)
               VALUES (%s,%s,%s,%s,'shift-forecast','admin')
               ON CONFLICT (shift_id,screen_code,version) DO NOTHING""",
            (shift_id, screen["screen_code"], screen["forecast_ref"], screen["forecast_mm"]),
        )
    return True
