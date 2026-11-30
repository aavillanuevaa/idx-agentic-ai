#!/usr/bin/env python3
"""Week 6 — semantic property search.

Finds active listings whose *description* is closest in meaning to free text,
e.g. "charming craftsman with mountain views and character", even when the
listing never uses those exact words.

How it works:
  1. Hard facts in the text (city, price cap, beds, baths, type, pool, view...)
     are parsed with the Week 2 parser and applied as SQL filters, so
     "craftsman in Pasadena under $1.5M" never returns a $3M home in Irvine.
  2. The text is embedded with Gemini (RETRIEVAL_QUERY) and compared with the
     pre-built listing vectors by cosine similarity (a dot product, since all
     vectors are normalised).
  3. If the index doesn't cover the request (or Gemini is unreachable), it falls
     back to MySQL FULLTEXT keyword search on L_Remarks and says so.

Usage (venv python):
    semantic_search.py "<description>" [--top 5] [--session ID] [--no-filters]

Prints JSON. Results are saved to the session's lastResults so Week 7
("show me homes like #2") can use them.
"""
import argparse
import json
import re
import sys

import numpy as np

from embeddings import EmbeddingError, embed_query, load_index
from db import _active_where, query  # path added by embeddings.py
from parse_query import FILTER_KEYS, parse_property_query
from session import update_session

DETAIL_COLUMNS = (
    "L_ListingID, L_Address, L_City, L_Zip, L_SystemPrice AS price, L_Keyword2 AS beds, "
    "LM_Dec_3 AS baths, LM_Int2_3 AS sqft, L_Type_ AS type, YearBuilt, ArchitecturalStyle, "
    "View, PoolPrivateYN, DaysOnMarket, PhotoCount, AssociationFee, L_Remarks"
)


def _details(ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    ph = ",".join(["%s"] * len(ids))
    rows = query(f"SELECT {DETAIL_COLUMNS} FROM rets_property WHERE L_ListingID IN ({ph})", tuple(ids))
    return {r["L_ListingID"]: r for r in rows}


def _card(row: dict, **extra) -> dict:
    remarks = " ".join((row.pop("L_Remarks") or "").split())
    row["snippet"] = remarks[:220] + ("…" if len(remarks) > 220 else "")
    row.update(extra)
    return row


def _keyword_text(text: str, filters: dict) -> str:
    """Drop the parts already applied as SQL filters (city name, prices, numbers)
    so FULLTEXT ranks on descriptive words like 'craftsman', 'yard', 'remodeled'."""
    t = text
    if filters.get("city"):
        t = re.sub(re.escape(filters["city"]), " ", t, flags=re.IGNORECASE)
    t = re.sub(r"\$?[\d,.]+\s*(?:k|m|million)?\b", " ", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:in|under|below|with|and|a|an|the|for|homes?|house|bed(?:room)?s?|bath(?:room)?s?)\b",
               " ", t, flags=re.IGNORECASE)
    t = " ".join(t.split())
    return t or text


def keyword_search(text: str, filters: dict, top: int) -> list[dict]:
    text = _keyword_text(text, filters)
    where, params = _active_where(filters)
    sql = (f"SELECT {DETAIL_COLUMNS}, MATCH(L_Remarks) AGAINST (%s IN NATURAL LANGUAGE MODE) AS score"
           + where + " AND MATCH(L_Remarks) AGAINST (%s IN NATURAL LANGUAGE MODE)"
           " ORDER BY score DESC LIMIT %s")
    rows = query(sql, tuple([text] + params + [text, top]))
    return [_card(r, keywordScore=round(float(r.pop("score")), 2)) for r in rows]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("description")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--session", default="default")
    ap.add_argument("--no-filters", action="store_true",
                    help="ignore city/price/beds parsed from the text; rank purely by meaning")
    args = ap.parse_args()
    top = max(1, min(args.top, 20))

    parsed = parse_property_query(args.description)
    filters = {} if args.no_filters else {k: parsed[k] for k in FILTER_KEYS if parsed[k] is not None}

    out = {"query": args.description, "filtersApplied": filters, "sessionId": args.session}

    # Candidate set = active listings passing the hard filters (IDs only; cheap).
    where, params = _active_where(filters)
    candidate_ids = [r["L_ListingID"] for r in query("SELECT L_ListingID" + where, tuple(params))]
    out["activeMatchingFilters"] = len(candidate_ids)

    results: list[dict] = []
    if not candidate_ids:
        out.update(mode="none", results=[],
                   note="No active listings match the hard filters — try relaxing city/price/beds.")
        print(json.dumps(out, default=str))
        return

    vectors, meta = load_index()
    row_of = {lid: i for i, lid in enumerate(meta["ids"])}
    in_index = [lid for lid in candidate_ids if lid in row_of]
    out["searchedEmbedded"] = len(in_index)

    fallback_reason = None
    if not in_index:
        fallback_reason = ("None of the matching listings are in the semantic index yet"
                           + (f" (city: {filters['city']})" if filters.get("city") else "")
                           + ". Run build_index.py for that city to enable semantic search there.")
    else:
        try:
            q = embed_query(args.description)
            rows_idx = np.array([row_of[lid] for lid in in_index])
            sims = vectors[rows_idx] @ q
            k = min(top, len(in_index))
            best = np.argpartition(-sims, k - 1)[:k]
            best = best[np.argsort(-sims[best])]
            details = _details([in_index[i] for i in best])
            for i in best:
                lid = in_index[i]
                if lid in details:
                    results.append(_card(details[lid], similarity=round(float(sims[i]), 3)))
            out["mode"] = "semantic"
            out["model"] = meta.get("model")
            if len(in_index) < len(candidate_ids):
                out["coverageNote"] = (f"Only {len(in_index)} of {len(candidate_ids)} matching listings "
                                       "are embedded so far; results come from those.")
        except EmbeddingError as e:
            fallback_reason = f"Semantic search unavailable ({e})."

    if fallback_reason:
        results = keyword_search(args.description, filters, top)
        out["mode"] = "keyword"
        out["fallbackReason"] = fallback_reason

    for n, r in enumerate(results, 1):
        r["rank"] = n
    out["results"] = results

    # Remember these for Week 7 ("show me more like #2").
    update_session(args.session, {"lastResults": [
        {"L_ListingID": r["L_ListingID"], "address": r["L_Address"], "city": r["L_City"],
         "price": r["price"], "beds": r["beds"], "baths": r["baths"], "sqft": r["sqft"]}
        for r in results
    ], "lastSemanticQuery": args.description})

    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
