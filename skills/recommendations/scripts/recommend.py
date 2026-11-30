#!/usr/bin/env python3
"""Week 7 — hybrid recommendation engine with comp-validated pricing.

Given a listing the user likes, find the most similar ACTIVE listings and check
each one's price against recent sold comps.

Pick the target listing one of three ways:
    recommend.py --rank 2 --session ID       # "#2" from the user's last search results
    recommend.py --listing-id 12345678       # by MLS L_ListingID
    recommend.py --address "1098 Bresee"     # by (partial) street address
or just pass the user's words:  recommend.py "more like #2" --session ID

Scoring (handbook calculate_similarity_score, max 100):
    structured 60:  price diff <50k 20 | <150k 12 | <300k 5
                    same bedrooms 15
                    same city 15
                    sq ft diff <300 10 | <700 5
    semantic   40:  cosine(target embedding, candidate embedding) * 40

Candidate pool (prefilter, keeps it fast and relevant): active listings in the
same county and property type, priced within ±50% of the target, excluding the
target itself.

If the target's area isn't in the embedding index (or Gemini is unreachable),
it falls back to structured-only scoring, rescaled to 100, and says so.

Prints JSON. The recommendations are saved as the session's lastResults, so
"more like #1" works again on the new list.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "semantic-search" / "scripts"))
from embeddings import EmbeddingError, build_listing_text, embed_texts, load_index  # noqa: E402
from db import query  # noqa: E402  (path added by embeddings.py)
from session import get_session, update_session  # noqa: E402
from comps import validate_with_comps  # noqa: E402

COLUMNS = (
    "L_ListingID, L_Address, L_City, L_Zip, CountyOrParish, L_SystemPrice, L_Keyword2, "
    "LM_Dec_3, LM_Int2_3, L_Type_, YearBuilt, ArchitecturalStyle, View, PoolPrivateYN, "
    "DaysOnMarket, PhotoCount, AssociationFee, L_Remarks"
)
PRICE_BAND = 0.5
MIN_SEMANTIC_COVERAGE = 0.5   # share of same-city candidates that must be embedded


# ---------------------------------------------------------------- scoring

def structured_score(target: dict, cand: dict) -> dict:
    """The handbook's 60-point structured part, returned as a breakdown."""
    s = {"price": 0, "beds": 0, "city": 0, "sqft": 0}
    tp, cp = target.get("L_SystemPrice"), cand.get("L_SystemPrice")
    if tp and cp:
        diff = abs(tp - cp)
        s["price"] = 20 if diff < 50_000 else 12 if diff < 150_000 else 5 if diff < 300_000 else 0
    if target.get("L_Keyword2") is not None and target.get("L_Keyword2") == cand.get("L_Keyword2"):
        s["beds"] = 15
    if target.get("L_City") and target.get("L_City") == cand.get("L_City"):
        s["city"] = 15
    ts, cs = target.get("LM_Int2_3"), cand.get("LM_Int2_3")
    if ts and cs:
        d = abs(ts - cs)
        s["sqft"] = 10 if d < 300 else 5 if d < 700 else 0
    return s


def total_score(parts: dict, semantic_sim: float | None) -> tuple[float, dict]:
    structured = sum(parts.values())
    breakdown = dict(parts)
    if semantic_sim is None:
        # Structured-only fallback: rescale 0-60 to 0-100 so scores stay comparable in size.
        return round(structured / 60 * 100, 2), breakdown
    breakdown["semantic"] = round(semantic_sim * 40, 2)
    return round(structured + semantic_sim * 40, 2), breakdown


# ---------------------------------------------------------------- target lookup

def _fetch(where: str, params: tuple, limit: int = 5) -> list[dict]:
    return query(f"SELECT {COLUMNS} FROM rets_property WHERE {where} LIMIT {int(limit)}", params)


def resolve_target(args) -> tuple[dict | None, dict | None]:
    """Returns (target_row, error_dict)."""
    text = args.request or ""
    rank = args.rank
    if rank is None:
        m = re.search(r"#\s*(\d+)|\bnumber\s+(\d+)\b|\b(first|second|third|fourth|fifth)\b", text, re.I)
        if m:
            words = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
            rank = int(m.group(1) or m.group(2)) if (m.group(1) or m.group(2)) else words[m.group(3).lower()]

    if args.listing_id:
        rows = _fetch("L_ListingID = %s", (args.listing_id,))
        return (rows[0], None) if rows else (None, {"error": f"No listing with ID {args.listing_id}."})

    if args.address:
        rows = _fetch("L_Address LIKE %s ORDER BY (L_Status = 'Active') DESC", (f"%{args.address.strip()}%",))
        if not rows:
            return None, {"error": f"No listing found matching address '{args.address}'."}
        if len(rows) > 1:
            return None, {"error": "Several listings match that address — which one?",
                          "choices": [{"L_ListingID": r["L_ListingID"], "address": r["L_Address"],
                                       "city": r["L_City"], "price": r["L_SystemPrice"]} for r in rows]}
        return rows[0], None

    if rank is not None:
        last = get_session(args.session).get("lastResults") or []
        if not last:
            return None, {"error": "There are no recent search results in this session to pick from. "
                                   "Search first, or give an address."}
        if not 1 <= rank <= len(last):
            return None, {"error": f"#{rank} isn't in the last results (there were {len(last)})."}
        rows = _fetch("L_ListingID = %s", (last[rank - 1]["L_ListingID"],))
        return (rows[0], None) if rows else (None, {"error": "That listing is no longer in the database."})

    return None, {"error": "Tell me which listing: a number from the last results (e.g. #2), "
                           "an address, or a listing ID."}


