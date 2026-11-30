---
name: recommendations
description: Recommend active listings similar to one the user likes ("more like #2", "homes similar to 1098 Bresee Avenue") using a hybrid score (price, beds, city, sq ft + description similarity), and check each one's price against recent sold comps ("is #3 overpriced?").
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"], "env": ["MYSQL_USER"] },
      },
  }
---

# Recommendations (similar homes + comp-validated price check)

Use this skill when the user points at a specific listing and wants
**similar homes** or a **price check**:

- "more like #2", "show me homes similar to the second one"
- "anything like 1098 Bresee Avenue?"
- "is #3 a good price?" / "is that one overpriced?" (use the `target.priceCheck`)

`#N` refers to the numbered results the bot showed most recently (from
property-search, semantic-search, or a previous recommendation).

Always run with the **project venv's Python**.

```bash
# by number from the last results (pass the user's words, or --rank N)
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/recommend.py" "<the user's message>" --session "<session id>"
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/recommend.py" --rank 2 --session "<session id>"

# by address or MLS listing ID
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/recommend.py" --address "1098 Bresee" --session "<session id>"
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/recommend.py" --listing-id 12345678 --session "<session id>"
```

Same `<session id>` rule as the other skills (sender's digits, else `default`).
Optional `--top N` (default 5).

## Reading the result

- `status: "need_info"` → reply with `error` (and list `choices` if present).
- `target` → the listing they liked. Start with one line about it, including
  its `priceCheck` (see below).
- `recommendations` → present in order, keeping the `rank` numbers.
- `mode: "structured_only"` → mention briefly that description similarity
  wasn't available for that area (see `notes`).

### Price check (`priceCheck`)

- `status: "ok"` → "Listed {deltaPct}% vs. ~${compPrice} comp value
  ({assessment}, based on {compCount} sales of similar size)". Positive
  deltaPct = priced above comps.
- `insufficient_comps` / `no_data` → "not enough comparable sales to judge".
- This is a data comparison, not an appraisal — say so if the user asks
  whether to buy.

## WhatsApp card format

```
*#{rank} {address}, {city}* — match {score}/100
💰 ${price} | 🛏 {beds}bd/{baths}ba | 📐 {sqft} sqft
📊 {assessment} ({deltaPct:+}% vs {compCount} comps)
```

Never invent features; use only the fields and `snippet`.

## Maintainers

- Score = handbook `calculate_similarity_score` (60 structured + 40 semantic).
  Candidates: same county + same property type, ±50% price.
- Comps = handbook `validate_with_comps` with a data-anchored 6-month window,
  median $/sq ft, same-subtype comps when ≥5 exist (`comps.py`).
- Depends on property-search (db, session) and semantic-search (index).
- Tests: `venv\Scripts\python.exe skills\recommendations\scripts\test_recommend.py`
