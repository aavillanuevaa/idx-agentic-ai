"""Week 9 — turn agent JSON into one WhatsApp-ready reply (handbook formatCombinedResponse).

Formatting follows each skill's SKILL.md card rules: WhatsApp markup (*bold*, _italic_),
no markdown tables or headers, and only numbers that are present in the agent's JSON.
"""
import re

DIVIDER = "\n\n— — —\n\n"

TYPE_LABELS = {"SingleFamilyResidence": "single family", "Condominium": "condo",
               "Townhouse": "townhouse", "ManufacturedOnLand": "manufactured",
               "UnimprovedLand": "land", "Duplex": "duplex"}


def money(v) -> str:
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "n/a"


def num(v, nd=0) -> str:
    try:
        return f"{float(v):,.{nd}f}"
    except (TypeError, ValueError):
        return "n/a"


def _baths(v) -> str:
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return "?"


def whatsapp_markup(text: str) -> str:
    """Markdown -> WhatsApp: **bold** -> *bold*, drop # headers, keep bullets."""
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"__(.+?)__", r"_\1_", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^(\s*)[-*]\s+", r"\1• ", text, flags=re.MULTILINE)
    return text.strip()


# ------------------------------------------------------------------ search

def _filters_line(filters: dict) -> str:
    parts = []
    if filters.get("city"):
        parts.append(filters["city"])
    if filters.get("maxPrice"):
        parts.append(f"under {money(filters['maxPrice'])}")
    if filters.get("type"):
        parts.append(TYPE_LABELS.get(filters["type"], filters["type"]))
    if filters.get("beds"):
        parts.append(f"{filters['beds']}+ beds")
    if filters.get("baths"):
        parts.append(f"{_baths(filters['baths'])}+ baths")
    if filters.get("sqft"):
        parts.append(f"{num(filters['sqft'])}+ sq ft")
    if filters.get("pool"):
        parts.append("pool")
    if filters.get("hasView"):
        parts.append("view")
    if filters.get("maxHoa"):
        parts.append(f"HOA ≤ {money(filters['maxHoa'])}")
    return " · ".join(parts) or "all active listings"


def listing_card(l: dict, rank: int | None = None) -> str:
    head = f"*{'#' + str(rank) + ' ' if rank else ''}{l.get('L_Address') or l.get('address')}, " \
           f"{l.get('L_City') or l.get('city')}*"
    line2 = f"💰 {money(l.get('price'))} | 🛏 {l.get('beds', '?')}bd/{_baths(l.get('baths'))}ba | " \
            f"📐 {num(l.get('sqft'))} sqft"
    extras = []
    if l.get("type"):
        extras.append(f"🏷 {TYPE_LABELS.get(l['type'], l['type'])}")
    dom = l.get("DaysOnMarket", l.get("daysOnMarket"))
    if dom is not None:
        extras.append(f"📅 {dom} days on market")
    return "\n".join([head, line2] + ([" · ".join(extras)] if extras else []))


RELAX_PHRASES = [
    ("maxPrice", "a higher budget"),
    ("beds", "fewer bedrooms"),
    ("type", "any property type"),
    ("baths", "fewer bathrooms"),
    ("sqft", "a smaller size"),
    ("pool", "dropping the pool"),
    ("hasView", "dropping the view"),
    ("maxHoa", "a higher HOA limit"),
]


def format_search(data: dict) -> str:
    if data.get("status") == "need_info":
        return data.get("question") or "Can you tell me a bit more about what you're looking for?"
    results = data.get("results") or []
    lines = [f"🏠 *{_filters_line(data.get('filters') or {})}*"]
    if not results:
        lines.append("No active listings match that search right now.")
        # The skill's `suggestions` are written for the agent ("Ask whether they want..."),
        # so build a user-facing hint from the active filters instead.
        filters = data.get("filters") or {}
        relax = [phrase for key, phrase in RELAX_PHRASES if filters.get(key)]
        if relax:
            lines.append(f"_Try {' or '.join(relax[:2])}._")
        return "\n".join(lines)
    lines.append(f"Showing {data.get('showing')} of {data.get('totalMatches')} matches.")
    lines += ["", "\n\n".join(listing_card(l, i) for i, l in enumerate(results, 1))]
    return "\n".join(lines)


def format_semantic(data: dict) -> str:
    results = data.get("results") or []
    applied = data.get("filtersApplied") or {}
    lines = [f"✨ *Homes matching your description* ({_filters_line(applied)})"]
    if data.get("mode") == "keyword":
        lines.append("_Matched on listing descriptions (this area isn't in the semantic index yet)._")
    if not results:
        lines.append("Nothing matches those filters right now — try loosening the price or area.")
        return "\n".join(lines)
    cards = []
    for l in results:
        card = listing_card(l, l.get("rank"))
        why = l.get("ArchitecturalStyle") or l.get("View") or ""
        snippet = (l.get("snippet") or "").split(". ")[0][:110]
        hint = ", ".join(x for x in (why, snippet) if x)
        cards.append(card + (f"\n✨ {hint}" if hint else ""))
    lines += ["", "\n\n".join(cards)]
    return "\n".join(lines)


