# Architecture: IDX Multi-Agent Real Estate Assistant

This document shows how a user's WhatsApp message travels through OpenClaw and the
project's skills to the two MLS tables and back. It is the Week 1 deliverable and
is kept up to date as later weeks add agents.

## 1. End-to-end workflow

```mermaid
flowchart TD
    U([User on WhatsApp]) -->|message| WA[WhatsApp channel<br/>OpenClaw, linked by QR code]
    WA --> RT[OpenClaw runtime<br/>agent model: Gemini Flash-Lite]
    RT -->|AGENTS.md routing rule:<br/>every real estate message| ORC

    subgraph ORCH [orchestrator skill: single entry point]
        ORC -->|whole message is<br/>approve / cancel| SEND[emailSendAgent<br/>email_send.py]
        ORC[orchestrate.py] --> INT[intent.py<br/>classify each clause:<br/>search, market, recommend,<br/>knowledge, email, mixed]
        INT --> PLAN[plan: phase 1 in parallel,<br/>phase 2 email last]
        PLAN --> FMT[formatters.py<br/>one WhatsApp reply]
    end

    PLAN --> PS & SS & MS & RC & RAG
    PS & SS & MS & RC & RAG --> EM
    PS & SS & MS & RC & RAG & EM --> FMT

    PS[propertySearchAgent<br/>property-search]
    SS[semanticSearchAgent<br/>semantic-search]
    MS[marketStatsAgent<br/>market-stats]
    RC[recommendationAgent<br/>recommendations]
    RAG[ragAgent<br/>rag]
    EM[emailDraftAgent<br/>email-draft: draft only]
    SEND -->|only an approved draft| GM[Gmail SMTP]
    SEND --> SES
    SEND --> FMT

    PS --> RP[(rets_property<br/>active listings)]
    SS --> RP
    SS --> LV[(listing embeddings<br/>data/embeddings)]
    RC --> RP
    RC --> LV
    RC --> CS[(california_sold<br/>sold comps)]
    MS --> CS
    MS --> RP
    RAG --> DV[(RAG index<br/>data/rag)]

    PS & SS & RC & EM <--> SES[(session memory<br/>state/search_sessions.json)]
    ORC <--> SES

    SS & RC & RAG -.->|embeddings / answer text| GEM[Gemini API]
    INT -.->|only if no rule matches| GEM

    FMT -->|reply JSON| RT
    RT -->|sends reply as-is| WA
    WA --> U
```

Both MLS tables are in the local MySQL schema `idx_exchange`. Credentials come from
`.env` and are never logged.

## 2. What happens to one message

1. **WhatsApp → OpenClaw.** The WhatsApp channel delivers the message to the OpenClaw
   runtime. The sender's phone number becomes the session id.
2. **OpenClaw → orchestrator.** A routing rule in the OpenClaw workspace `AGENTS.md`
   requires the agent model to run the `orchestrator` skill for every real estate
   message, passing the message verbatim:
   `orchestrate.py "<message>" --session <phone digits>`.
   The six specialist skills are disabled in OpenClaw so that the model cannot call
   them directly or answer from web search.
