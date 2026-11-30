#!/usr/bin/env python3
"""Week 5 — market statistics from california_sold (sold comps) + rets_property (inventory).

Answers questions like "Is now a good time to buy in San Diego?" or
"What's the average price per sq ft in Pasadena?" with numbers from the data.

Usage (run with the venv python):
    market_stats.py "Pasadena"                      # one city
    market_stats.py "92618"                         # one ZIP code
    market_stats.py "Irvine" "Pasadena"             # compare several (max 5)
    market_stats.py "San Diego" --type condo        # condo | townhouse | single family
    market_stats.py --top 10 --by price_per_sqft    # city leaderboard

Prints JSON. Every number is computed from the database; nothing is estimated.

Data-quality rules (california_sold has some junk rows):
  * CloseDate is a VARCHAR; rows dated in the future (e.g. 2072) are ignored.
  * ClosePrice < $10,000 is ignored (data-entry errors).
  * List-to-close ratio only uses rows where 0.5 <= close/list <= 1.5.
  * Price per sq ft only uses rows with LivingArea >= 200.
  * Medians are reported alongside averages because a few $50M+ sales
    distort averages badly.
"""
import argparse
import json
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

# Reuse the MySQL layer (and its .env handling) from the property-search skill.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "property-search" / "scripts"))
from db import query  # noqa: E402

TYPE_ALIASES = {
    "single family": "SingleFamilyResidence", "single-family": "SingleFamilyResidence",
    "sfr": "SingleFamilyResidence", "house": "SingleFamilyResidence",
    "singlefamilyresidence": "SingleFamilyResidence",
    "condo": "Condominium", "condos": "Condominium", "condominium": "Condominium",
    "townhouse": "Townhouse", "townhome": "Townhouse", "townhouses": "Townhouse",
}
TOP_SORTS = {
    "sold_count": "sold_count DESC",
    "price": "avg_close_price DESC",
    "price_per_sqft": "avg_price_per_sqft DESC",
    "dom": "avg_dom ASC",
    "list_to_close": "list_to_close_pct DESC",
}
MIN_PRICE = 10_000
MIN_SQFT = 200
MAX_TARGETS = 5


# ---------------------------------------------------------------- helpers

def _median(xs):
    return round(statistics.median(xs)) if xs else None


def _mean(xs, nd=0):
    if not xs:
        return None
    v = sum(xs) / len(xs)
    return round(v, nd) if nd else round(v)


def _pct(a, b):
    return round((a - b) / b * 100, 1) if a is not None and b else None


def _data_window(months: int) -> tuple[str, str, str, str]:
    """Anchor the window on the newest *valid* close date, not on today.

    The handbook queries use CURDATE(), which silently returns nothing (or
    partial data) when the dataset is older than the window. Anchoring on
    MAX(CloseDate) means "the last N months the data actually covers".
    """
    today = date.today().isoformat()
    row = query(
        "SELECT MIN(CloseDate) AS first_d, MAX(CloseDate) AS last_d FROM california_sold "
        "WHERE CloseDate <= %s AND CloseDate >= '1990-01-01'",
        (today,),
    )[0]
    end = date.fromisoformat(row["last_d"])
    start = end - timedelta(days=round(months * 30.44))
    return start.isoformat(), end.isoformat(), row["first_d"], row["last_d"]


def _type_value(raw: str | None) -> str | None:
    if not raw:
        return None
    return TYPE_ALIASES.get(raw.strip().lower(), raw)


# ---------------------------------------------------------------- one location

