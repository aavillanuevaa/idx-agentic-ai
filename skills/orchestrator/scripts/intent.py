"""Week 9 — intent classification for the orchestrator.

classify_intent(message, context) -> {
    "intent":  "search" | "market" | "recommend" | "knowledge" | "email" | "mixed" | "unknown",
    "intents": ordered list of the single intents found (mixed = more than one),
    "searchMode": "structured" | "semantic"   (only when "search" is in intents),
    "clauses": {intent: [clause, ...]}         which part of the message triggered it,
    "classifier": "rules" | "llm" | "context",
}

Rules first (fast, free, testable offline). The message is split into clauses
("Find homes in Pasadena" / "tell me whether prices are rising") and each clause
is classified on its own, so one message can carry several intents. Only when
no rule fires does it fall back to a Gemini classification (optional).

Stdlib + property-search/parse_query.py only, so the tests run without the venv.
"""
import json
import os
import re
import sys
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS_DIR / "property-search" / "scripts"))
from parse_query import parse_property_query  # noqa: E402

INTENTS = ("search", "market", "recommend", "knowledge", "email")

# ------------------------------------------------------------------ patterns

ORDINAL = r"(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)"
LISTING_REF = rf"(?:#\s*\d+|number\s+\d+|the\s+{ORDINAL}(?:\s+one)?|that\s+one|this\s+one|it)"

