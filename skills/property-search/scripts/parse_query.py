#!/usr/bin/env python3
"""Parse a free-text property search message into structured rets_property filters.

Usage:
    python parse_query.py "3-bedroom condos in Irvine under $1.5M with a pool"

Prints a single JSON object to stdout. Stdlib only — no venv/install required.

Week 2 fields (filter -> rets_property column, handbook pages 4-5):
    city     -> L_City
    maxPrice -> L_SystemPrice
    beds     -> L_Keyword2       (minimum)
    baths    -> LM_Dec_3         (minimum)
    sqft     -> LM_Int2_3        (minimum)
    type     -> L_Type_
    pool     -> PoolPrivateYN
    hasView  -> ViewYN
    maxHoa   -> AssociationFee

Week 4 additions (so follow-up messages can refine a search):
    clear     list of filter names the user asked to drop ("no pool", "any price")
    reset     True when the user wants to start a brand-new search
    nextPage  True for "show me more" / "next page"
    sort      price_asc | price_desc | newest | largest | fresh  (None = keep)
"""
import json
import re
import sys

# Order matters only for readability; matching uses word boundaries, so
# "Oakland"/"Highland" no longer match "land" and "townhouse" never matches "house".
TYPE_PATTERNS = [
    (r"single[\s-]?family|\bsfr\b|\bhouses?\b", "SingleFamilyResidence"),
    (r"\btown\s?(?:home|house)s?\b", "Townhouse"),
    (r"\bcondo(?:minium)?s?\b", "Condominium"),
    (r"\bduplex(?:es)?\b", "Duplex"),
    (r"\bmanufactured\b|\bmobile homes?\b", "ManufacturedOnLand"),
    (r"\b(?:vacant |raw )?land\b", "UnimprovedLand"),
]

AMOUNT = r"\$?\s?([\d,]*\.?\d+)\s*(k|m|mil|million|thousand)?\b"

# "in Irvine", ending at a keyword, punctuation, or end of text.
CITY_STOP = (
    r"(?=\s+(?:under|below|with|without|at|for|that|which|and|priced|between|"
    r"less|up|max|no|near|around|over|from|any|only)\b|\s*[,.?!]|\s*$)"
)
CITY_RE = re.compile(r"\bin\s+([A-Za-z][A-Za-z\s.'-]*?)" + CITY_STOP, re.IGNORECASE)
CITY_SWITCH_RE = re.compile(
    r"\b(?:what about|how about|try|switch to|look in|change (?:the )?city to)\s+"
    r"([A-Za-z][A-Za-z\s.'-]*?)(?:\s+instead)?(?=\s*[,.?!]|\s*$)",
    re.IGNORECASE,
)
# Words that look like a city after "in" but are not one ("in a good area").
NOT_A_CITY = {"a", "an", "the", "my", "our", "your", "any", "budget", "total"}

PRICE_RE = re.compile(
    r"\b(?:under|below|less than|up to|max(?:imum)?|at most|no more than|"
    r"budget(?: is| of)?|cap(?: of)?)\s+" + AMOUNT,
    re.IGNORECASE,
)
# A bare money amount ("$1.2M", "900k") — used only when no other price/HOA matched,
# so a one-word reply to "What's your budget?" still works.
BARE_MONEY_RE = re.compile(r"\$\s?([\d,]*\.?\d+)\s*(k|m|mil|million|thousand)?\b|"
                           r"\b([\d,]*\.?\d+)\s*(k|m|mil|million)\b", re.IGNORECASE)
BEDS_RE = re.compile(r"(\d+)\s*\+?[\s-]*(?:bed|beds|bedroom|bedrooms|br|bd)\b", re.IGNORECASE)
BATHS_RE = re.compile(r"(\d+(?:\.5)?)\s*\+?[\s-]*(?:bath|baths|bathroom|bathrooms|ba)\b",
                      re.IGNORECASE)
SQFT_RE = re.compile(r"([\d,]+)\s*\+?\s*(?:sqft|sq\.?\s?ft|square feet)", re.IGNORECASE)
HOA_RE = re.compile(r"hoa\s*(?:fees?\s*)?(?:under|below|less than|<=?|max)?\s*\$?([\d,]+)",
                    re.IGNORECASE)

NEG = r"(?:no|without|don'?t need(?: a)?|not? need(?: a)?|skip the|drop the|remove the)\s+(?:a\s+)?"
POOL_NEG_RE = re.compile(NEG + r"pool", re.IGNORECASE)
POOL_RE = re.compile(r"\bpool\b", re.IGNORECASE)
VIEW_NEG_RE = re.compile(NEG + r"views?\b", re.IGNORECASE)
VIEW_RE = re.compile(r"\bviews?\b", re.IGNORECASE)