def location_stats(target: str, months: int, prop_type: str | None) -> dict:
    is_zip = target.strip().isdigit() and len(target.strip()) == 5
    target = target.strip()
    win_start, win_end, data_first, data_last = _data_window(months)

    loc_sql = "PostalCode = %s" if is_zip else "City = %s"
    sql = (
        "SELECT City, CloseDate, ClosePrice, ListPrice, OriginalListPrice, "
        "LivingArea, DaysOnMarket, PropertySubType "
        "FROM california_sold "
        f"WHERE {loc_sql} AND PropertyType = 'Residential' "
        "AND CloseDate BETWEEN %s AND %s AND ClosePrice >= %s"
    )
    params = [target, win_start, win_end, MIN_PRICE]
    if prop_type:
        sql += " AND PropertySubType = %s"
        params.append(prop_type)
    rows = query(sql, tuple(params))

    label = target
    if rows and not is_zip:
        label = rows[0]["City"]  # use the database's spelling/casing

    result = {
        "location": label,
        "locationType": "zip" if is_zip else "city",
        "propertyType": prop_type or "all residential",
    }

    if not rows:
        result["soldCount"] = 0
        result["error"] = f"No residential sales found for '{target}' in the data."
        if not is_zip:
            like = query(
                "SELECT City, COUNT(*) AS n FROM california_sold WHERE City LIKE %s "
                "GROUP BY City ORDER BY n DESC LIMIT 5",
                (f"%{target[:5]}%",),
            )
            result["didYouMean"] = [r["City"] for r in like]
        return result

    closes = [r["ClosePrice"] for r in rows]
    ppsf = [r["ClosePrice"] / r["LivingArea"] for r in rows
            if r["LivingArea"] and r["LivingArea"] >= MIN_SQFT]
    dom = [r["DaysOnMarket"] for r in rows if r["DaysOnMarket"] is not None and r["DaysOnMarket"] >= 0]
    ratios = [r["ClosePrice"] / r["ListPrice"] for r in rows
              if r["ListPrice"] and 0.5 <= r["ClosePrice"] / r["ListPrice"] <= 1.5]
    orig_ratios = [r["ClosePrice"] / r["OriginalListPrice"] for r in rows
                   if r["OriginalListPrice"] and 0.5 <= r["ClosePrice"] / r["OriginalListPrice"] <= 1.5]

    actual_first = min(r["CloseDate"] for r in rows)
    actual_last = max(r["CloseDate"] for r in rows)
    span_days = (date.fromisoformat(actual_last) - date.fromisoformat(actual_first)).days + 1
    months_covered = round(span_days / 30.44, 1)

    result["coverage"] = {
        "from": actual_first,
        "to": actual_last,
        "monthsCovered": months_covered,
        "requestedMonths": months,
    }
    if months_covered < months - 0.5:
        result["coverage"]["note"] = (
            f"Sold data only covers {data_first} to {data_last}, so this is a "
            f"{months_covered}-month view, not {months} months. Year-over-year "
            "comparison is not possible with this dataset."
        )

    result["soldCount"] = len(rows)
    if len(rows) < 20:
        result["lowSample"] = True
    result["prices"] = {
        "medianClosePrice": _median(closes),
        "avgClosePrice": _mean(closes),
        "medianPricePerSqft": _median(ppsf),
        "avgPricePerSqft": _mean(ppsf),
    }
    result["speed"] = {
        "medianDaysOnMarket": _median(dom),
        "avgDaysOnMarket": _mean(dom, 1),
        "pctSoldWithin14Days": round(sum(d <= 14 for d in dom) / len(dom) * 100, 1) if dom else None,
    }
    result["negotiation"] = {
        "listToClosePct": round(statistics.mean(ratios) * 100, 1) if ratios else None,
        "pctSoldOverAsking": round(sum(r > 1.0 for r in ratios) / len(ratios) * 100, 1) if ratios else None,
        "pctSoldUnderAsking": round(sum(r < 1.0 for r in ratios) / len(ratios) * 100, 1) if ratios else None,
        "closeVsOriginalListPct": round(statistics.mean(orig_ratios) * 100, 1) if orig_ratios else None,
    }

    # ---- month-by-month trend
    by_month = defaultdict(list)
    for r in rows:
        by_month[r["CloseDate"][:7]].append(r)
    trend = []
    prev_med = None
    for m in sorted(by_month):
        mr = by_month[m]
        m_close = [r["ClosePrice"] for r in mr]
        m_ppsf = [r["ClosePrice"] / r["LivingArea"] for r in mr
                  if r["LivingArea"] and r["LivingArea"] >= MIN_SQFT]
        m_dom = [r["DaysOnMarket"] for r in mr if r["DaysOnMarket"] is not None and r["DaysOnMarket"] >= 0]
        first_day, last_day = min(r["CloseDate"] for r in mr), max(r["CloseDate"] for r in mr)
        partial = m == data_first[:7] or m == data_last[:7]
        med = _median(m_close)
        trend.append({
            "month": m,
            "sales": len(mr),
            "medianClosePrice": med,
            "medianPricePerSqft": _median(m_ppsf),
            "medianDaysOnMarket": _median(m_dom),
            "medianPriceChangePct": _pct(med, prev_med),
            "partialMonth": partial,
        })
        prev_med = med
    result["monthlyTrend"] = trend

    full = [t for t in trend if not t["partialMonth"] and t["sales"] >= 5]
    if len(full) >= 2:
        a, b = full[0], full[-1]
        result["trendSummary"] = {
            "compares": f"{a['month']} vs {b['month']} (full months only)",
            "medianPriceChangePct": _pct(b["medianClosePrice"], a["medianClosePrice"]),
            "pricePerSqftChangePct": _pct(b["medianPricePerSqft"], a["medianPricePerSqft"]),
            "domChange": (b["medianDaysOnMarket"] - a["medianDaysOnMarket"])
            if a["medianDaysOnMarket"] is not None and b["medianDaysOnMarket"] is not None else None,
            "salesVolumeChangePct": _pct(b["sales"], a["sales"]),
            "note": "Price per sq ft is the better trend signal; median price also moves "
                    "when the mix of homes selling changes.",
        }

    # ---- inventory from active listings
    inv_sql = ("SELECT L_SystemPrice AS price, LM_Int2_3 AS sqft FROM rets_property "
               "WHERE L_Status = 'Active' AND " + ("L_Zip = %s" if is_zip else "L_City = %s"))
    inv_params = [target]
    if prop_type:
        inv_sql += " AND L_Type_ = %s"
        inv_params.append(prop_type)
    active = query(inv_sql, tuple(inv_params))
    act_prices = [a["price"] for a in active if a["price"]]
    act_ppsf = [a["price"] / a["sqft"] for a in active if a["price"] and a["sqft"] and a["sqft"] >= MIN_SQFT]
    monthly_sales = len(rows) / months_covered if months_covered else None
    mos = round(len(active) / monthly_sales, 1) if monthly_sales else None
    result["inventory"] = {
        "activeListings": len(active),
        "avgSalesPerMonth": round(monthly_sales, 1) if monthly_sales else None,
        "monthsOfSupply": mos,
        "medianActiveListPrice": _median(act_prices),
        "medianActiveListPricePerSqft": _median(act_ppsf),
        "askingVsSoldPricePerSqftPct": _pct(_median(act_ppsf), result["prices"]["medianPricePerSqft"]),
    }

    # ---- plain-language signals (descriptive, not advice)
    signals = []
    if mos is not None:
        if mos < 3:
            signals.append(f"Low supply ({mos} months of inventory) — typical of a seller's market.")
        elif mos <= 6:
            signals.append(f"Balanced supply ({mos} months of inventory).")
        else:
            signals.append(f"High supply ({mos} months of inventory) — typical of a buyer's market.")
    ltc = result["negotiation"]["listToClosePct"]
    if ltc is not None:
        if ltc >= 100:
            signals.append(f"Homes close at {ltc}% of list on average — little room to negotiate.")
        elif ltc >= 97:
            signals.append(f"Homes close at {ltc}% of list — modest negotiating room.")
        else:
            signals.append(f"Homes close at {ltc}% of list — buyers are negotiating meaningful discounts.")
    md = result["speed"]["medianDaysOnMarket"]
    if md is not None:
        signals.append(f"Median home sells in {md} days.")
    ts = result.get("trendSummary")
    if ts and ts["pricePerSqftChangePct"] is not None:
        direction = "up" if ts["pricePerSqftChangePct"] > 0 else "down"
        signals.append(f"Price per sq ft is {direction} {abs(ts['pricePerSqftChangePct'])}% "
                       f"from {ts['compares'].split(' (')[0].replace(' vs ', ' to ')}.")
    result["signals"] = signals
    return result


