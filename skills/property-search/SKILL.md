---
name: property-search
description: Conversational search of active California MLS listings (rets_property) — remembers the user's filters across messages so follow-ups like "under $1M", "with a pool", "show me more" refine the same search. Also looks up recent sold comps for a city.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"], "env": ["MYSQL_USER"] },
      },
  }
---

# Property Search — conversational, with session memory

Use this skill whenever the user is looking for homes to buy, or is refining a
search they already started (e.g. "under $1.2M", "only condos", "with a pool",
"no pool", "what about Pasadena?", "show me more", "cheapest ones",
"start over"). Short follow-up messages ARE property searches — send them here.

Do NOT use it for market questions ("is now a good time to buy?", "average
price per sq ft in Pasadena") — those belong to the `market-stats` skill.

Always run scripts with the **project venv's Python** (it has
`mysql-connector-python`; the system Python does not).

## Search (every property-search message, including follow-ups)

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/search_properties.py" "<the user's message, verbatim>" --session "<session id>"
```

- Pass the user's **latest message exactly as written** — do not rewrite it or
  combine it with earlier messages. The script remembers earlier filters itself.
- `<session id>`: the sender's phone number (digits only) if you can see it in
  the conversation; otherwise use `default`. Use the SAME id for every message
  from the same person.
- Optional: `--limit N` (default 10, max 50), `--reset` to force a fresh search,
  `--no-questions` if the user says "just show me everything".

### Reading the JSON result

- `status: "need_info"` → reply with the `question` field (e.g. "What's your
  budget for Irvine?") and nothing else. Do not show listings yet.
- `status: "results"` →
  1. One line restating the active search from `filters`, e.g.
     "Irvine · under $1.2M · single family · 3+ beds".
  2. "Showing {showing} of {totalMatches} matches."
  3. The listings as compact WhatsApp cards (see format below), in the order given.
  4. If `results` is empty, say no active listings match and offer the
     relaxation in `suggestions`. Never invent listings.
  5. Optionally end with ONE short follow-up drawn from `suggestions`.
- If something the user clearly asked for is missing from `understood`, say so
  ("I couldn't pick up the school district part") — that's a parser gap.

### WhatsApp card format (one per listing)

```
*{L_Address}, {L_City}*
💰 ${price} | 🛏 {beds}bd/{baths}ba | 📐 {sqft} sqft
🏷 {type} · 📅 {DaysOnMarket} days on market · 📷 {PhotoCount} photos
```

Use WhatsApp formatting (`*bold*`), not Markdown headings or `**double**`.

## Sold comps (california_sold)

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/sold_comps.py" "<city>" <months>
```

Returns up to 50 recent closed sales for that city (newest first).

## Not built yet

Descriptive "vibe" searches ("charming craftsman with character") go to the
`semantic-search` skill. "More like #2" and "is #3 a good price?" go to the
`recommendations` skill.

## Notes for maintainers

- Session state lives in `idx/state/search_sessions.json` (gitignored);
  sessions expire after 2 hours of inactivity.
- `parse_query.py`, `session.py`, and their tests are stdlib-only.
  `db.py`, `search_properties.py`, `sold_comps.py` need the venv python.
- Tests: `python test_parse_query.py` and `python test_session.py`.
