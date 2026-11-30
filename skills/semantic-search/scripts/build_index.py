#!/usr/bin/env python3
"""Week 6 — embed active listings into the local vector index.

Run this yourself from a terminal (not through the bot). Safe to stop with
Ctrl+C and re-run: listings already embedded (with unchanged text) are skipped,
and progress is saved every ~30 seconds and on exit.

Usage (from the idx folder, venv python):
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\build_index.py --dry-run
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\build_index.py
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\build_index.py --cities "Irvine,Pasadena"
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\build_index.py --all
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\build_index.py --status

Default (no --cities / --all): the starter subset in DEFAULT_CITIES (~10k listings).
"""
import argparse
import json
import sys
import time

import numpy as np

from embeddings import (EmbeddingError, build_listing_text, current_model_info,
                        embed_texts, load_index, save_index, text_hash)
from db import query  # path added by embeddings.py

DEFAULT_CITIES = [
    "Los Angeles", "San Diego", "San Jose", "Irvine", "Long Beach",
    "Pasadena", "Newport Beach", "Santa Monica", "Riverside", "Anaheim",
]
COLUMNS = (
    "L_ListingID, L_City, L_Type_, L_Keyword2, LM_Dec_3, LM_Int2_3, YearBuilt, "
    "L_SystemPrice, ArchitecturalStyle, View, PoolPrivateYN, L_Remarks"
)


def fetch_listings(cities: list[str] | None) -> list[dict]:
    sql = f"SELECT {COLUMNS} FROM rets_property WHERE L_Status = 'Active'"
    params: tuple = ()
    if cities:
        sql += " AND L_City IN (" + ",".join(["%s"] * len(cities)) + ")"
        params = tuple(cities)
    sql += " ORDER BY L_City, L_ListingID"
    return query(sql, params)


def status() -> None:
    vectors, meta = load_index()
    by_city = {}
    if meta["ids"]:
        placeholders = ",".join(["%s"] * len(meta["ids"]))
        for r in query(f"SELECT L_City, COUNT(*) AS n FROM rets_property "
                       f"WHERE L_ListingID IN ({placeholders}) GROUP BY L_City ORDER BY n DESC",
                       tuple(meta["ids"])):
            by_city[r["L_City"]] = r["n"]
    total_active = query("SELECT COUNT(*) AS n FROM rets_property WHERE L_Status='Active'")[0]["n"]
    print(json.dumps({
        "model": meta.get("model"), "dims": meta.get("dims"),
        "embeddedListings": len(meta["ids"]), "totalActiveListings": total_active,
        "byCity": by_city,
    }, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cities", help='comma-separated, e.g. "Irvine,Pasadena"')
    ap.add_argument("--all", action="store_true", help="every active listing (~55k, slow on a free key)")
    ap.add_argument("--batch", type=int, default=100, help="texts per API call (max 100)")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between API calls")
    ap.add_argument("--max-batches", type=int, help="stop after this many API calls (for testing)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be embedded, call nothing")
    ap.add_argument("--rebuild", action="store_true", help="discard the existing index first")
    ap.add_argument("--status", action="store_true", help="show what's in the index and exit")
    args = ap.parse_args()

    if args.status:
        status()
        return

    cities = None if args.all else (
        [c.strip() for c in args.cities.split(",") if c.strip()] if args.cities else DEFAULT_CITIES)

    vectors, meta = load_index()
    info = current_model_info()
    if meta["ids"] and (meta.get("model") != info["model"] or meta.get("dims") != info["dims"]) \
            and not args.rebuild:
        sys.exit(f"Index was built with {meta.get('model')}/{meta.get('dims')} but current config is "
                 f"{info['model']}/{info['dims']}. Re-run with --rebuild.")
    if args.rebuild:
        vectors = np.zeros((0, info["dims"]), dtype=np.float32)
        meta = {"ids": [], "hashes": []}
    meta.update(info)

    rows = fetch_listings(cities)
    pos = {lid: i for i, lid in enumerate(meta["ids"])}
    todo = []  # (listing_id, text, hash)
    for r in rows:
        text = build_listing_text(r)
        h = text_hash(text)
        i = pos.get(r["L_ListingID"])
        if i is not None and meta["hashes"][i] == h:
            continue  # already embedded and unchanged
        todo.append((r["L_ListingID"], text, h))

    batch = max(1, min(args.batch, 100))
    n_batches = (len(todo) + batch - 1) // batch
    print(f"Scope: {'ALL cities' if cities is None else ', '.join(cities)}")
    print(f"Active listings in scope: {len(rows)} | already embedded: {len(rows) - len(todo)} | "
          f"to embed now: {len(todo)} in {n_batches} API calls | model {info['model']} ({info['dims']} dims)")
    if args.dry_run or not todo:
        if todo:
            print("\nExample text sent for embedding:\n" + todo[0][1][:600] + " ...")
        return

    started = time.time()
    done = 0
    last_save = time.time()
    dirty = False
    try:
        for b in range(n_batches):
            if args.max_batches is not None and b >= args.max_batches:
                print(f"Stopped after --max-batches {args.max_batches}.")
                break
            chunk = todo[b * batch:(b + 1) * batch]
            vecs = embed_texts([t for _, t, _ in chunk], task="RETRIEVAL_DOCUMENT")
            new_vecs = []
            for (lid, _, h), v in zip(chunk, vecs):
                i = pos.get(lid)
                if i is None:
                    pos[lid] = len(meta["ids"]) + len(new_vecs)
                    new_vecs.append((lid, h, v))
                else:  # listing text changed since last run: overwrite in place
                    vectors[i] = v
                    meta["hashes"][i] = h
            if new_vecs:  # one concatenate per batch, not per vector
                vectors = np.concatenate([vectors, np.stack([v for _, _, v in new_vecs])])
                meta["ids"].extend(lid for lid, _, _ in new_vecs)
                meta["hashes"].extend(h for _, h, _ in new_vecs)
            dirty = True
            done += len(chunk)
            # Checkpoint every ~30s instead of every batch (the file can be 100+ MB).
            if time.time() - last_save > 30:
                save_index(vectors, meta)
                last_save, dirty = time.time(), False
            rate = done / max(time.time() - started, 1e-6)
            eta = (len(todo) - done) / rate if rate else 0
            print(f"  batch {b + 1}/{n_batches}: {done}/{len(todo)} embedded "
                  f"({rate:.0f}/s, ~{eta / 60:.1f} min left)")
            if args.pause and b + 1 < n_batches:
                time.sleep(args.pause)
    except KeyboardInterrupt:
        print("\nInterrupted. Saving progress — re-run the same command to continue.")
    except EmbeddingError as e:
        print(f"\nStopped: {e}\nSaving progress — re-run the same command to continue.")
        sys.exit(1)  # the finally block below still saves
    finally:
        if dirty:
            save_index(vectors, meta)
    print(f"Index now holds {len(meta['ids'])} listings.")


if __name__ == "__main__":
    main()