# ---------------------------------------------------------------- leaderboard

def top_cities(n: int, by: str, months: int, prop_type: str | None) -> dict:
    """Handbook 'City Market Summary' query, made date-safe and junk-tolerant."""
    win_start, win_end, data_first, data_last = _data_window(months)
    sql = f"""
        SELECT City,
               COUNT(*) AS sold_count,
               ROUND(AVG(ClosePrice), 0) AS avg_close_price,
               ROUND(AVG(CASE WHEN LivingArea >= {MIN_SQFT} THEN ClosePrice / LivingArea END), 0)
                   AS avg_price_per_sqft,
               ROUND(AVG(CASE WHEN DaysOnMarket >= 0 THEN DaysOnMarket END), 1) AS avg_dom,
               ROUND(AVG(CASE WHEN ClosePrice / NULLIF(ListPrice, 0) BETWEEN 0.5 AND 1.5
                              THEN ClosePrice / ListPrice END) * 100, 1) AS list_to_close_pct
        FROM california_sold
        WHERE PropertyType = 'Residential'
          AND CloseDate BETWEEN %s AND %s
          AND ClosePrice >= %s
    """
    params = [win_start, win_end, MIN_PRICE]
    if prop_type:
        sql += " AND PropertySubType = %s"
        params.append(prop_type)
    sql += f" GROUP BY City HAVING sold_count >= 30 ORDER BY {TOP_SORTS[by]} LIMIT %s"
    params.append(n)
    rows = query(sql, tuple(params))
    for r in rows:
        for k, v in r.items():
            if k != "City" and v is not None:
                r[k] = float(v)
    return {
        "leaderboard": rows,
        "rankedBy": by,
        "propertyType": prop_type or "all residential",
        "coverage": {"from": data_first, "to": data_last},
        "note": "Cities with fewer than 30 sales in the window are excluded. "
                "These are averages (SQL); use a single-city lookup for medians.",
    }


# ---------------------------------------------------------------- CLI

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="*", help="city names or 5-digit ZIP codes")
    ap.add_argument("--type", help="condo | townhouse | single family")
    ap.add_argument("--months", type=int, default=12)
    ap.add_argument("--top", type=int, help="city leaderboard size (max 25)")
    ap.add_argument("--by", choices=list(TOP_SORTS), default="sold_count")
    args = ap.parse_args()
    prop_type = _type_value(args.type)

    if args.top:
        out = top_cities(min(args.top, 25), args.by, args.months, prop_type)
    elif not args.targets:
        out = {"error": "Give a city or ZIP, e.g. market_stats.py \"Pasadena\", or use --top 10."}
    elif len(args.targets) == 1:
        out = location_stats(args.targets[0], args.months, prop_type)
    else:
        out = {"comparison": [location_stats(t, args.months, prop_type)
                              for t in args.targets[:MAX_TARGETS]]}
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
