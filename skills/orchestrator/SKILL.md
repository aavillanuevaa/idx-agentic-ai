---
name: orchestrator
description: The single entry point for EVERY real estate message — home searches and follow-ups, market stats and trends, similar homes / price checks, definitions of real estate terms and MLS fields, and emails (draft, then send only after the user approves). Routes the message to the right agent(s), runs mixed questions in parallel, and returns one finished WhatsApp reply.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"], "env": ["MYSQL_USER"] },
      },
  }
---

# IDX Orchestrator — one entry point for all real estate questions

Use this skill for **every** message about homes, listings, prices, markets,
real estate terms, MLS fields, or emailing results — including short
follow-ups like "under 900k", "more like #2", "what about Pasadena?", "email
me these". Do not call the property-search, market-stats, semantic-search,
recommendations, rag or email-draft skills directly; this skill calls them.

Always run with the **project venv's Python**:

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/orchestrate.py" "<the user's latest message, verbatim>" --session "<session id>"
```

- Pass the user's latest message **exactly as written**. Don't rewrite it,
  translate it, or merge it with earlier messages; the agents keep their own
  conversation memory.
- `<session id>`: the sender's phone number, digits only, if you can see it;
  otherwise `default`. Use the SAME id for every message from the same person.

## Replying

The script prints one JSON object. **Send its `reply` field to the user
exactly as it is.** It is already formatted for WhatsApp (`*bold*`, `_italic_`,
emoji cards, sources line). Don't add to it, summarise it, re-order it, or
answer from your own knowledge.

- If `reply` asks a question (budget, which city, which listing), send it as-is
  and wait for the answer.
- If the output can't be parsed or the command fails, reply:
  "Sorry, I hit an issue. Please try again."
- An email draft in `reply` is **not sent**. When the user replies "approve",
  "send it" or "cancel", pass that message to this script like any other message:
  it sends (or discards) the pending draft only on an explicit approval.
  Never send email yourself, and never say "approve" on the user's behalf.

## What it routes (for reference)

| intent     | agent                                  | example |
|------------|----------------------------------------|---------|
| search     | propertySearchAgent / semanticSearchAgent | "3 bed homes in Irvine under $1.2M", "charming craftsman in Pasadena" |
| market     | marketStatsAgent                       | "Are prices rising in Pasadena?", "Compare Irvine and Pasadena" |
| recommend  | recommendationAgent                    | "more like #2", "is #3 overpriced?" |
| knowledge  | ragAgent                               | "What does DOM mean?", "What columns are in california_sold?" |
| email      | emailDraftAgent (draft only)           | "email me these listings at me@example.com", "email me the weekly market report for Pasadena at me@example.com" |
| email_send | emailSendAgent (whole message only)    | "approve", "send it", "cancel" |
| mixed      | several of the above (in parallel)     | "Find me affordable homes in Pasadena and tell me whether prices are rising." |

## Maintainers

- Routing is rule-based (`scripts/intent.py`): the message is split into clauses
  and each clause is classified, so one message can carry several intents.
  Gemini is used only when no rule matches (set `ORCH_NO_LLM=1` to disable).
- `--dry-run` prints the intent and plan without running any agent:
  `venv\Scripts\python.exe skills\orchestrator\scripts\orchestrate.py "<msg>" --dry-run`
- Agents run as subprocesses (`scripts/agents.py`); independent agents run in
  parallel, and the email draft runs last so it can summarise their results.
  If one agent fails, the others' sections are still sent with a short warning.
- Remembers `lastIntent` / `lastCity` per user (in `state/search_sessions.json`)
  so "what about Irvine?" follows the previous topic.
- Tests: `venv\Scripts\python.exe skills\orchestrator\scripts\test_orchestrator.py`
  (offline, fake agents). `ORCH_LIVE=1` also runs the handbook example end to end.
