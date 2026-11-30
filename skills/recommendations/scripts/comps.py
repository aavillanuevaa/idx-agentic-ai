"""Week 7 — comp validation: is a listing's price supported by recent sales?

Handbook validate_with_comps(): average $/sq ft of recent residential sales in
the same city with living area within ±20%, times the listing's sq ft, compared
with its list price.

Changes from the handbook version (and why):
  * The 6-month window ends at the newest *valid* CloseDate in the data, not
    CURDATE() — the sold data stops in Sep 2026, so "last 6 months from today"
    would find almost nothing. Junk future dates (e.g. 2072) are excluded.
  * Uses the MEDIAN $/sq ft (one $20M sale can wreck an average); the average is
    still reported.
  * Prefers comps of the same property subtype (condo vs house) when there are
    at least MIN_SAME_TYPE of them.
  * Ignores bad rows: ClosePrice < $10k, LivingArea < 200.
"""
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "property-search" / "scripts"))
from db import query  # noqa: E402

WINDOW_MONTHS = 6
SQFT_BAND = 0.20
MIN_COMPS = 3
MIN_SAME_TYPE = 5
IN_LINE_PCT = 5.0

_window_cache: tuple[str, str] | None = None
_city_cache: dict[str, list[dict]] = {}


def comp_window() -> tuple[str, str]:
    global _window_cache
    if _window_cache is None:
        last = query("SELECT MAX(CloseDate) AS d FROM california_sold WHERE CloseDate <= %s",
                     (date.today().isoformat(),))[0]["d"]
        end = date.fromisoformat(last)
        start = end - timedelta(days=round(WINDOW_MONTHS * 30.44))
        _window_cache = (start.isoformat(), end.isoformat())
    return _window_cache


def _city_sales(city: str) -> list[dict]:
    """All usable residential sales for a city in the window (cached per run)."""
    if city not in _city_cache:
        start, end = comp_window()
        _city_cache[city] = query(
            "SELECT ClosePrice, LivingArea, PropertySubType FROM california_sold "
            "WHERE City = %s AND PropertyType = 'Residential' AND CloseDate BETWEEN %s AND %s "
            "AND ClosePrice >= 10000 AND LivingArea >= 200",
            (city, start, end),
        )
    return _city_cache[city]


def delta_label(delta_pct: float) -> str:
    if delta_pct > IN_LINE_PCT:
        return "above comps"
    if delta_pct < -IN_LINE_PCT:
        return "below comps"
    return "in line with comps"


def validate_with_comps(city: str, sqft: float | None, price: float | None,
                        prop_type: str | None = None) -> dict:
    if not city or not sqft or not price or sqft < 200:
        return {"status": "no_data", "reason": "listing is missing city, sq ft, or price"}

    lo, hi = sqft * (1 - SQFT_BAND), sqft * (1 + SQFT_BAND)
    in_band = [s for s in _city_sales(city) if lo <= s["LivingArea"] <= hi]
    same_type = [s for s in in_band if prop_type and s["PropertySubType"] == prop_type]
    comps, basis = (same_type, prop_type) if len(same_type) >= MIN_SAME_TYPE else (in_band, "all residential")

    start, end = comp_window()
    base = {"compCount": len(comps), "compBasis": basis, "sqftRange": [round(lo), round(hi)],
            "window": f"{start} to {end}"}
    if len(comps) < MIN_COMPS:
        return {"status": "insufficient_comps", **base,
                "reason": f"only {len(comps)} comparable sales in {city}"}

    ppsf = [s["ClosePrice"] / s["LivingArea"] for s in comps]
    med = statistics.median(ppsf)
    comp_price = med * sqft
    delta = (price - comp_price) / comp_price * 100
    return {
        "status": "ok",
        **base,
        "medianCompPricePerSqft": round(med),
        "avgCompPricePerSqft": round(statistics.mean(ppsf)),
        "compPrice": round(comp_price),
        "listPrice": round(price),
        "deltaPct": round(delta, 1),
        "assessment": delta_label(delta),
    }
