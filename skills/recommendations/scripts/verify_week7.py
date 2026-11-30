#!/usr/bin/env python3
"""Week 7 acceptance check — runs a real recommendation and independently
verifies every requirement against the database (own SQL, own math; it does
not reuse the recommender's scoring or comp code).

Requirement: "Build a hybrid recommendation engine that combines structured
similarity scoring with embedding similarity. Given a listing a user likes,
surface comparable active listings from rets_property and validate
recommendations against california_sold pricing data."

Usage (from the idx folder, venv python, after build_index.py has run):
    venv\\Scripts\\python.exe skills\\recommendations\\scripts\\verify_week7.py
    venv\\Scripts\\python.exe skills\\recommendations\\scripts\\verify_week7.py --address "494 Avocado"

Prints PASS/FAIL per check and exits non-zero if anything fails.
"""
import argparse
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
sys.path.insert(0, str(SKILLS / "semantic-search" / "scripts"))
import numpy as np  # noqa: E402
from embeddings import load_index  # noqa: E402
from db import query  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))


def run(rel, *args):
    r = subprocess.run([sys.executable, str(SKILLS / rel), *args], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"{rel} failed:\n{r.stderr or r.stdout}")
    return json.loads(r.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--address", help="target listing address (default: #2 of a Pasadena search)")
    args = ap.parse_args()

    if args.address:
        out = run("recommendations/scripts/recommend.py", "--address", args.address, "--session", "verify7")
    else:
        run("property-search/scripts/search_properties.py",
            "3 bed single family in Pasadena under 1.5M", "--session", "verify7", "--no-questions")
        out = run("recommendations/scripts/recommend.py", "more like #2", "--session", "verify7")

    if out.get("status") != "ok":
        sys.exit(f"Recommender did not return results: {out}")
    t, recs = out["target"], out["recommendations"]
    print(f"\nTarget: {t['address']}, {t['city']} — ${t['price']:,}, {t['beds']}bd, {t['sqft']} sqft")
    print(f"Mode: {out['mode']} | {len(recs)} recommendations\n")

    # ---------- 1. Given a listing the user likes
    print("1. Target listing")
    trow = query("SELECT L_ListingID, L_SystemPrice, L_Type_, CountyOrParish FROM rets_property "
                 "WHERE L_ListingID = %s", (t["L_ListingID"],))
    check("target exists in rets_property", len(trow) == 1)
    trow = trow[0]

    # ---------- 2. Comparable ACTIVE listings from rets_property
    print("2. Recommendations are comparable active listings")
    ids = [r["L_ListingID"] for r in recs]
    check("returned at least 1 and at most 5", 1 <= len(recs) <= 5, str(len(recs)))
    check("target is not recommended to itself", t["L_ListingID"] not in ids)
    check("no duplicates", len(set(ids)) == len(ids))
    rows = {r["L_ListingID"]: r for r in query(
        "SELECT L_ListingID, L_Status, L_Type_, CountyOrParish, L_SystemPrice, L_Keyword2, L_City, "
        f"LM_Int2_3 FROM rets_property WHERE L_ListingID IN ({','.join(['%s'] * len(ids))})", tuple(ids))}
    check("every recommendation is Active", all(rows[i]["L_Status"] == "Active" for i in ids))
    check("same property type as target", all(rows[i]["L_Type_"] == trow["L_Type_"] for i in ids))
    check("same county as target", all(rows[i]["CountyOrParish"] == trow["CountyOrParish"] for i in ids))
    p = trow["L_SystemPrice"]
    check("price within ±50% of target", all(0.5 * p <= rows[i]["L_SystemPrice"] <= 1.5 * p for i in ids))
    check("card data matches the database",
          all(rows[r["L_ListingID"]]["L_SystemPrice"] == r["price"] for r in recs))

    # ---------- 3. Hybrid score = structured + embedding
    print("3. Hybrid scoring (structured 60 + semantic 40)")

    def tiers(gap, steps):
        return next((pts for limit, pts in steps if gap < limit), 0)

    ok_struct, ok_total = True, True
    for r in recs:
        c = rows[r["L_ListingID"]]
        exp = {
            "price": tiers(abs(p - c["L_SystemPrice"]), [(50_000, 20), (150_000, 12), (300_000, 5)]),
            "beds": 15 if c["L_Keyword2"] == t["beds"] else 0,
            "city": 15 if c["L_City"] == t["city"] else 0,
            "sqft": tiers(abs((t["sqft"] or 0) - (c["LM_Int2_3"] or 0)), [(300, 10), (700, 5)])
            if t["sqft"] and c["LM_Int2_3"] else 0,
        }
        got = {k: r["scoreBreakdown"][k] for k in exp}
        ok_struct &= got == exp
        total = sum(r["scoreBreakdown"].values())
        if out["mode"] == "structured_only":
            total = total / 60 * 100
        ok_total &= abs(total - r["score"]) < 0.05 and r["score"] <= 100
    check("structured points match the handbook tiers (recomputed)", ok_struct)
    check("score = sum of breakdown, never above 100", ok_total)
    check("sorted by score, highest first",
          [r["score"] for r in recs] == sorted((r["score"] for r in recs), reverse=True))

    if out["mode"] == "hybrid":
        vectors, meta = load_index()
        pos = {lid: i for i, lid in enumerate(meta["ids"])}
        if t["L_ListingID"] in pos:
            tv = vectors[pos[t["L_ListingID"]]]
            sims_ok = all(abs(float(vectors[pos[r["L_ListingID"]]] @ tv) * 40 - r["scoreBreakdown"]["semantic"]) < 0.05
                          for r in recs)
            check("semantic points = cosine(target, candidate) x 40 (recomputed from the index)", sims_ok)
        check("every result has a semantic component", all("semantic" in r["scoreBreakdown"] for r in recs))
        check("embedding actually changes the ranking (not all semantic scores equal)",
              len({r["scoreBreakdown"]["semantic"] for r in recs}) > 1 or len(recs) == 1)
    else:
        print("  [SKIP] semantic checks — mode is structured_only (build the index for this city first)")

    # ---------- 4. Validated against california_sold
    print("4. Price validation against california_sold")
    last = query("SELECT MAX(CloseDate) AS d FROM california_sold WHERE CloseDate <= %s",
                 (date.today().isoformat(),))[0]["d"]
    start = (date.fromisoformat(last) - timedelta(days=round(6 * 30.44))).isoformat()
    check("comp window ends at the latest real sale, not a junk future date", last < "2030-01-01", last)
    validated = [r for r in recs + [t] if r["priceCheck"]["status"] == "ok"]
    check("every recommendation carries a priceCheck", all("priceCheck" in r for r in recs))
    check("at least one result has a full comp validation", bool(validated))
    sql_ok, math_ok = True, True
    for r in validated:
        pc = r["priceCheck"]
        lo, hi = r["sqft"] * 0.8, r["sqft"] * 1.2  # handbook: sqft * 0.8 to sqft * 1.2
        sub = "" if pc["compBasis"] == "all residential" else " AND PropertySubType = %s"
        params = [r["city"], start, last] + ([] if not sub else [pc["compBasis"]])
        row = query(
            "SELECT COUNT(*) AS n, AVG(ClosePrice / LivingArea) AS avg_ppsf FROM california_sold "
            "WHERE City = %s AND PropertyType = 'Residential' AND CloseDate BETWEEN %s AND %s "
            f"AND ClosePrice >= 10000 AND LivingArea >= 200{sub} "
            "AND LivingArea BETWEEN %s AND %s", tuple(params + [lo, hi]))[0]
        if row["n"] != pc["compCount"] or abs(float(row["avg_ppsf"]) - pc["avgCompPricePerSqft"]) > 1:
            sql_ok = False
            print(f"    mismatch for {r['address']}: SQL n={row['n']} avg={float(row['avg_ppsf']):.0f} "
                  f"vs reported n={pc['compCount']} avg={pc['avgCompPricePerSqft']}")
        exp_delta = (pc["listPrice"] - pc["compPrice"]) / pc["compPrice"] * 100
        math_ok &= abs(exp_delta - pc["deltaPct"]) < 0.2
    check("comp count and avg $/sqft match an independent SQL query", sql_ok)
    check("deltaPct = (list − comp) / comp", math_ok)

    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed.")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