RECOMMEND_RE = re.compile(
    rf"\b(?:similar|more\s+like|anything\s+like|something\s+like|homes?\s+like|ones?\s+like|"
    rf"places?\s+like|comparable\s+to|recommend(?:ations?)?|"
    rf"is\s+{LISTING_REF}\s+(?:a\s+)?(?:good|fair|bad|great|reasonable)\s+(?:price|deal|buy|value)|"
    rf"is\s+{LISTING_REF}\s+(?:over|under)[\s-]?priced|"
    rf"overpriced|underpriced|over-priced|under-priced|good\s+(?:price|deal|value)|"
    rf"fair\s+price|price\s+check|worth\s+(?:it|the\s+price))\b|like\s+#\s*\d+",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(
    r"\b(?:e-?mail|draft\s+(?:an?\s+|the\s+)?(?:email|message|note|summary)|"
    r"send\s+(?:this|that|it|them|these|those|me|my\s+client|him|her|to)\b|"
    r"write\s+(?:up|an?\s+email)|mail\s+(?:it|this|them))",
    re.IGNORECASE,
)

MARKET_RE = re.compile(
    r"\b(?:median|average|avg|mean\s+price|price(?:s)?\s+per\s+(?:sq|square)|per\s+(?:sq\.?\s*ft|square\s+f(?:oo|ee)t)|"
    r"\$\s*/\s*sq|ppsf|(?<!on\sthe\s)markets?|trend|trends|trending|"
    r"prices?\s+(?:are\s+|is\s+)?(?:rising|going\s+up|going\s+down|falling|dropping|increasing|"
    r"decreasing|climbing|up|down|changing)|(?:rising|falling|dropping)\s+prices|"
    r"whether\s+prices|are\s+prices|good\s+time\s+to\s+(?:buy|sell)|appreciat\w*|inventory|"
    r"months\s+of\s+supply|supply|over\s+asking|under\s+asking|above\s+asking|bidding\s+wars?|"
    r"how\s+fast|selling\s+(?:fast|quickly)|sell\s+(?:fast|quickly)|how\s+long\s+(?:do|does|are)\s+homes|"
    r"compare|comparison|versus|vs\.?|leaderboard|"
    r"(?:most|least)\s+expensive\s+(?:cities|city|areas?|zips?|neighborhoods?)|"
    r"(?:cheapest|priciest|hottest|fastest)\s+(?:cities|city|areas?|markets?)|top\s+\d+\s+cities|"
    r"how\s+(?:much|expensive)\s+(?:are|is|do)\s+(?:homes|houses|condos|things|it)|"
    r"(?:homes|houses|condos)\s+(?:selling|going)\s+for|sold\s+for|sales?\s+volume|"
    r"(?:list|sale)[\s-]+to[\s-]+(?:close|list)\s+(?:ratio|%|percent)?\s*(?:in|for)\b)",
    re.IGNORECASE,
)

KNOWLEDGE_RE = re.compile(
    r"\b(?:what\s+(?:does|do)\s+.+?\s+(?:mean|stand\s+for)|meaning\s+of|define|definition\s+of|"
    r"stands?\s+for|difference\s+between|what(?:'s|\s+is|\s+are)\s+the\s+difference|"
    r"explain\s+(?:what|how|the)|what\s+(?:columns|fields)|which\s+(?:columns|fields)|"
    r"columns?\s+(?:in|of|are\s+in)|fields?\s+(?:in|of)\s+(?:the\s+)?\w+_\w+|"
    r"how\s+is\s+.+?\s+(?:calculated|computed|defined|measured)|"
    r"what\s+(?:kind|type)\s+of\s+(?:data|field|column))",
    re.IGNORECASE,
)
# Short definitional question: "What is escrow?", "What's a contingency?", "What is LM_Int2_3?"
SHORT_DEFINITION_RE = re.compile(
    r"^\s*(?:so\s+|and\s+|also\s+)?(?:what(?:'s|\s+is|\s+are|s)|whats)\s+(?:an?\s+)?"
    r"(?!the\s+(?:median|average|price|market))[\w\-/ ]{1,40}?\s*\??\s*$",
    re.IGNORECASE,
)
# Field-name-looking tokens: LM_Int2_3, L_SystemPrice, california_sold, ListPrice, StandardStatus
IDENTIFIER_RE = re.compile(r"\b(?:[A-Za-z]+_[A-Za-z0-9_]+|[a-z]+[A-Z][A-Za-z]+|[A-Z][a-z]+[A-Z][A-Za-z]+)\b")

# A clause asks for listings when a search verb points at a home noun.
HOME_NOUN = (r"(?:homes?|houses?|condos?|condominiums?|townhomes?|townhouses?|properties|property|"
             r"listings?|places?|apartments?|units?|single[\s-]family|duplex(?:es)?|"
             r"\d+\s*\+?[\s-]*(?:bed|beds|bedroom|bedrooms|br|bd)s?)")
SEARCH_RE = re.compile(
    rf"\b(?:show|find|search|look(?:ing)?\s+(?:for|at)|get|pull\s+up|want|need|any|list|browse)\b"
    rf"[^.?!]{{0,50}}?\b{HOME_NOUN}\b|\bfor\s+sale\b|\bon\s+the\s+market\s+in\b|\bactive\s+listings?\b",
    re.IGNORECASE,
)
# "Find something charming with character" — a search verb + a descriptive word, no noun.
SEARCH_VERB_ONLY_RE = re.compile(r"^\s*(?:show|find|search|looking\s+for|i\s*'?m\s+looking\s+for|get)\b", re.IGNORECASE)

# Descriptive / "vibe" words -> semantic-search instead of structured search.
DESCRIPTIVE_RE = re.compile(
    r"\b(?:charming|cozy|cosy|character|craftsman|modern|contemporary|mid[\s-]?century|spanish|"
    r"victorian|colonial|ranch[\s-]style|farmhouse|cottage|bungalow|bright|airy|natural\s+light|"
    r"sunny|quiet|peaceful|serene|walkable|walk\s+to|near\s+(?:the\s+)?(?:beach|park|cafes?|"
    r"shops|downtown|schools?)|beach|ocean|mountain\s+views?|open\s+(?:floor\s+plan|kitchen|"
    r"concept|layout)|updated|remodeled|renovated|move[\s-]in\s+ready|fixer|spacious|"
    r"big\s+(?:backyard|yard|kitchen)|large\s+(?:backyard|yard)|backyard|garden|private|"
    r"family[\s-]friendly|vibe|feel|style|hardwood|high\s+ceilings|vaulted|cul[\s-]de[\s-]sac)\b",
    re.IGNORECASE,
)

FILTER_KEYS = ("maxPrice", "beds", "baths", "sqft", "type", "pool", "hasView", "maxHoa")
CLAUSE_SPLIT_RE = re.compile(
    r"\s*(?:[?!;]+|\.(?=\s|$)|,?\s+and\s+(?:also\s+)?(?=(?:tell|show|find|what|how|is|are|give|"
    r"let|can|could|send|email|draft|write|explain|compare|check|recommend|search|look)\b)|"
    r",?\s+(?:also|plus|then)\s+)\s*",
    re.IGNORECASE,
)
CITY_SWITCH_ONLY_RE = re.compile(
    r"^\s*(?:what|how)\s+about\s+(?:in\s+)?[A-Za-z][A-Za-z\s.'-]*\??\s*$|"
    r"^\s*(?:and\s+)?(?:in\s+)?[A-Z][A-Za-z\s.'-]{2,30}\s+(?:instead|too)\??\s*$|"
    r"^\s*(?:same|that|it|this)\s+(?:for|in)\s+[A-Za-z][A-Za-z\s.'-]*\??\s*$",
    re.IGNORECASE,
)


def split_clauses(message: str) -> list[str]:
    parts = [p.strip(" ,") for p in CLAUSE_SPLIT_RE.split(message or "")]
    return [p for p in parts if p and re.search(r"[A-Za-z0-9]", p)]


def _filter_signal(text: str) -> bool:
    """True when the text carries structured search filters or search controls."""
    parsed = parse_property_query(text)
    return (any(parsed.get(k) for k in FILTER_KEYS) or bool(parsed.get("clear"))
            or parsed.get("reset") or parsed.get("nextPage") or bool(parsed.get("sort")))


def classify_clause(clause: str) -> set[str]:
    found: set[str] = set()
    if EMAIL_RE.search(clause):
        found.add("email")
    if RECOMMEND_RE.search(clause):
        found.add("recommend")
    knowledge = bool(KNOWLEDGE_RE.search(clause))
    market = bool(MARKET_RE.search(clause))
    if not knowledge and SHORT_DEFINITION_RE.match(clause) and not market:
        knowledge = True
    if knowledge and market:
        # "What is the list-to-close ratio in Irvine?" -> a number for a place = market.
        # "What does DOM mean?" -> definition. Definitional verbs win; "in <Place>" goes to market.
        definitional = re.search(r"\bmean\b|stand\s+for|define|definition|difference|explain|how\s+is",
                                 clause, re.IGNORECASE)
        if definitional:
            market = False
        else:
            knowledge = False
    if knowledge:
        found.add("knowledge")
    if market:
        found.add("market")
    if SEARCH_RE.search(clause) and "recommend" not in found:
        found.add("search")
    elif SEARCH_VERB_ONLY_RE.search(clause) and DESCRIPTIVE_RE.search(clause) and "recommend" not in found:
        found.add("search")
    elif not found and DESCRIPTIVE_RE.search(clause) and re.search(rf"\b{HOME_NOUN}\b", clause, re.IGNORECASE):
        # "quiet modern home with an open kitchen in Irvine" — a description of a home.
        found.add("search")
    elif not found and _filter_signal(clause):
        # Follow-ups like "under 900k", "with a pool", "show me more", "only condos".
        found.add("search")
    # "Email me the median price in Irvine" -> email + market; "email me these" -> email only.
    return found


def classify_rules(message: str) -> dict:
    clauses = split_clauses(message)
    by_intent: dict[str, list[str]] = {}
    for clause in clauses or [message]:
        for intent in classify_clause(clause):
            by_intent.setdefault(intent, []).append(clause)
    if not by_intent:
        # Whole-message pass catches signals the splitter cut apart.
        for intent in classify_clause(message):
            by_intent.setdefault(intent, []).append(message)
    # Asking for similar homes / a price check already covers "show me" in the same message.
    if "recommend" in by_intent:
        by_intent.pop("search", None)
    return by_intent


def _ordered(intents) -> list[str]:
    return [i for i in INTENTS if i in intents]


def _final(by_intent: dict, message: str, classifier: str) -> dict:
    intents = _ordered(by_intent)
    if not intents:
        intent = "unknown"
    elif len(intents) == 1:
        intent = intents[0]
    else:
        intent = "mixed"
    out = {"intent": intent, "intents": intents, "clauses": by_intent, "classifier": classifier}
    if "search" in intents:
        search_text = " ".join(by_intent.get("search") or [message])
        out["searchMode"] = "semantic" if DESCRIPTIVE_RE.search(search_text) else "structured"
    return out


# ------------------------------------------------------------------ optional LLM fallback

LLM_PROMPT = (
    "Classify a message sent to a California real-estate assistant. Possible intents:\n"
    "search (find homes for sale / refine a home search), market (prices, trends, stats for a place), "
    "recommend (homes similar to one already shown, or a price check on one), "
    "knowledge (what a real-estate term, MLS field or database column means), "
    "email (draft an email). A message can have several intents, or none (greetings, off-topic).\n"
    'Reply with JSON only: {"intents": [...]}\n\nMessage: '
)


def classify_llm(message: str) -> list[str] | None:
    """Gemini fallback. Returns None when unavailable (no key, offline, disabled)."""
    if os.environ.get("ORCH_NO_LLM") == "1":
        return None
    try:
        sys.path.insert(0, str(SKILLS_DIR / "semantic-search" / "scripts"))
        from embeddings import API_BASE, _config, _post  # noqa: E402
        cfg = _config()
        if not cfg.get("api_key"):
            return None
        model = os.environ.get("GEMINI_CHAT_MODEL") or "gemini-3.8-flash"
        body = {
            "contents": [{"role": "user", "parts": [{"text": LLM_PROMPT + message}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 512,
                                 "responseMimeType": "application/json"},
        }
        data = _post(f"{API_BASE}/models/{model}:generateContent", body, cfg["api_key"])
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        intents = json.loads(text).get("intents") or []
        return [i for i in intents if i in INTENTS]
    except Exception:
        return None


# ------------------------------------------------------------------ entry point

def classify_intent(message: str, context: dict | None = None) -> dict:
    """context: {"lastIntent": ..., "lastCity": ...} from the user's session (optional)."""
    context = context or {}
    message = (message or "").strip()
    by_intent = classify_rules(message)

    # "What about Pasadena?" right after a market answer is a market follow-up,
    # not a new home search (property-search would also treat it as a city switch).
    if CITY_SWITCH_ONLY_RE.match(message):
        last = context.get("lastIntent") if context.get("lastIntent") in ("market", "search") else "search"
        return _final({last: [message]}, message, "context")
    if by_intent:
        return _final(by_intent, message, "rules")

    if len(message.split()) >= 3:
        llm = classify_llm(message)
        if llm:
            return _final({i: [message] for i in llm}, message, "llm")
    return _final({}, message, "rules")


if __name__ == "__main__":
    print(json.dumps(classify_intent(" ".join(sys.argv[1:])), indent=2))
