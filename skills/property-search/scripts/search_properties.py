#!/usr/bin/env python3
"""Conversational property search over rets_property (Weeks 2-4).

Each call handles ONE user message. Filters from earlier messages in the same
session are remembered, so a conversation like

    "Find homes in Irvine"  ->  "Under $1.2M"  ->  "Single family, 3+ beds"

refines one search instead of starting over each time.

Usage:
    venv\\Scripts\\python.exe search_properties.py "<user message>" [--session ID]
        [--page N] [--limit N] [--reset] [--no-questions]

    (Old form `search_properties.py "<text>" [page] [limit]` still works.)

Prints JSON:
{
  "sessionId": "...",
  "understood": {...}        # what THIS message added/changed
  "filters": {...}           # the full active search after merging with the session
  "changed": [...], "sort": "price_asc", "page": 1,
  "status": "results" | "need_info",
  "question": "...",         # only when status == need_info: ask the user this, verbatim
  "totalMatches": 156, "showing": "1-10",
  "results": [...],          # rows (empty list if none)
  "suggestions": [...]       # optional refinements the agent may offer
}
Requires mysql-connector-python (venv) — run with the venv's python.exe.
"""
import argparse
import json
import sys

from db import count_active_listings, search_active_listings
from parse_query import FILTER_KEYS, parse_property_query
from session import clear_session, get_session, merge_filters, update_session

TYPE_LABELS = {
    "SingleFamilyResidence": "single family",
    "Condominium": "condo",
    "Townhouse": "townhouse",
}


def _parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("message")
    ap.add_argument("legacy_page", nargs="?", type=int)   # backwards compatible
    ap.add_argument("legacy_limit", nargs="?", type=int)
    ap.add_argument("--session", default="default")
    ap.add_argument("--page", type=int)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--no-questions", action="store_true",
                    help="never ask follow-ups; just search with what we have")
    args = ap.parse_args(argv)
    if args.page is None:
        args.page = args.legacy_page
    if args.legacy_limit:
        args.limit = args.legacy_limit
    args.limit = max(1, min(args.limit, 50))  # safety rule: never more than 50 rows
    return args


def _follow_up(filters: dict, asked: list[str]) -> tuple[str | None, str | None]:
    """The handbook flow: get a city first, then a budget (asked once only)."""
    if not filters.get("city"):
        return "city", "Which city are you looking in?"
    if not filters.get("maxPrice") and "maxPrice" not in asked:
        return "maxPrice", f"What's your budget for {filters['city']}?"
    return None, None


def _suggestions(filters: dict, total: int) -> list[str]:
    tips = []
    if not filters.get("type"):
        tips.append("Ask whether they want a condo, townhouse, or single family home.")
    if not filters.get("beds"):
        tips.append("Ask how many bedrooms they need.")
    if total > 50:
        tips.append(f"{total} matches is a lot — offer to narrow it (pool, view, HOA cap, sq ft) "
                    "or sort it (newest, largest, most expensive).")
    if total == 0:
        loosen = [k for k in ("maxPrice", "beds", "baths", "sqft", "type", "pool", "hasView", "maxHoa")
                  if filters.get(k)]
        if loosen:
            tips.append("No matches — offer to relax one of: " + ", ".join(loosen) + ".")
    return tips


def main() -> None:
    args = _parse_args(sys.argv[1:])
    parsed = parse_property_query(args.message)

    if args.reset or parsed["reset"]:
        clear_session(args.session)
    session = get_session(args.session)

    filters, changed = merge_filters(session["filters"], parsed)
    sort = parsed["sort"] or session["sort"]

    # Paging: "show me more" -> next page; any new filter or sort -> back to page 1.
    if args.page:
        page = args.page
    elif parsed["nextPage"] and not changed:
        page = session["page"] + 1
    elif changed or sort != session["sort"]:
        page = 1
    else:
        page = session["page"]

    understood = {k: parsed[k] for k in FILTER_KEYS if parsed[k] is not None}
    for k in ("clear", "sort"):
        if parsed[k]:
            understood[k] = parsed[k]
    if parsed["nextPage"]:
        understood["nextPage"] = True

    out = {
        "sessionId": args.session,
        "understood": understood,
        "filters": {k: v for k, v in filters.items() if v is not None},
        "changed": changed,
        "sort": sort,
        "page": page,
    }

    asked = list(session["asked"])
    missing, question = (None, None) if args.no_questions else _follow_up(filters, asked)
    if missing:
        if missing not in asked:
            asked.append(missing)
        update_session(args.session, {
            "filters": filters, "sort": sort, "page": page, "asked": asked,
            "conversationStep": session["conversationStep"] + 1,
        })
        out.update({"status": "need_info", "question": question, "results": []})
        print(json.dumps(out, default=str))
        return

    total = count_active_listings(filters)
    results = search_active_listings(filters, page=page, limit=args.limit, sort=sort)
    # Once the user has seen listings without a budget (e.g. a mixed question, which skips
    # questions), don't interrupt a later refinement like "only 3+ beds" to ask for one.
    if results and not filters.get("maxPrice") and "maxPrice" not in asked:
        asked.append("maxPrice")
    first = (page - 1) * args.limit + 1 if results else 0
    last = first + len(results) - 1 if results else 0

    update_session(args.session, {
        "filters": filters, "sort": sort, "page": page, "asked": asked,
        "conversationStep": session["conversationStep"] + 1,
        "lastResults": [
            {"L_ListingID": r["L_ListingID"], "address": r["L_Address"], "city": r["L_City"],
             "price": r["price"], "beds": r["beds"], "baths": r["baths"], "sqft": r["sqft"]}
            for r in results
        ],
    })

    out.update({
        "status": "results",
        "totalMatches": total,
        "showing": f"{first}-{last}" if results else "0",
        "results": results,
        "suggestions": _suggestions(filters, total),
    })
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
