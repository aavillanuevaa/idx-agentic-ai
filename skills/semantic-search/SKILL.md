---
name: semantic-search
description: Find active California listings by the meaning of a free-text description ("charming craftsman with mountain views and character", "bright modern condo walkable to cafes") using Gemini embeddings over listing descriptions, combined with any hard filters (city, price, beds) in the text.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"], "env": ["MYSQL_USER"] },
      },
  }
---

# Semantic Property Search

Use this skill when the user describes the **feel, style, or features** of a
home in their own words — things the plain filters can't express:

- "charming craftsman with mountain views and character"
- "quiet modern home with an open kitchen and a big backyard in Irvine"
- "move-in ready condo near the beach, lots of natural light"

Use `property-search` instead for purely structured requests
("3 bed condos in Irvine under $900k", "show me more", "no pool") and
`market-stats` for market questions.

Always run with the **project venv's Python**.

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/semantic_search.py" "<the user's description, verbatim>" --session "<session id>"
```

- Same `<session id>` rule as property-search: sender's phone number (digits
  only) if visible, else `default`.
- Optional `--top N` (default 5, max 20). `--no-filters` ranks purely by
  meaning if the user says city/price don't matter.

## Reading the result

- `filtersApplied`: hard facts pulled from the text (city, maxPrice, beds…).
  Restate them in one line so the user knows what was enforced.
- `mode: "semantic"` → results are ranked by meaning (`similarity`, higher is
  closer). Present them in order.
- `mode: "keyword"` → semantic search wasn't possible (see `fallbackReason`,
  usually "city not indexed yet"); results come from keyword matching on the
  listing description. Say so in one short line.
- `mode: "none"` → nothing matches the hard filters; suggest relaxing them.
- If `coverageNote` is present, mention it briefly.

## WhatsApp card format (one per result, keep the rank number)

```
*#{rank} {L_Address}, {L_City}*
💰 ${price} | 🛏 {beds}bd/{baths}ba | 📐 {sqft} sqft | 📷 {PhotoCount}
✨ <one short phrase from `snippet` / ArchitecturalStyle / View showing WHY it matches>
```

Never invent features that aren't in the snippet, style, or view fields.
The rank numbers matter: the results are saved to the session so the user
can later say "more like #2" (Week 7).

## Maintainers

- Build/extend the index from a terminal (not via the bot):
  `venv\Scripts\python.exe skills\semantic-search\scripts\build_index.py`
  (`--status`, `--dry-run`, `--cities "A,B"`, `--all`). Resumable.
- Needs `GEMINI_API_KEY` in `idx/.env`. Index lives in `idx/data/embeddings/`.
- Tests: `venv\Scripts\python.exe skills\semantic-search\scripts\test_semantic_search.py`
