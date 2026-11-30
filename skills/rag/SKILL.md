---
name: rag
description: Answer questions about real estate terms and concepts (DOM, CDOM, list-to-close / sale-to-list ratio, escrow, contingencies, comps, MLS status codes), MLS / RESO field definitions, and the columns of the rets_property and california_sold tables — grounded in indexed reference documents (Real Estate Data Analyst Primer, Trestle RESO metadata, IDX schema reference, Week 5 market summaries), with citations.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"] },
      },
  }
---

# Knowledge Base (RAG)

Use this skill when the user asks **what something means or how the data is
defined** — not for live numbers or listings:

- "What does DOM mean?" / "What's CDOM?" / "What is escrow?"
- "What is a list-to-close ratio?" / "What's a contingency?"
- "What columns are in california_sold?" / "What is LM_Int2_3?"
- "What does the StandardStatus field mean?" / "What's the difference between ListPrice and ClosePrice?"

Routing:
- Live market numbers for a place ("median price in Irvine", "is now a good
  time to buy") → `market-stats`. Week 5 summaries are indexed here too, but
  `market-stats` is fresher and more complete.
- Homes for sale → `property-search` / `semantic-search`.
- Definitions, field meanings, schema, terminology → **this skill**.

Always run with the **project venv's Python**:

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/rag_answer.py" "<the user's question, verbatim>"
```

Optional: `--top N` (default 5, max 10) when a question needs more passages
(e.g. long column lists).

## Reading the result

- `mode: "answer"` → send `answer`. It already cites passages as [1], [2]…
  Replace the citation numbers with a short *Sources:* line at the end built
  from `sources` (document title only, deduplicated), e.g.
  `_Sources: Real Estate Data Analyst Primer; Trestle Property Metadata_`.
- `mode: "retrieval_only"` → generation failed (`generationError`). Answer
  yourself **only** from `passages`, and cite the same way.
- `mode: "error"` → the index isn't built or Gemini is unreachable. Tell the
  user the knowledge base is unavailable right now; don't answer from memory.
- If the answer says "I don't have that in my reference documents", pass that
  on. Do NOT fill the gap with your own knowledge.

## WhatsApp format

```
*{term or question, short}*
{answer, 1–4 sentences or a short bullet list}

_Sources: {titles}_
```

Keep `*bold*` / `_italic_` WhatsApp markup; no markdown tables or headers.

## Maintainers

- Build or refresh the index from a terminal (not via the bot):
  `venv\Scripts\python.exe skills\rag\scripts\build_rag_index.py`
  This (1) reads `SHOW COLUMNS` for both tables into `data/rag/sources/live_schema.md`,
  (2) runs the Week 5 market-stats code for 10 cities into
  `data/rag/sources/market_summaries.md`, then (3) chunks + embeds everything.
  Options: `--cities "A,B"`, `--no-db`, `--rebuild`, `--dry-run`, `--status`.
- Static sources live in `skills/rag/sources/` (Primer, Trestle RESO field
  definitions, handbook schema reference). Drop extra `.md`/`.txt` docs into
  `data/rag/extra/` and re-run the build.
- Needs `GEMINI_API_KEY` in `idx/.env`. Optional `GEMINI_CHAT_MODEL`
  (default `gemini-3.8-flash`). Embeddings reuse `semantic-search/scripts/embeddings.py`.
- Tests: `venv\Scripts\python.exe skills\rag\scripts\test_rag.py`
  (offline). With `RAG_LIVE=1` set, it also runs the three handbook questions
  against the real index and Gemini.
