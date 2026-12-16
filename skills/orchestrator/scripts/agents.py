"""Week 9 — agent registry for the orchestrator.

Each agent wraps one existing skill script and is called as a subprocess with the
venv Python (the same way OpenClaw calls the skills), so the skills stay independent
and two agents can run truly in parallel.

    propertySearchAgent   skills/property-search/scripts/search_properties.py   (rets_property)
    semanticSearchAgent   skills/semantic-search/scripts/semantic_search.py     (rets_property + embeddings)
    marketStatsAgent      skills/market-stats/scripts/market_stats.py           (california_sold)
    recommendationAgent   skills/recommendations/scripts/recommend.py           (+ sold comps)
    ragAgent              skills/rag/scripts/rag_answer.py                      (indexed docs)
    emailDraftAgent       skills/email-draft/scripts/email_draft.py             (draft only)
    emailSendAgent        skills/email-draft/scripts/email_send.py              (sends ONLY an approved draft)

Every agent returns {"agent", "ok", "data" | "error", "ms"}. The runner is injectable so
the test suite can replace the subprocesses with fakes.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

SKILLS_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS_DIR / "property-search" / "scripts"))
sys.path.insert(0, str(SKILLS_DIR / "email-draft" / "scripts"))
from parse_query import _find_city  # noqa: E402
from email_send import is_approval, is_cancel  # noqa: E402

SCRIPTS = {
    "propertySearchAgent": SKILLS_DIR / "property-search" / "scripts" / "search_properties.py",
    "semanticSearchAgent": SKILLS_DIR / "semantic-search" / "scripts" / "semantic_search.py",
    "marketStatsAgent": SKILLS_DIR / "market-stats" / "scripts" / "market_stats.py",
    "recommendationAgent": SKILLS_DIR / "recommendations" / "scripts" / "recommend.py",
    "ragAgent": SKILLS_DIR / "rag" / "scripts" / "rag_answer.py",
    "emailDraftAgent": SKILLS_DIR / "email-draft" / "scripts" / "email_draft.py",
    "emailSendAgent": SKILLS_DIR / "email-draft" / "scripts" / "email_send.py",
}
AGENT_TIMEOUT_S = int(os.environ.get("ORCH_AGENT_TIMEOUT", "150"))
WHATSAPP_LIMIT = 5      # listings per reply

# Runner signature: (agent_name, argv, stdin_text) -> parsed JSON dict (raises on failure)
Runner = Callable[[str, list, str | None], dict]


class AgentError(Exception):
    pass


def subprocess_runner(agent: str, argv: list, stdin_text: str | None = None) -> dict:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(SCRIPTS[agent]), *argv], input=stdin_text,
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=AGENT_TIMEOUT_S, env=env)
    except subprocess.TimeoutExpired:
        raise AgentError(f"timed out after {AGENT_TIMEOUT_S}s") from None
    out = (proc.stdout or "").strip()
    if not out:
        err = (proc.stderr or "").strip().splitlines()
        raise AgentError(err[-1] if err else f"exit code {proc.returncode}, no output")
    try:
        return json.loads(out.splitlines()[-1])
    except json.JSONDecodeError:
        raise AgentError("agent returned non-JSON output") from None


def call(agent: str, argv: list, runner: Runner, stdin_text: str | None = None) -> dict:
    t0 = time.perf_counter()
    try:
        data = runner(agent, argv, stdin_text)
        res = {"agent": agent, "ok": True, "data": data}
    except Exception as e:  # one agent failing must never take down the whole reply
        res = {"agent": agent, "ok": False, "error": str(e) or e.__class__.__name__}
    res["ms"] = round((time.perf_counter() - t0) * 1000)
    return res


# ------------------------------------------------------------------ market parameters

ZIP_RE = re.compile(r"\b9\d{4}\b")   # California ZIPs
COMPARE_RE = re.compile(
    r"\bcompare\s+(?:the\s+)?(?:market\s+(?:in|for)\s+)?(.+?)\s+(?:and|with|to|vs\.?|versus)\s+(.+?)"
    r"(?=\s+(?:markets?|prices?|for|on|in\s+terms|by)\b|[?.!,]|$)",
    re.IGNORECASE)
VS_RE = re.compile(r"([A-Z][\w .'-]*?)\s+(?:vs\.?|versus)\s+([A-Z][\w .'-]*?)(?=[?.!,]|$|\s+(?:market|prices?)\b)")
FOR_CITY_RE = re.compile(r"\b(?:for|of|around)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b")
POSSESSIVE_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})(?:'s)?\s+(?:market|prices|housing|real\s+estate)\b")
TRAILING_NOISE = re.compile(
    r"\s+(?:right\s+now|now|lately|these\s+days|currently|this\s+year|today|recently|anymore|"
    r"market|area|real\s+estate|housing|homes?|prices?|there)\s*$", re.IGNORECASE)
NOT_PLACES = {"homes", "houses", "condos", "prices", "price", "the", "me", "it", "this", "that",
              "market", "sale", "sq", "square", "average", "median", "buyers", "sellers", "now",
              "how", "what", "is", "are", "compare", "show", "tell", "the housing", "housing", "home",
              "current", "local", "overall", "whole", "draft", "send", "email"}
LEADERBOARD_RE = re.compile(
    r"\b(?:(?:most|least)\s+expensive|cheapest|priciest|hottest|fastest|top\s+\d+)\s+"
    r"(?:cities|city|areas?|markets?)|\b(?:cities|areas)\s+(?:with|by)\s+the\s+(?:highest|most|fastest)|leaderboard",
    re.IGNORECASE)
TYPE_WORDS = [(r"\bcondo", "condo"), (r"\btown\s?(?:home|house)", "townhouse"),
              (r"single[\s-]?family|\bhouses?\b", "single family")]


def _clean_place(p: str | None) -> str | None:
    if not p:
        return None
    p = re.sub(r"\s+", " ", p).strip(" .,'?!-")
    for _ in range(3):
        p = TRAILING_NOISE.sub("", p).strip(" .,'?!-")
    p = re.sub(r"^(?:the\s+)?(?:city\s+of\s+)?", "", p, flags=re.IGNORECASE)
    if not p or p.lower() in NOT_PLACES or len(p) > 40:
        return None
    return " ".join(w if w.isupper() or w.isdigit() else w.capitalize() for w in p.split())


def market_args(message: str, context: dict) -> tuple[list[str] | None, str | None]:
    """Returns (argv for market_stats.py, question-to-ask-if-location-missing)."""
    argv: list[str] = []
    low = message.lower()
    prop_type = next((t for pat, t in TYPE_WORDS if re.search(pat, low)), None)

    if LEADERBOARD_RE.search(message):
        by = "sold_count"
        if re.search(r"per\s+(?:sq|square)|\$/\s*sq|ppsf", low):
            by = "price_per_sqft"
        elif re.search(r"expensive|priciest", low):
            by = "price"
        elif re.search(r"fastest|quick", low):
            by = "dom"
        elif re.search(r"over\s+asking|list[\s-]to[\s-]close|competitive|hottest", low):
            by = "list_to_close"
        n = re.search(r"\btop\s+(\d+)", low)
        argv = ["--top", str(min(int(n.group(1)) if n else 10, 25)), "--by", by]
    else:
        places: list[str] = []
        m = COMPARE_RE.search(message) or VS_RE.search(message)
        if m:
            places = [p for p in (_clean_place(m.group(1)), _clean_place(m.group(2))) if p]
        places += [z for z in ZIP_RE.findall(message) if z not in places]
        if not places:
            for found in (_find_city(message),
                          (FOR_CITY_RE.search(message) or [None, None])[1],
                          (POSSESSIVE_RE.search(message) or [None, None])[1]):
                place = _clean_place(found)
                if place:
                    places.append(place)
                    break
        if not places and context.get("city"):
            places = [context["city"]]          # "are prices rising there?" -> the city in play
        if not places:
            return None, "Which city or ZIP code should I look at?"
        argv = places[:5]
    if prop_type:
        argv += ["--type", prop_type]
    return argv, None


# ------------------------------------------------------------------ recommendation target

ADDRESS_RE = re.compile(
    r"\b(\d{2,6}\s+(?:[NSEW]\.?\s+)?[A-Z][\w']*(?:\s+[A-Z][\w']*){0,3}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Way|Boulevard|Blvd|Court|Ct|Place|Pl|"
    r"Circle|Cir|Terrace|Ter|Parkway|Pkwy|Trail|Highway|Hwy))\b\.?", re.IGNORECASE)
LISTING_ID_RE = re.compile(r"\b(1\d{9})\b")
RANK_RE = re.compile(r"#\s*\d+|\bnumber\s+\d+\b|\b(?:first|second|third|fourth|fifth)\b", re.IGNORECASE)
# "more like 2", "similar to the 3rd", "is 4 overpriced": a bare result number, but not
# "like 3 beds" / "like 2 million" / "like 900k".
BARE_RANK_RE = re.compile(
    r"\b(?:like|to|than|is|about)\s+(?:the\s+|no\.?\s*)?(\d{1,2})(?:st|nd|rd|th)?\b"
    r"(?!\s*(?:\+|beds?|bedrooms?|br|bd|baths?|bathrooms?|ba|k|m|mil|million|thousand|sq|square|%|,\d|\.\d))",
    re.IGNORECASE)


def recommend_args(message: str) -> list[str]:
    if (m := LISTING_ID_RE.search(message)):
        return ["--listing-id", m.group(1)]
    if (m := ADDRESS_RE.search(message)):
        return ["--address", m.group(1)]
    if RANK_RE.search(message):
        return [message]
    if (m := BARE_RANK_RE.search(message)) and 1 <= int(m.group(1)) <= 50:
        return ["--rank", m.group(1)]
    # Handbook: recommendationAgent(session.lastResults?.[0]) — default to the top result.
    return ["--rank", "1"]


# ------------------------------------------------------------------ the agents

def property_search_agent(message: str, session_id: str, runner: Runner, mixed: bool = False) -> dict:
    argv = [message, "--session", session_id, "--limit", str(WHATSAPP_LIMIT)]
    if mixed:
        argv.append("--no-questions")     # in a combined answer, show listings instead of a question
    return call("propertySearchAgent", argv, runner)


def semantic_search_agent(message: str, session_id: str, runner: Runner) -> dict:
    return call("semanticSearchAgent", [message, "--session", session_id, "--top", str(WHATSAPP_LIMIT)], runner)


def market_stats_agent(message: str, context: dict, runner: Runner) -> dict:
    argv, question = market_args(message, context)
    if argv is None:
        return {"agent": "marketStatsAgent", "ok": True, "ms": 0,
                "data": {"status": "need_info", "question": question}}
    res = call("marketStatsAgent", argv, runner)
    res["args"] = argv
    return res


def recommendation_agent(message: str, session_id: str, runner: Runner) -> dict:
    argv = recommend_args(message) + ["--session", session_id, "--top", str(WHATSAPP_LIMIT)]
    return call("recommendationAgent", argv, runner)


def rag_agent(question: str, runner: Runner) -> dict:
    return call("ragAgent", [question], runner)


def email_draft_agent(message: str, session_id: str, runner: Runner,
                      listings: list | None = None, market: dict | None = None) -> dict:
    argv = [message, "--session", session_id]
    stdin_text = None
    if listings is not None or market is not None:
        argv.append("--stdin")
        stdin_text = json.dumps({"listings": listings, "market": market}, default=str)
    return call("emailDraftAgent", argv, runner, stdin_text)


def is_email_decision(message: str) -> bool:
    """True only when the WHOLE message approves or cancels the pending email draft."""
    return is_approval(message) or is_cancel(message)


def email_send_agent(message: str, session_id: str, runner: Runner) -> dict:
    """Week 11: send (or discard) the pending draft. email_send.py re-checks the approval itself."""
    return call("emailSendAgent", [message, "--session", session_id], runner)
