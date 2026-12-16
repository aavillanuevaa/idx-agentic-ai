#!/usr/bin/env python3
"""Week 9 — emailDraftAgent: compose a property or market summary email. DRAFT ONLY.

This agent never sends anything. It returns {"status": "pending_approval", "draft": {...}}
and stores the draft in the user's session as `pendingEmail`. Only email_send.py sends,
and only after the user replies with an explicit "approve" (Week 11 guardrails).

Week 11: a message asking for a weekly / market report ("email me the weekly market report
for Pasadena") uses the weekly market report template, filled from california_sold.

Usage
    # standalone: summarise the listings the user was shown last
    python email_draft.py "email these to me at me@example.com" --session 18005550100

    # from the orchestrator: content passed as JSON on stdin
    echo '{"listings": [...], "market": {...}}' | python email_draft.py "<message>" --session ID --stdin

Stdlib only (+ property-search/session.py).
"""
import argparse
import html
import json
import re
import secrets
import sys
import time
from datetime import date, timedelta
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS_DIR / "property-search" / "scripts"))
from session import get_session, update_session  # noqa: E402

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MAX_LISTINGS = 10   # a summary email, not a data export (handbook: never bulk-export MLS data)
WEEKLY_RE = re.compile(r"\bweekly\b|\bmarket\s+report\b|\breport\b", re.IGNORECASE)


def _money(v) -> str:
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "n/a"


def _num(v, nd=0) -> str:
    try:
        f = float(v)
        return f"{f:,.{nd}f}"
    except (TypeError, ValueError):
        return "n/a"


def _listing_line(i: int, l: dict) -> str:
    addr = l.get("L_Address") or l.get("address") or "Address n/a"
    city = l.get("L_City") or l.get("city") or ""
    beds, baths, sqft = l.get("beds"), l.get("baths"), l.get("sqft")
    parts = [_money(l.get("price"))]
    if beds is not None:
        parts.append(f"{beds} bd / {baths if baths is not None else '?'} ba")
    if sqft:
        parts.append(f"{_num(sqft)} sq ft")
    dom = l.get("DaysOnMarket", l.get("daysOnMarket"))
    if dom is not None:
        parts.append(f"{dom} days on market")
    pc = l.get("priceCheck") or {}
    if pc.get("status") == "ok":
        parts.append(f"{pc['deltaPct']:+.1f}% vs {pc['compCount']} sold comps ({pc['assessment']})")
    return f"{i}. {addr}, {city} - " + " | ".join(parts)


def _market_lines(m: dict) -> list[str]:
    if not m or m.get("error") or not m.get("soldCount"):
        return []
    p, s, n, inv = m.get("prices", {}), m.get("speed", {}), m.get("negotiation", {}), m.get("inventory", {})
    cov = m.get("coverage", {})
    lines = [
        f"Market summary: {m.get('location')} ({m.get('propertyType', 'all residential')})",
        f"Based on {m['soldCount']:,} closed sales, {cov.get('from', '?')} to {cov.get('to', '?')}.",
        f"- Median close price: {_money(p.get('medianClosePrice'))}",
        f"- Median price per sq ft: {_money(p.get('medianPricePerSqft'))}",
        f"- Median days on market: {_num(s.get('medianDaysOnMarket'))}",
        f"- List-to-close ratio: {_num(n.get('listToClosePct'), 1)}% "
        f"({_num(n.get('pctSoldOverAsking'), 1)}% sold over asking)",
    ]
    if inv.get("activeListings") is not None:
        lines.append(f"- Active listings: {inv['activeListings']:,} "
                     f"({_num(inv.get('monthsOfSupply'), 1)} months of supply)")
    t = m.get("trendSummary") or {}
    if t.get("pricePerSqftChangePct") is not None:
        lines.append(f"- Trend ({t.get('compares')}): price per sq ft {t['pricePerSqftChangePct']:+.1f}%, "
                     f"median price {t.get('medianPriceChangePct', 0):+.1f}%")
    if cov.get("note"):
        lines.append(f"Note: {cov['note']}")
    return lines


def _week_of(today: date) -> str:
    return (today - timedelta(days=today.weekday())).isoformat()   # Monday of this week