# ------------------------------------------------------------------ market

def _one_market(m: dict) -> str:
    if not m.get("soldCount"):
        msg = m.get("error") or f"No sales found for {m.get('location')}."
        if m.get("didYouMean"):
            msg += f" Did you mean: {', '.join(map(str, m['didYouMean'][:3]))}?"
        return msg
    p, s, n, inv = m.get("prices", {}), m.get("speed", {}), m.get("negotiation", {}), m.get("inventory", {})
    cov = m.get("coverage", {})
    label = m.get("location") + ("" if m.get("propertyType") == "all residential" else f" ({m['propertyType']})")
    lines = [f"📊 *{label} market* — {m['soldCount']:,} sales, {cov.get('from')} to {cov.get('to')}",
             f"💰 Median price {money(p.get('medianClosePrice'))} · {money(p.get('medianPricePerSqft'))}/sq ft",
             f"⏱ Median {num(s.get('medianDaysOnMarket'))} days on market",
             f"🤝 Closing at {num(n.get('listToClosePct'), 1)}% of list · "
             f"{num(n.get('pctSoldOverAsking'), 1)}% sold over asking"]
    if inv.get("activeListings") is not None:
        lines.append(f"📦 {inv['activeListings']:,} active listings · {num(inv.get('monthsOfSupply'), 1)} months of supply")
    t = m.get("trendSummary") or {}
    if t.get("pricePerSqftChangePct") is not None:
        def move(v):
            return "flat" if not v else f"{'up' if v > 0 else 'down'} {abs(v):.1f}%"
        trend = f"📈 Price per sq ft {move(t['pricePerSqftChangePct'])}"
        if t.get("medianPriceChangePct") is not None:
            trend += f", median price {move(t['medianPriceChangePct'])}"
        lines.append(f"{trend} ({t.get('compares', '').replace(' (full months only)', '')})")
    for sig in (m.get("signals") or [])[:2]:
        lines.append(f"• {sig}")
    if m.get("lowSample"):
        lines.append("_⚠️ Few sales — treat these numbers with caution._")
    if cov.get("note"):
        lines.append(f"_Data covers {cov.get('from')} to {cov.get('to')} only, so no year-over-year comparison._")
    return "\n".join(lines)


def format_market(data: dict) -> str:
    if data.get("status") == "need_info":
        return data.get("question")
    if data.get("leaderboard") is not None:
        by = {"price": "average close price", "price_per_sqft": "average $/sq ft", "dom": "fastest sales",
              "list_to_close": "list-to-close %", "sold_count": "number of sales"}.get(data.get("rankedBy"), "")
        rows = data["leaderboard"]
        lines = [f"🏆 *Top {len(rows)} cities by {by}*"]
        for i, r in enumerate(rows, 1):
            lines.append(f"{i}. *{r['City']}* — {money(r.get('avg_close_price'))} avg · "
                         f"{money(r.get('avg_price_per_sqft'))}/sq ft · {num(r.get('avg_dom'))} days · "
                         f"{num(r.get('list_to_close_pct'), 1)}% of list")
        lines.append(f"_{data.get('note', '')}_")
        return "\n".join(lines)
    if data.get("comparison"):
        return "\n\n".join(_one_market(m) for m in data["comparison"])
    return _one_market(data)


# ------------------------------------------------------------------ recommendations

def _price_check(pc: dict | None) -> str:
    pc = pc or {}
    if pc.get("status") == "ok":
        return (f"Listed {pc['deltaPct']:+.1f}% vs ~{money(pc['compPrice'])} comp value "
                f"({pc['assessment']}, {pc['compCount']} similar sales)")
    return "Not enough comparable sales to judge the price"


def format_recommend(data: dict) -> str:
    if data.get("status") == "need_info":
        msg = data.get("error") or "Which listing do you mean?"
        for c in (data.get("choices") or [])[:5]:
            msg += f"\n• {c.get('address')}, {c.get('city')} — {money(c.get('price'))} (ID {c.get('L_ListingID')})"
        return msg
    t = data.get("target") or {}
    lines = [f"🎯 *Based on {t.get('address')}, {t.get('city')}* ({money(t.get('price'))})",
             f"📊 {_price_check(t.get('priceCheck'))}"]
    recs = data.get("recommendations") or []
    if not recs:
        lines.append("I couldn't find similar active listings nearby.")
        return "\n".join(lines)
    lines.append("")
    cards = []
    for r in recs:
        head = f"*#{r['rank']} {r['address']}, {r['city']}* — match {num(r.get('score'))}/100"
        body = f"💰 {money(r.get('price'))} | 🛏 {r.get('beds')}bd/{_baths(r.get('baths'))}ba | 📐 {num(r.get('sqft'))} sqft"
        pc = r.get("priceCheck") or {}
        check = (f"📊 {pc['assessment']} ({pc['deltaPct']:+.1f}% vs {pc['compCount']} comps)"
                 if pc.get("status") == "ok" else "📊 not enough comps to judge")
        cards.append("\n".join([head, body, check]))
    lines.append("\n\n".join(cards))
    lines.append("\n_Price checks compare against recent sold comps — they're not an appraisal._")
    return "\n".join(lines)