3. **Classify.** `intent.py` splits the message into clauses and labels each one with
   rules. One message can carry several intents ("find homes in Pasadena *and* tell me
   whether prices are rising" → `search` + `market` = `mixed`). Gemini is asked only
   when no rule matches. A short follow-up like "what about Irvine?" inherits the last
   intent stored in the session.
4. **Plan and run.** `orchestrate.py` maps each intent to an agent. Phase 1 agents run
   in parallel, each as its own Python subprocess (`agents.py`). Phase 2, the email
   draft, runs last so that it can summarise the phase 1 results.
5. **Agents query the data.** Each agent is a standalone skill script that returns JSON
   (see section 3).
6. **Format.** `formatters.py` merges the agent results into one WhatsApp message with
   `*bold*` text, listing cards (at most 5), market numbers and a sources line. If one
   agent fails, the others' sections are still sent with a short warning.
7. **Reply.** OpenClaw sends the `reply` field back over WhatsApp unchanged.

## 3. Agents

| Agent (handbook name) | Skill | Handbook week | Reads | What it does |
|---|---|---|---|---|
| propertySearchAgent | `skills/property-search` | 2, 3, 4 | `rets_property` | Parses free text into filters (`parse_query.py`), runs a parameterized query with paging (`db.py`), and remembers filters across turns (`session.py`). Asks for the budget or city when they are missing. |
| semanticSearchAgent | `skills/semantic-search` | 6 | `rets_property` + listing embeddings | Applies hard filters first, then ranks by cosine similarity between the query and listing description embeddings. Falls back to MySQL FULLTEXT on `L_Remarks` when the listings are not embedded. |
| marketStatsAgent | `skills/market-stats` | 5 | `california_sold` (+ `rets_property` for inventory) | Median and average close price, price per sq ft, days on market, list-to-close ratio, monthly trend, and active inventory compared with sales. |
| recommendationAgent | `skills/recommendations` | 7 | `rets_property` + `california_sold` | Hybrid score: 60 points structured similarity (price, beds, city, sq ft) and 40 points embedding similarity. Validates each price against comparable sales from the 6 months before the newest sale in the data. |
| ragAgent | `skills/rag` | 8 | `data/rag` index | Hybrid retrieval (Gemini embeddings + BM25, merged by reciprocal rank fusion) over the primer, Trestle field definitions, the handbook schema reference, a schema dump from the live database and the Week 5 market summaries. Gemini then writes an answer from the retrieved text only. |
| emailDraftAgent | `skills/email-draft` | 9, 11 | session `lastResults` / phase 1 output | Builds an email draft marked `pending_approval` and stores it in the session. It never sends. A request for a *weekly* or *market report* uses the weekly market report template (headline numbers, last four months, signals from `california_sold`). |
| emailSendAgent | `skills/email-draft` (`email_send.py`) | 11 | the session's pending draft | Sends the pending draft through Gmail only when the user's whole message is an explicit approval ("approve", "send it"); "cancel" discards it. Each draft is sent at most once and expires after 30 minutes. |

## 4. Example: a mixed-intent message

The handbook's Week 9 example, *"Find me affordable homes in Pasadena and tell me
whether prices are rising."*

```mermaid
sequenceDiagram
    actor User
    participant WA as WhatsApp / OpenClaw
    participant O as orchestrator
    participant P as propertySearchAgent
    participant M as marketStatsAgent
    participant DB as MySQL

    User->>WA: Find me affordable homes in Pasadena and tell me whether prices are rising.
    WA->>O: orchestrate.py message --session phone
    O->>O: classify as search + market (mixed)
    par phase 1, in parallel
        O->>P: search_properties.py
        P->>DB: SELECT … FROM rets_property WHERE L_City = %s …
        DB-->>P: listings
    and
        O->>M: market_stats.py
        M->>DB: aggregates FROM california_sold WHERE City = %s …
        DB-->>M: stats + monthly trend
    end
    P-->>O: listings JSON
    M-->>O: market JSON
    O->>O: format_combined_response()
    O-->>WA: reply JSON
    WA-->>User: listing cards + "prices are rising / falling" summary
```

## 5. Data and state

| What | Where | In git? |
|---|---|---|
| Active listings | MySQL `idx_exchange.rets_property` | No (SQL dumps are local only) |
| Sold comps | MySQL `idx_exchange.california_sold` | No |
| Listing embeddings (semantic search, recommendations) | `data/embeddings/` (built by `build_index.py`) | No |
| RAG index and generated sources | `data/rag/` (built by `build_rag_index.py`) | Yes |
| Per-user session memory (filters, last results, last intent, pending email) | `state/search_sessions.json`, expires after 2 hours idle | No (holds phone numbers) |
| Email audit log (time, draft id, recipient, subject, outcome; no body or credentials) | `state/email_log.jsonl` | No |
| API keys, MySQL and email credentials | `.env` (template: `.env.example`) | No |
| OpenClaw routing rule and skill on/off settings | `~/.openclaw/workspace/AGENTS.md`, `~/.openclaw/openclaw.json` | A copy is: [openclaw-setup/](../openclaw-setup/README.md) |

Every skill call is a fresh Python process, so session memory is stored in a JSON file
instead of the in-memory `Map` shown in the handbook.

## 6. Safety rules built into the design

- All SQL uses `%s` parameters. User text is never concatenated into a query.
- Result sets are capped: at most 50 rows per query, 5 listing cards per WhatsApp
  reply and 10 listings per email. Nothing exports the MLS datasets.
- Email is draft-then-approve. A draft is sent only when the user's whole next message
  approves it, at most once, within 30 minutes, to one validated recipient. Approval
  inside a longer request ("find homes and send it") only drafts. SMTP errors are
  redacted, and every attempt is logged without the body or credentials.
- `skills/email-draft/scripts/test_email_safety.py` is the safety guardrail test suite
  for these rules and the 50-row cap.
- Secrets are read from `.env` and never printed or logged.
- The OpenClaw agent must send the orchestrator's reply as-is and must not answer
  real estate questions from its own knowledge or from web search.

## 7. Differences from the handbook

| Handbook | This project | Why |
|---|---|---|
| TypeScript examples | Python skill scripts | OpenClaw skills run any command; Python has the pandas, NumPy and MySQL tools the later weeks need. |
| OpenAI embeddings and `gpt-4o-mini` | Gemini (`gemini-embedding-001` for embeddings, a Gemini Flash model for text) | Gemini is the project's model provider. |
| In-memory session `Map` | JSON file in `state/` | Each message runs in a new process. |
| LLM intent classifier | Rules first, Gemini only as a fallback | Faster, free, testable offline, and splits mixed messages by clause. |
| Fixed 600-character RAG chunks | Chunks split on document sections and lines | Keeps each field name next to its definition in the Trestle and schema tables. |

## 8. Current status

- Weeks 2–9 are built and covered by offline test suites in each skill's `scripts/` folder.
- The listing embedding index (`data/embeddings/`) covers the active listings in
  Pasadena and Irvine (1,039 listings). In other cities, semantic search falls back to
  FULLTEXT keyword matching and recommendations use only the structured part of the score.
  Run `build_index.py --cities "<City>"` to add a city.
- Week 11 (approve-then-send email, weekly market report template, safety test suite)
  is built and tested offline. Scheduled weekly sending and new-listing alerts are not built.
