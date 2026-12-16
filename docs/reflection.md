# Reflection

## What I built

A WhatsApp real estate assistant on OpenClaw and Gemini that answers from two MLS tables.
One orchestrator routes each message to six agents: search, market stats, semantic search,
recommendations, RAG, and email. They run in parallel where possible and return one reply.
Email follows a draft, approve, send flow. Everything in the handbook's demo works live
over WhatsApp.

## What worked

- **Rules first, LLM as fallback.** Intent routing and query parsing are regular
  expressions, with Gemini used only when the rules can't tell. That made routing fast,
  free, and testable. A wrong route shows up as a failing unit test, not a strange reply.
- **Python skills behind one entry point.** Each agent is a script that prints JSON. The
  orchestrator runs them as subprocesses, so I could test every agent on its own from the
  command line before wiring it to WhatsApp.
- **Medians and data cleaning.** The sold data has $1 sales, 50-sq-ft homes, close dates
  in 2072, and a few $40M outliers. Filtering bad rows and reporting medians made the
  market numbers believable.
- **Hybrid semantic search.** Embeddings alone missed exact words like "craftsman".
  Combining them with MySQL FULLTEXT fixed that.
- **Treating email as the dangerous part.** The sender is a separate script that only acts
  on a whole-message "approve" for a draft that exists, hasn't expired, and hasn't been
  sent. The tests break the gate on purpose to prove they catch it.

## What went wrong, and what I learned

- **Cost leak.** My Gemini credits ran out because OpenClaw's heartbeat ran every 30
  minutes inside a session that had grown to about 177k tokens. Each heartbeat re-sent the
  whole history. Turning off the heartbeat and resetting idle sessions brought the cost to
  about half a cent per message. Lesson: watch spending from day one, not after a 402 error.
- **The agent didn't follow instructions exactly.** The OpenClaw agent sometimes rewrote
  the user's message before passing it on, ran the orchestrator twice, or took 8–16
  attempts to call the tool correctly. Giving it one exact code template to fill in, plus
  strict rules ("run it once, don't change the text, don't rewrite the reply"), brought
  that down to 1–2 model calls per message.
- **Real users break parsers.** Live testing found bugs the unit tests didn't:
  - "any price" was read as part of the city name.
  - The bot asked for a budget again after already showing results.
  - "more like 2" fell back to the first listing.
  - A no-results hint was written for the agent, not for the user.

  Each one became a regression test.
- **Small setup details cost hours.** A 15-character password instead of a 16-letter App
  Password made Gmail drop the connection. The same phone number arriving as "+1…" and
  "1…" split one conversation into two sessions. Heavy apps on the same PC froze the
  gateway, and WhatsApp logged out.
- **The data isn't what the docs say.** The live tables have different column counts from
  the handbook. Bedrooms and baths are in legacy columns (`L_Keyword2`, `LM_Dec_3`), and the
  sold data stops in September 2026. Checking the real schema before writing queries saved
  a lot of debugging. [schema-notes.md](schema-notes.md) records what I found.

## What I'd change

- **Measure cost and latency from the start**, with a per-message log of model calls and
  tokens, rather than finding problems on the billing page.
- **Build a small evaluation set of real messages early** (mixed questions, follow-ups,
  typos) and run it after every change. The live bugs above would have been caught sooner.
- **Run the gateway on a dedicated machine or server** instead of my everyday PC, with a
  WhatsApp Business number instead of self-chat.
- **Use a proper vector store** if the index grows past a few cities. The numpy file is
  fine for about 1,000 listings, not for all 55k.
- **Finish the scheduled features.** Weekly market emails and new-listing alerts reuse the
  existing draft and send code, but they need a scheduler and an opt-in list.

## Choices that differed from the handbook

- Gemini instead of OpenAI, because of cost (the free-tier key covered development) and
  OpenClaw support.
- Rule-based routing with an LLM fallback, instead of sending every message to the LLM.
- Embeddings only for the demo cities (Pasadena and Irvine, 1,039 listings), not the whole
  table.