def _weekly_report_lines(m: dict) -> list[str]:
    """Week 11 weekly market report: headline numbers, recent months, signals (california_sold)."""
    lines = _market_lines(m)
    if not lines:
        return []
    months = [t for t in (m.get("monthlyTrend") or []) if t.get("sales")][-4:]
    if months:
        lines += ["", "Recent months (closed sales):"]
        for t in months:
            chg = t.get("medianPriceChangePct")
            lines.append(f"- {t['month']}{' (partial)' if t.get('partialMonth') else ''}: "
                         f"{t['sales']} sales, median {_money(t.get('medianClosePrice'))}, "
                         f"{_money(t.get('medianPricePerSqft'))}/sq ft, "
                         f"{_num(t.get('medianDaysOnMarket'))} days on market"
                         + (f" ({chg:+.1f}% vs prior month)" if chg is not None else ""))
    if m.get("signals"):
        lines += ["", "What it means:"] + [f"- {s}" for s in m["signals"][:4]]
    return lines


def build_draft(message: str, listings: list[dict] | None, market: dict | None,
                to: str | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    to = to or (EMAIL_RE.search(message or "") or [None])[0]
    listings = (listings or [])[:MAX_LISTINGS]
    market_list = market.get("comparison") if isinstance(market, dict) and market.get("comparison") else (
        [market] if market else [])
    weekly = bool(WEEKLY_RE.search(message or "")) and bool(market_list) and not listings
    market_blocks = [b for b in ((_weekly_report_lines(m) if weekly else _market_lines(m))
                                 for m in market_list) if b]

    if not listings and not market_blocks:
        return {"status": "need_info",
                "error": "There's nothing to put in the email yet. Search for homes or ask about a "
                         "market first, then ask me to email it."}

    places = sorted({(l.get("L_City") or l.get("city")) for l in listings if (l.get("L_City") or l.get("city"))})
    if weekly:
        kind = "weekly_market_report"
        subject = (f"Weekly market report: {', '.join(m.get('location', '') for m in market_list)} "
                   f"(week of {_week_of(today)})")
    elif listings and market_blocks:
        kind = "listings_and_market"
        subject = f"Homes and market update: {', '.join(m.get('location', '') for m in market_list)}"
    elif listings:
        kind = "listings"
        subject = f"{len(listings)} home{'s' if len(listings) != 1 else ''} for you" + (
            f" in {', '.join(places[:3])}" if places else "")
    else:
        kind = "market"
        subject = f"Market report: {', '.join(m.get('location', '') for m in market_list)}"

    body = ["Hi,", ""]
    if weekly:
        body += ["Here is this week's market report, compiled from recent closed sales (california_sold).", ""]
    if listings:
        body += ["Here are the homes we looked at:", ""]
        body += [_listing_line(i, l) for i, l in enumerate(listings, 1)]
        body.append("")
    for block in market_blocks:
        body += block + [""]
    body += ["Figures come from MLS data (active listings and closed sales) and are not an appraisal.",
             "", "Best regards,", "IDX Exchange Assistant", "",
             f"(Draft prepared {today.isoformat()})"]
    text = "\n".join(body)
    html_body = "<p>" + "<br>\n".join(html.escape(line) for line in body) + "</p>"

    draft = {"id": secrets.token_hex(2).upper(), "createdAt": time.time(), "kind": kind,
             "to": to, "subject": subject, "body": text, "html": html_body}
    out = {"status": "pending_approval", "kind": kind, "draft": draft,
           "note": "Draft only - nothing has been sent. Reply 'approve' to send it or 'cancel' to discard it."}
    if not to:
        out["missing"] = ["to"]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("message", nargs="?", default="")
    ap.add_argument("--session", default="default")
    ap.add_argument("--to")
    ap.add_argument("--stdin", action="store_true", help="read {listings, market} JSON from stdin")
    args = ap.parse_args()

    payload = json.loads(sys.stdin.read() or "{}") if args.stdin else {}
    listings = payload.get("listings")
    market = payload.get("market")
    if listings is None and market is None:
        listings = get_session(args.session).get("lastResults") or []

    out = build_draft(args.message, listings, market, args.to or payload.get("to"))
    if out["status"] == "pending_approval":
        update_session(args.session, {"pendingEmail": out["draft"]})
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
