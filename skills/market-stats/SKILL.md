---
name: market-stats
description: California housing market analytics from sold comps (california_sold) and active inventory (rets_property) — median price, price per sq ft, days on market, list-to-close ratio, monthly trend, months of supply — for a city or ZIP, comparisons between places, or a city leaderboard.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"], "env": ["MYSQL_USER"] },
      },
  }
---

# Market Stats

Use this skill for questions about a **market**, not about specific homes for sale:

- "Is now a good time to buy in San Diego?"
- "What's the average price per sq ft in Pasadena?"
- "How fast are homes selling in Irvine?" / "Are people paying over asking?"
- "Are prices going up in 92618?"
- "Compare Irvine and Pasadena" / "Most expensive cities per sq ft"

For finding listings to buy, use the `property-search` skill instead.
Always run with the **project venv's Python**.

## Commands

```bash
# one city or ZIP
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/market_stats.py" "<city or 5-digit ZIP>"

# only one property type: condo | townhouse | single family
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/market_stats.py" "<city>" --type condo

# compare up to 5 places
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/market_stats.py" "Irvine" "Pasadena"

# leaderboard: --by sold_count | price | price_per_sqft | dom | list_to_close
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/market_stats.py" --top 10 --by price_per_sqft
```

## How to answer

Reply in a short WhatsApp-friendly summary (`*bold*` for headings, no tables):

1. *{location} market* — sold count and the date range from `coverage`.
2. 💰 Median close price and median $/sq ft (prefer medians over averages).
3. ⏱ Median days on market.
4. 🤝 List-to-close % and % sold over asking.
5. 📦 Active listings and months of supply.
6. 📈 Trend: the `trendSummary` price-per-sq-ft change, with its months.
7. One or two lines from `signals`.

Rules:
- Only state numbers that appear in the JSON. Never estimate or fill gaps.
- If `coverage.note` exists, mention briefly that the data covers only that
  period (so there is no year-over-year comparison).
- If `lowSample` is true, warn that there are too few sales to be reliable.
- If `soldCount` is 0, say so and offer the `didYouMean` cities.
- For "is now a good time to buy?": describe what the numbers indicate
  (seller's vs buyer's market, negotiating room, price direction) and note that
  the decision depends on the buyer's situation. Don't tell them to buy or wait.

## Notes for maintainers

- Imports `db.py` from `../property-search/scripts` (shared MySQL layer + .env).
- The window is anchored to the newest valid CloseDate in the data, not today,
  and ignores junk future dates (e.g. 2072), prices under $10k, and impossible
  list-to-close ratios. See the docstring in `market_stats.py`.
- Tests: `venv\Scripts\python.exe test_market_stats.py`
