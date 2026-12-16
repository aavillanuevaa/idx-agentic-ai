# IDX Multi-Agent Real Estate Assistant

AI Agentic Engineer internship project (IDX Exchange, 2026). A WhatsApp assistant that
answers real estate questions from two MLS datasets: `rets_property` (55k active listings)
and `california_sold` (closed sales). It runs on [OpenClaw](https://github.com/openclaw/openclaw)
with Google Gemini as the model.

You can ask it in plain English, for example:

> Find me a 3 bedroom home in Pasadena under $1.2M and tell me if it's a good time to buy

One orchestrator splits the message into intents, runs the right agents in parallel, and
sends back one WhatsApp reply.

## What it can do

| Feature | Example | Skill | Handbook week |
|---|---|---|---|
| Property search with follow-ups | "3 bed in Irvine under 1.5M" → "only with a pool" | `property-search` | 2–4 |
| Market stats (median price, $/sq ft, days on market, trend) | "Is now a good time to buy in Pasadena?" | `market-stats` | 5 |
| Semantic search by description | "craftsman with a big backyard in Pasadena" | `semantic-search` | 6 |
| Similar homes + price check against sold comps | "more like #2", "is 3 overpriced?" | `recommendations` | 7 |
| Questions about the data and real estate terms, with sources | "What does DOM mean?" | `rag` | 8 |
| Routing, parallel agents, one combined reply | any mixed question | `orchestrator` | 9–10 |
| Email draft → approve → send | "email me this", then "approve" | `email-draft` | 10–11 |

Nothing is emailed until the user replies **approve** to a specific draft. Drafts expire
after 30 minutes and are sent at most once.

## Repo layout

```
skills/                 one folder per agent: SKILL.md + scripts/
  orchestrator/         entry point: intent routing, parallel agents, reply formatting
  property-search/      MySQL search, query parser, search sessions, sold comps
  market-stats/         market metrics from california_sold
  semantic-search/      Gemini embeddings + FULLTEXT hybrid search
  recommendations/      similar listings + comp-based price check
  rag/                  retrieval over the handbook schema + market summaries
  email-draft/          draft builder and the approval-gated sender
data/rag/               RAG index (committed); data/embeddings/ is built locally
docs/                   architecture, schema notes, reflection
openclaw-setup/         the bot's OpenClaw routing rules and cost settings
```

Not in git: `.env`, `venv/`, `openclaw/`, the `*.sql` dumps, the handbook PDF (IDX
confidential), `state/` (sessions, email log) and `data/embeddings/`.

## Setup (Windows, Command Prompt)

1. **Python environment**
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **MySQL.** Import the IDX SQL dumps into a local database (the dumps are provided by
   IDX and are not in this repo). It needs the `rets_property` and `california_sold` tables.
3. **`.env`.** Copy `.env.example` to `.env` and fill in:
   - `GEMINI_API_KEY`: from Google AI Studio
   - `MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`
   - `EMAIL_USER`, `EMAIL_PASSWORD`: a Gmail address and a **16-letter Gmail App
     Password** (Google Account → Security → App passwords), not the account password

   Check the email login without sending anything:
   ```
   venv\Scripts\python skills\email-draft\scripts\email_send.py --check-login
   ```
4. **Embedding index** for semantic search and recommendations. Embed only the cities you
   need. This calls the Gemini embedding API, so it costs a little:
   ```
   venv\Scripts\python skills\semantic-search\scripts\build_index.py --cities "Pasadena,Irvine" --dry-run
   venv\Scripts\python skills\semantic-search\scripts\build_index.py --cities "Pasadena,Irvine"
   ```
   The RAG index in `data/rag/` is already committed and doesn't need rebuilding.
5. **OpenClaw + WhatsApp.** Follow [openclaw-setup/README.md](openclaw-setup/README.md).
   It covers onboarding, WhatsApp login, loading the skills, the routing rules, and the
   cost settings.

## Running

```
openclaw gateway run
```

This runs the gateway in the foreground with logs; **Ctrl+C** stops it. Then message the
bot on WhatsApp. Send `/new` to start a fresh session before a demo.

To try the orchestrator without WhatsApp (this uses Gemini only if a message needs it):

```
venv\Scripts\python skills\orchestrator\scripts\orchestrate.py "3 bed in Pasadena under 1.2M" --session test
```

## Tests

The offline tests use no Gemini tokens (embeddings are faked) and send no email:

```
venv\Scripts\python skills\orchestrator\scripts\test_orchestrator.py
venv\Scripts\python skills\email-draft\scripts\test_email_safety.py
venv\Scripts\python skills\property-search\scripts\test_parse_query.py
venv\Scripts\python skills\property-search\scripts\test_session.py
venv\Scripts\python skills\rag\scripts\test_rag.py
venv\Scripts\python skills\market-stats\scripts\test_market_stats.py
venv\Scripts\python skills\semantic-search\scripts\test_semantic_search.py
venv\Scripts\python skills\recommendations\scripts\test_recommend.py
```

The last three also query MySQL, and skip those tests if the database isn't reachable.
`set ORCH_LIVE=1` or `set RAG_LIVE=1` runs extra end-to-end tests against the real data
and **does use Gemini**.

## Docs

- [docs/architecture.md](docs/architecture.md): workflow diagram, agents, data flow, safety rules
- [docs/schema-notes.md](docs/schema-notes.md): which columns each feature uses, and the data quirks
- [docs/reflection.md](docs/reflection.md): what worked and what I'd change
- [openclaw-setup/README.md](openclaw-setup/README.md): reproducing the bot's OpenClaw setup

## Safety

- SQL values are always parameters; sort keys come from a fixed whitelist.
- At most 50 rows per query, 5 listings per WhatsApp reply, and 10 per email.
- Email sends only after an explicit "approve" for an unexpired draft, at most once. Every
  attempt is logged to `state/email_log.jsonl` with credentials redacted.
- Secrets live only in `.env`, which is gitignored.

## Status

Weeks 1–11 of the handbook are done and were tested live over WhatsApp: mixed queries,
follow-ups, semantic search, recommendations, RAG with sources, and approve-then-send
email. Not built: scheduled weekly emails and new-listing alerts.
