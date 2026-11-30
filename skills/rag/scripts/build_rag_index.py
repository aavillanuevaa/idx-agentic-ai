#!/usr/bin/env python3
"""Week 8 — build the RAG knowledge index.

Run this yourself from a terminal (not through the bot). Re-running is cheap:
only chunks whose text changed are re-embedded.

Sources indexed:
  skills/rag/sources/*.md          Primer, Trestle RESO field definitions, handbook schema reference
  idx/data/rag/sources/*.md        generated here: Week 5 market summaries, live MySQL schema
  idx/data/rag/extra/*.md|*.txt    anything else you want the assistant to know

Usage (from the idx folder, venv python):
    venv\\Scripts\\python.exe skills\\rag\\scripts\\build_rag_index.py
    venv\\Scripts\\python.exe skills\\rag\\scripts\\build_rag_index.py --cities "Irvine,Pasadena"
    venv\\Scripts\\python.exe skills\\rag\\scripts\\build_rag_index.py --no-db      # skip MySQL-derived docs
    venv\\Scripts\\python.exe skills\\rag\\scripts\\build_rag_index.py --status
    venv\\Scripts\\python.exe skills\\rag\\scripts\\build_rag_index.py --dry-run    # show chunks, no API calls
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import rag_core as rc

DEFAULT_CITIES = [
    "Los Angeles", "San Diego", "San Jose", "Irvine", "Long Beach",
    "Pasadena", "Newport Beach", "Santa Monica", "Riverside", "Anaheim",
]


def _money(v):
    return f"${v:,.0f}" if isinstance(v, (int, float)) else "n/a"


def _num(v, suffix=""):
    return f"{v}{suffix}" if v is not None else "n/a"


def city_summary(s: dict) -> str:
    """Turn market_stats.location_stats() JSON into a short prose report."""
    if not s.get("soldCount"):
        return ""
    cov, p, sp, ng = s.get("coverage", {}), s["prices"], s["speed"], s["negotiation"]
    inv = s.get("inventory", {})
    lines = [
        f"## {s['location']} housing market summary",
        "",
        f"Market summary for {s['location']}, California ({s['propertyType']}), computed from "
        f"{s['soldCount']:,} residential sales in california_sold that closed between "
        f"{cov.get('from')} and {cov.get('to')}.",
        f"- Median close price: {_money(p['medianClosePrice'])} (average {_money(p['avgClosePrice'])}).",
        f"- Median price per square foot: {_money(p['medianPricePerSqft'])}.",
        f"- Median days on market (DOM): {_num(sp['medianDaysOnMarket'])} days; "
        f"{_num(sp['pctSoldWithin14Days'], '%')} sold within 14 days.",
        f"- List-to-close ratio (ClosePrice / ListPrice, a.k.a. sale-to-list ratio): "
        f"{_num(ng['listToClosePct'], '%')}; {_num(ng['pctSoldOverAsking'], '%')} sold over asking, "
        f"{_num(ng['pctSoldUnderAsking'], '%')} under asking; close vs original list price "
        f"{_num(ng['closeVsOriginalListPct'], '%')}.",
    ]
    if inv:
        lines.append(f"- Active listings in rets_property: {inv.get('activeListings')}; about "
                     f"{_num(inv.get('avgSalesPerMonth'))} sales per month, so "
                     f"{_num(inv.get('monthsOfSupply'))} months of supply.")
    ts = s.get("trendSummary")
    if ts:
        lines.append(f"- Trend ({ts['compares']}): median price {_num(ts['medianPriceChangePct'], '%')}, "
                     f"price per sq ft {_num(ts['pricePerSqftChangePct'], '%')}.")
    for sig in s.get("signals", []):
        lines.append(f"- {sig}")
    if cov.get("note"):
        lines.append(f"- Coverage note: {cov['note']}")
    if s.get("lowSample"):
        lines.append("- Warning: fewer than 20 sales, so these numbers are not reliable.")
    return "\n".join(lines)


def write_market_summaries(cities: list[str]) -> Path | None:
    sys.path.insert(0, str(rc.SKILLS_DIR / "market-stats" / "scripts"))
    import market_stats as ms

    parts = [
        "# Week 5 Market Summaries (california_sold)",
        "",
        f"Generated {date.today().isoformat()} by the market-stats skill (Week 5). Every number is "
        "computed from california_sold sold comps and rets_property active listings over the most "
        "recent 12 months of data. Medians are preferred over averages because a few very expensive "
        "sales distort averages.",
    ]
    for city in cities:
        print(f"  market summary: {city}")
        text = city_summary(ms.location_stats(city, 12, None))
        if text:
            parts += ["", text]
        else:
            print(f"    (no sales found for {city}, skipped)")
    board = ms.top_cities(10, "price_per_sqft", 12, None)
    if board.get("leaderboard"):
        parts += ["", "## Most expensive California cities by average price per square foot", "",
                  f"Cities with at least 30 residential sales between {board['coverage']['from']} and "
                  f"{board['coverage']['to']}, ranked by average price per sq ft:"]
        for i, r in enumerate(board["leaderboard"], 1):
            parts.append(f"{i}. {r['City']}: {_money(r['avg_price_per_sqft'])}/sq ft, "
                         f"average close {_money(r['avg_close_price'])}, average DOM {r['avg_dom']}, "
                         f"list-to-close {r['list_to_close_pct']}% ({int(r['sold_count'])} sales)")
    rc.GENERATED_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    path = rc.GENERATED_SOURCES_DIR / "market_summaries.md"
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def write_live_schema() -> Path:
    """SHOW COLUMNS for both tables, so 'what columns are in X' uses the real table, not just the docs."""
    from db import query
    parts = ["# Live MySQL schema (SHOW COLUMNS)", "",
             f"Read from the IDX MySQL database on {date.today().isoformat()}. This is the exact, "
             "complete list of columns in each table."]
    for table in ("california_sold", "rets_property"):
        cols = query(f"SHOW COLUMNS FROM {table}")
        names = [c["Field"] for c in cols]
        parts += ["", f"## {table} — all {len(names)} columns (live database)", "",
                  f"The {table} table has {len(names)} columns: " + ", ".join(names) + "."]
        parts += ["", f"## {table} — column types (live database)", ""]
        parts += [f"- {c['Field']}: {c['Type']}" for c in cols]
    rc.GENERATED_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    path = rc.GENERATED_SOURCES_DIR / "live_schema.md"
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def status() -> None:
    try:
        _, meta = rc.load_index()
        print(json.dumps({"model": meta["model"], "dims": meta["dims"], "builtAt": meta["builtAt"],
                          "chunks": len(meta["chunks"]), "bySource": meta["sources"]}, indent=1))
    except rc.RagError as e:
        print(json.dumps({"error": str(e)}))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cities", help='comma-separated cities for the market summaries')
    ap.add_argument("--no-db", action="store_true", help="don't regenerate MySQL-derived docs")
    ap.add_argument("--rebuild", action="store_true", help="re-embed everything")
    ap.add_argument("--dry-run", action="store_true", help="print chunk stats, call nothing")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.status:
        status()
        return

    if not args.no_db and not args.dry_run:
        cities = [c.strip() for c in args.cities.split(",")] if args.cities else DEFAULT_CITIES
        try:
            print("Writing live schema ...")
            write_live_schema()
            print("Writing Week 5 market summaries ...")
            write_market_summaries(cities)
        except Exception as e:  # MySQL down: index what we have, keep old generated docs
            print(f"  ! MySQL step failed ({type(e).__name__}: {e}); using existing generated docs.",
                  file=sys.stderr)

    docs = rc.load_documents()
    chunks = rc.chunk_all(docs)
    if args.dry_run:
        from collections import Counter
        print(json.dumps({"documents": [d["file"] for d in docs],
                          "chunksBySource": Counter(c["source"] for c in chunks),
                          "avgChunkChars": round(sum(len(c["text"]) for c in chunks) / max(len(chunks), 1))},
                         indent=1))
        return
    try:
        result = rc.build_index(chunks, rebuild=args.rebuild)
    except rc.EmbeddingError as e:
        sys.exit(f"Embedding failed: {e}")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