CLEAR_PATTERNS = {
    "maxPrice": r"\b(?:any|no) (?:price|budget)\b|no price (?:limit|cap)|remove the (?:price|budget)",
    "type": r"\bany (?:type|kind)\b|\bdoesn'?t matter what type\b",
    "beds": r"\bany (?:number of )?bed(?:room)?s\b",
    "baths": r"\bany (?:number of )?bath(?:room)?s\b",
    "maxHoa": r"\b(?:any|no) hoa (?:limit|cap|max)\b",
    "city": r"\banywhere\b|\bany city\b",
}

RESET_RE = re.compile(
    r"\b(?:start over|new search|reset|clear (?:my |the )?search|forget (?:that|it|my search)|"
    r"something (?:else|different) entirely)\b",
    re.IGNORECASE,
)
NEXT_PAGE_RE = re.compile(
    r"\b(?:show (?:me )?more|more results|next page|next (?:\d+ )?(?:ones|results|listings)|see more)\b",
    re.IGNORECASE,
)
SORT_PATTERNS = [
    (r"\b(?:most expensive|highest price|priciest|luxury)\b", "price_desc"),
    (r"\b(?:cheapest|lowest price|least expensive|most affordable)\b", "price_asc"),
    (r"\b(?:newest|newer|most recently built|new construction)\b", "newest"),
    (r"\b(?:biggest|largest|most space|most square feet)\b", "largest"),
    (r"\b(?:just listed|newest listings?|most recent listings?|fresh(?:est)? listings?)\b", "fresh"),
]


def _to_number(num: str, suffix: str | None) -> int:
    value = float(num.replace(",", ""))
    s = (suffix or "").lower()
    if s in ("k", "thousand"):
        value *= 1_000
    elif s in ("m", "mil", "million"):
        value *= 1_000_000
    return int(value)


def _find_city(query: str) -> str | None:
    for regex in (CITY_SWITCH_RE, CITY_RE):
        m = regex.search(query)
        if m:
            city = re.sub(r"\s+", " ", m.group(1)).strip(" .'-")
            if city and city.split()[0].lower() not in NOT_A_CITY:
                # Normalise "san diego" -> "San Diego" (DB collation is case-insensitive
                # anyway; this is just for clean display).
                return " ".join(w if w.isupper() else w.capitalize() for w in city.split())
    return None


def parse_property_query(query: str) -> dict:
    q = query.strip()
    q_lower = q.lower()

    hoa_match = HOA_RE.search(q)
    # Skip a price phrase that is really the HOA cap ("HOA under $500").
    price_match = next(
        (m for m in PRICE_RE.finditer(q)
         if not (hoa_match and hoa_match.start() <= m.start() < hoa_match.end())),
        None,
    )
    max_price = None
    if price_match:
        max_price = _to_number(price_match.group(1), price_match.group(2))
    elif not hoa_match:
        bare = BARE_MONEY_RE.search(q)
        if bare:
            num = bare.group(1) or bare.group(3)
            suffix = bare.group(2) or bare.group(4)
            candidate = _to_number(num, suffix)
            if candidate >= 50_000:  # ignore "$500" etc. — too small to be a home budget
                max_price = candidate

    beds_match = BEDS_RE.search(q)
    baths_match = BATHS_RE.search(q)
    sqft_match = SQFT_RE.search(q)

    prop_type = next((t for pat, t in TYPE_PATTERNS if re.search(pat, q_lower)), None)

    clear = [field for field, pat in CLEAR_PATTERNS.items() if re.search(pat, q_lower)]
    pool = None
    if POOL_NEG_RE.search(q):
        clear.append("pool")
    elif POOL_RE.search(q):
        pool = "True"
    has_view = None
    if VIEW_NEG_RE.search(q):
        clear.append("hasView")
    elif VIEW_RE.search(q):
        has_view = "True"

    sort = next((s for pat, s in SORT_PATTERNS if re.search(pat, q_lower)), None)

    return {
        "city": _find_city(q),
        "maxPrice": max_price,
        "beds": int(beds_match.group(1)) if beds_match else None,
        "baths": float(baths_match.group(1)) if baths_match else None,
        "sqft": int(sqft_match.group(1).replace(",", "")) if sqft_match else None,
        "type": prop_type,
        "pool": pool,
        "hasView": has_view,
        "maxHoa": int(hoa_match.group(1).replace(",", "")) if hoa_match else None,
        # Week 4 conversation controls
        "clear": sorted(set(clear)),
        "reset": bool(RESET_RE.search(q)),
        "nextPage": bool(NEXT_PAGE_RE.search(q)),
        "sort": sort,
    }


FILTER_KEYS = ("city", "maxPrice", "beds", "baths", "sqft", "type", "pool", "hasView", "maxHoa")


if __name__ == "__main__":
    raw_query = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    print(json.dumps(parse_property_query(raw_query)))