# ------------------------------------------------------------------ knowledge (RAG)

def _sources_line(sources: list[dict]) -> str:
    titles = []
    for s in sources or []:
        if s.get("source") and s["source"] not in titles:
            titles.append(s["source"])
    return f"_Sources: {'; '.join(titles)}_" if titles else ""


def format_knowledge(data: dict) -> str:
    mode = data.get("mode")
    if mode == "error":
        return "📚 My knowledge base isn't available right now — please try again in a bit."
    if mode == "answer":
        answer = data.get("answer") or ""
        if "don't have that in my reference documents" in answer:
            return "📚 I don't have that in my reference documents."
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
        answer = re.sub(r"\s*(?:\[\d+\])+", "", answer)
        used = [s for s in data.get("sources") or [] if not cited or s.get("n") in cited]
        return "\n\n".join(x for x in (f"📚 {whatsapp_markup(answer)}", _sources_line(used)) if x)
    # retrieval_only: show the best passage rather than inventing an answer
    passages = data.get("passages") or []
    if not passages:
        return "📚 I don't have that in my reference documents."
    text = re.sub(r"^\[.*?\]\s*", "", passages[0]["text"]).strip()
    if len(text) > 600:
        text = text[:600].rsplit(" ", 1)[0] + "…"
    return f"📚 From my reference documents:\n{text}\n\n{_sources_line((data.get('sources') or [])[:1])}"


# ------------------------------------------------------------------ email

def format_email(data: dict) -> str:
    if data.get("status") == "need_info":
        return f"✉️ {data.get('error')}"
    d = data.get("draft") or {}
    preview = d.get("body", "")
    if len(preview) > 900:
        preview = preview[:900].rsplit("\n", 1)[0] + "\n…"
    if d.get("to"):
        footer = ("_Draft only, nothing has been sent._\n"
                  "Reply *approve* to send it, or *cancel* to discard it (valid for 30 minutes).")
    else:
        footer = ("_Draft only, nothing has been sent._\n"
                  "Who should it go to? Ask again with an address, e.g. _\"email these to you@example.com\"_.")
    lines = [f"✉️ *Email draft — not sent*" + (f" (#{d['id']})" if d.get("id") else ""),
             f"*To:* {d.get('to') or '(no recipient yet)'}",
             f"*Subject:* {d.get('subject')}", "", preview, "", footer]
    return "\n".join(lines)


SEND_ICONS = {"sent": "✅", "cancelled": "🗑️", "failed": "⚠️", "not_configured": "⚠️",
              "invalid_draft": "⚠️", "expired": "⌛", "no_draft": "✉️", "not_approved": "✉️"}


def format_email_send(data: dict) -> str:
    status = data.get("status")
    if status == "sent":
        return f"✅ *Email sent* to {data.get('to')}\n*Subject:* {data.get('subject')}"
    return f"{SEND_ICONS.get(status, '✉️')} {data.get('message') or 'Nothing was sent.'}"


# ------------------------------------------------------------------ combine

FORMATTERS = {
    "propertySearchAgent": format_search,
    "semanticSearchAgent": format_semantic,
    "marketStatsAgent": format_market,
    "recommendationAgent": format_recommend,
    "ragAgent": format_knowledge,
    "emailDraftAgent": format_email,
    "emailSendAgent": format_email_send,
}
LABELS = {
    "propertySearchAgent": "listings", "semanticSearchAgent": "listings",
    "marketStatsAgent": "market stats", "recommendationAgent": "recommendations",
    "ragAgent": "that definition", "emailDraftAgent": "the email draft",
    "emailSendAgent": "the email (nothing was sent)",
}
GREETING_REPLY = ("👋 Hi! I'm your IDX real estate assistant. I can:\n"
                  "• find homes — _\"3 bed homes in Irvine under $1.2M\"_\n"
                  "• check a market — _\"Are prices rising in Pasadena?\"_\n"
                  "• suggest similar homes — _\"more like #2\"_\n"
                  "• explain terms — _\"What does DOM mean?\"_\n"
                  "• draft an email — _\"email me these listings\"_")
FALLBACK_REPLY = ("I'm not sure how to help with that. Try asking about properties or market trends — "
                  "e.g. _\"3 bed homes in Irvine under $1.2M\"_, _\"Are prices rising in Pasadena?\"_ "
                  "or _\"What does DOM mean?\"_")


def format_section(result: dict) -> str:
    agent = result["agent"]
    if not result.get("ok"):
        return f"⚠️ Sorry, I couldn't get {LABELS.get(agent, 'that')} right now."
    try:
        return FORMATTERS[agent](result.get("data") or {}) or ""
    except Exception:
        return f"⚠️ Sorry, I couldn't format {LABELS.get(agent, 'that')}."


def format_combined_response(results: list[dict]) -> str:
    sections = [s for s in (format_section(r) for r in results) if s.strip()]
    return DIVIDER.join(sections) if sections else FALLBACK_REPLY