# ---------------------------------------------------------------- main logic

def _card(row: dict) -> dict:
    remarks = " ".join((row.get("L_Remarks") or "").split())
    return {
        "L_ListingID": row["L_ListingID"], "address": row["L_Address"], "city": row["L_City"],
        "zip": row["L_Zip"], "price": row["L_SystemPrice"], "beds": row["L_Keyword2"],
        "baths": row["LM_Dec_3"], "sqft": row["LM_Int2_3"], "type": row["L_Type_"],
        "yearBuilt": row["YearBuilt"], "style": row["ArchitecturalStyle"], "view": row["View"],
        "daysOnMarket": row["DaysOnMarket"], "photoCount": row["PhotoCount"],
        "snippet": remarks[:200] + ("…" if len(remarks) > 200 else ""),
    }


def recommend(target: dict, top: int) -> dict:
    price = target.get("L_SystemPrice") or 0
    where = "L_Status = 'Active' AND L_ListingID <> %s AND CountyOrParish = %s AND L_Type_ = %s"
    params = [target["L_ListingID"], target["CountyOrParish"], target["L_Type_"]]
    if price:
        where += " AND L_SystemPrice BETWEEN %s AND %s"
        params += [price * (1 - PRICE_BAND), price * (1 + PRICE_BAND)]
    candidates = query(f"SELECT {COLUMNS} FROM rets_property WHERE {where}", tuple(params))

    notes = []
    vectors, meta = load_index()
    row_of = {lid: i for i, lid in enumerate(meta["ids"])}

    # Semantic mode needs the target's vector and decent coverage of its city.
    same_city = [c for c in candidates if c["L_City"] == target["L_City"]]
    covered = sum(c["L_ListingID"] in row_of for c in same_city)
    use_semantic = bool(same_city) and covered / len(same_city) >= MIN_SEMANTIC_COVERAGE
    target_vec = None
    if use_semantic:
        if target["L_ListingID"] in row_of:
            target_vec = vectors[row_of[target["L_ListingID"]]]
        else:
            try:
                target_vec = embed_texts([build_listing_text(target)])[0]
            except EmbeddingError as e:
                notes.append(f"Couldn't embed the target listing ({e}).")
                use_semantic = False
    elif candidates:
        notes.append(f"{target['L_City']} isn't (fully) in the semantic index, so scores use the "
                     "structured 60 points only, rescaled to 100. Run build_index.py for that city "
                     "to add description similarity.")

    if use_semantic:
        # Only embedded candidates can get the semantic 40 points; drop the rest so
        # unembedded homes aren't unfairly penalised.
        dropped = sum(c["L_ListingID"] not in row_of for c in candidates)
        candidates = [c for c in candidates if c["L_ListingID"] in row_of]
        if dropped:
            notes.append(f"{dropped} candidates in non-indexed cities were skipped.")

    scored = []
    if candidates:
        sims = None
        if use_semantic:
            sims = vectors[[row_of[c["L_ListingID"]] for c in candidates]] @ target_vec
        for i, c in enumerate(candidates):
            sim = float(sims[i]) if sims is not None else None
            score, breakdown = total_score(structured_score(target, c), sim)
            scored.append((score, sim, c, breakdown))
        tsq = target.get("LM_Int2_3") or 0

        def closeness(c):  # tie-breaker: relative price gap + relative size gap
            dp = abs((c["L_SystemPrice"] or 0) - price) / price if price else 1
            ds = abs((c["LM_Int2_3"] or 0) - tsq) / tsq if tsq else 1
            return dp + ds

        scored.sort(key=lambda x: (-x[0], closeness(x[2])))

    recs = []
    for n, (score, sim, c, breakdown) in enumerate(scored[:top], 1):
        card = _card(c)
        card.update(rank=n, score=score, scoreBreakdown=breakdown,
                    similarity=round(sim, 3) if sim is not None else None,
                    priceCheck=validate_with_comps(c["L_City"], c["LM_Int2_3"], c["L_SystemPrice"], c["L_Type_"]))
        recs.append(card)

    target_card = _card(target)
    target_card["priceCheck"] = validate_with_comps(
        target["L_City"], target["LM_Int2_3"], target["L_SystemPrice"], target["L_Type_"])

    return {
        "target": target_card,
        "mode": "hybrid" if use_semantic else "structured_only",
        "candidatesConsidered": len(candidates),
        "candidatePool": f"active {target['L_Type_']} in {target['CountyOrParish']} County, "
                         f"priced ${round(price * (1 - PRICE_BAND)):,}-${round(price * (1 + PRICE_BAND)):,}",
        "recommendations": recs,
        "notes": notes,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("request", nargs="?", help='the user\'s words, e.g. "more like #2"')
    ap.add_argument("--rank", type=int)
    ap.add_argument("--listing-id")
    ap.add_argument("--address")
    ap.add_argument("--session", default="default")
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    target, err = resolve_target(args)
    if err:
        print(json.dumps({"status": "need_info", **err}, default=str))
        return
    out = {"status": "ok", "sessionId": args.session, **recommend(target, max(1, min(args.top, 20)))}
    update_session(args.session, {"lastResults": [
        {"L_ListingID": r["L_ListingID"], "address": r["address"], "city": r["city"],
         "price": r["price"], "beds": r["beds"], "baths": r["baths"], "sqft": r["sqft"]}
        for r in out["recommendations"]
    ]})
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
