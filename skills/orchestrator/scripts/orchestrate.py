#!/usr/bin/env python3
"""Week 9 — Multi-Agent Orchestration: the single entry point for every user message.

    orchestrate(query, userId):
        intent = classifyIntent(query)        # search | market | recommend | knowledge | email | mixed
        route to one agent, or split across several (independent ones run in parallel),
        then merge everything into one WhatsApp-ready reply (formatCombinedResponse).

Usage
    python orchestrate.py "<the user's message, verbatim>" --session <sender digits>
    python orchestrate.py "<message>" --dry-run        # show the routing plan, run nothing

Prints one JSON object:
    {"sessionId", "intent", "intents", "agents", "plan", "reply", "results", "timingsMs", "classifier"}
`reply` is the finished WhatsApp message.

Execution plan
    phase 1 (parallel): propertySearch | semanticSearch, marketStats, recommendation, rag
    phase 2 (after):    emailDraft — it summarises whatever phase 1 produced
    Week 11: a message that is only "approve" / "send it" / "cancel" skips all of the above and
    goes to emailSend, which sends (or discards) the pending draft. Nothing else ever sends.
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(SCRIPTS_DIR.parents[1] / "property-search" / "scripts"))

import agents as ag  # noqa: E402
from formatters import FALLBACK_REPLY, GREETING_REPLY, format_combined_response  # noqa: E402
from intent import classify_intent  # noqa: E402
import session as session_store  # noqa: E402

ERROR_REPLY = "Sorry, I hit an issue. Please try again."
GREETING_RE = re.compile(r"^\s*(?:hi|hello|hey|yo|hiya|good\s+(?:morning|afternoon|evening)|help|"
                         r"what\s+can\s+you\s+do)\b[\s!.?]*\w*[\s!.?]*$", re.IGNORECASE)
SECTION_ORDER = {"search": 0, "recommend": 1, "market": 2, "knowledge": 3, "email": 4}


def _context(sess: dict) -> dict:
    orch = sess.get("orchestrator") or {}
    return {"lastIntent": orch.get("lastIntent"),
            "city": (sess.get("filters") or {}).get("city") or orch.get("lastCity")}


def _first_position(message: str, clauses: list[str]) -> int:
    positions = [message.find(c) for c in clauses if c and message.find(c) >= 0]
    return min(positions) if positions else len(message)


def plan(message: str, classification: dict) -> list[dict]:
    """Ordered steps: [{"intent", "agent", "input", "phase"}]."""
    by = classification.get("clauses") or {}
    single = len(classification["intents"]) == 1
    steps = []
    for intent in classification["intents"]:
        text = message if single else " ".join(by.get(intent) or [message])
        if intent == "search":
            agent = "semanticSearchAgent" if classification.get("searchMode") == "semantic" else "propertySearchAgent"
            text = message   # search parsers need the city/price even if they sit in another clause
        elif intent == "market":
            agent, text = "marketStatsAgent", message   # location may sit in another clause
        elif intent == "recommend":
            agent = "recommendationAgent"
        elif intent == "knowledge":
            agent = "ragAgent"
        else:
            agent = "emailDraftAgent"
        steps.append({"intent": intent, "agent": agent, "input": text,
                      "phase": 2 if intent == "email" else 1,
                      "position": _first_position(message, by.get(intent) or [])})
    # Reply sections follow the order the user asked in; email always last.
    steps.sort(key=lambda s: (s["phase"], s["position"], SECTION_ORDER[s["intent"]]))
    return steps


def _run_step(step: dict, session_id: str, context: dict, mixed: bool, runner) -> dict:
    agent, text = step["agent"], step["input"]
    if agent == "propertySearchAgent":
        return ag.property_search_agent(text, session_id, runner, mixed=mixed)
    if agent == "semanticSearchAgent":
        return ag.semantic_search_agent(text, session_id, runner)
    if agent == "marketStatsAgent":
        return ag.market_stats_agent(text, context, runner)
    if agent == "recommendationAgent":
        return ag.recommendation_agent(text, session_id, runner)
    if agent == "ragAgent":
        return ag.rag_agent(text, runner)
    raise ValueError(f"unknown agent {agent}")


def _email_inputs(results: list[dict]) -> tuple[list | None, dict | None]:
    listings, market = None, None
    for r in results:
        if not r.get("ok"):
            continue
        d = r.get("data") or {}
        if r["agent"] in ("propertySearchAgent", "semanticSearchAgent") and d.get("results"):
            listings = (listings or []) + d["results"]
        elif r["agent"] == "recommendationAgent" and d.get("recommendations"):
            listings = (listings or []) + d["recommendations"]
        elif r["agent"] == "marketStatsAgent" and (d.get("soldCount") or d.get("comparison")):
            market = d
    return listings, market


def orchestrate(message: str, user_id: str = "default", runner=None,
                load_session=None, save_session=None, dry_run: bool = False) -> dict:
    runner = runner or ag.subprocess_runner
    load_session = load_session or session_store.get_session
    save_session = save_session or session_store.update_session
    t0 = time.perf_counter()

    # Week 11: a message that is ONLY "approve" / "send it" / "cancel" decides the pending email
    # draft. Approval inside a longer request ("find homes and send it") never reaches here.
    if ag.is_email_decision(message):
        out = {"sessionId": user_id, "intent": "email_send", "intents": ["email_send"],
               "classifier": "rules", "searchMode": None,
               "plan": [{"intent": "email_send", "agent": "emailSendAgent", "phase": 1}],
               "agents": ["emailSendAgent"]}
        if dry_run:
            return out
        result = ag.email_send_agent(message, user_id, runner)
        out["reply"] = format_combined_response([result])
        out["results"] = {result["agent"]: result.get("data") if result.get("ok") else {"error": result.get("error")}}
        out["timingsMs"] = {result["agent"]: result["ms"], "total": round((time.perf_counter() - t0) * 1000)}
        return out

    sess = load_session(user_id)
    context = _context(sess)
    classification = classify_intent(message, context)
    steps = plan(message, classification)
    out = {"sessionId": user_id, "intent": classification["intent"], "intents": classification["intents"],
           "classifier": classification["classifier"], "searchMode": classification.get("searchMode"),
           "plan": [{k: s[k] for k in ("intent", "agent", "phase")} for s in steps],
           "agents": [s["agent"] for s in steps]}
    if dry_run:
        return out
    if not steps:
        reply = GREETING_REPLY if GREETING_RE.match(message or "") else FALLBACK_REPLY
        out.update(reply=reply, results={}, timingsMs={"total": round((time.perf_counter() - t0) * 1000)})
        return out

    mixed = classification["intent"] == "mixed"
    phase1 = [s for s in steps if s["phase"] == 1]
    results: list[dict] = []
    if len(phase1) > 1:
        # Independent agents run concurrently (handbook: Promise.all).
        with ThreadPoolExecutor(max_workers=len(phase1)) as pool:
            futures = [pool.submit(_run_step, s, user_id, context, mixed, runner) for s in phase1]
            results = [f.result() for f in futures]
    elif phase1:
        results = [_run_step(phase1[0], user_id, context, mixed, runner)]

    for s in steps:
        if s["phase"] == 2:   # email draft summarises what phase 1 produced (or the last results)
            listings, market = _email_inputs(results)
            results.append(ag.email_draft_agent(s["input"] if not mixed else message, user_id, runner,
                                                listings=listings, market=market))

    out["reply"] = format_combined_response(results)
    out["results"] = {r["agent"]: (r.get("data") if r.get("ok") else {"error": r.get("error")}) for r in results}
    out["timingsMs"] = {**{r["agent"]: r["ms"] for r in results},
                        "total": round((time.perf_counter() - t0) * 1000)}

    # Remember what this conversation is about, for follow-ups like "what about Pasadena?"
    main_intent = next((i for i in classification["intents"] if i != "email"), None)
    city = context.get("city")
    for r in results:
        d = r.get("data") or {}
        city = (d.get("filters") or {}).get("city") or (d.get("filtersApplied") or {}).get("city") or (
            d.get("location") if d.get("locationType") == "city" else None) or city
    try:
        save_session(user_id, {"orchestrator": {"lastIntent": main_intent or context.get("lastIntent"),
                                                "lastCity": city}})
    except Exception:
        pass   # state is a convenience; never fail the reply over it
    return out


def normalize_session_id(session_id: str) -> str:
    """'+1 (850) 543-4769', '+18505434769' and '18505434769' are the same WhatsApp sender.
    The OpenClaw agent passes the number inconsistently, which would split one person's
    memory (filters, last results, pending email) across several sessions."""
    sid = (session_id or "").strip() or "default"
    digits = re.sub(r"[\s()+.-]", "", sid)
    return digits if re.fullmatch(r"\d{7,15}", digits) else sid


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("message")
    ap.add_argument("--session", default="default")
    ap.add_argument("--dry-run", action="store_true", help="classify and plan only")
    args = ap.parse_args()
    args.session = normalize_session_id(args.session)
    try:
        out = orchestrate(args.message, args.session, dry_run=args.dry_run)
    except Exception as e:   # handbook onWhatsAppMessage: never leave the user without a reply
        out = {"sessionId": args.session, "intent": "error", "reply": ERROR_REPLY, "error": str(e)}
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(out, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
