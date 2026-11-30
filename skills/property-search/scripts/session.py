"""Week 4 — per-user search session memory.

Mirrors the handbook's UserSession / getSession / updateSession / clearSession,
but persisted to a JSON file because every skill call is a fresh Python process
(an in-memory Map would be forgotten between WhatsApp messages).

Store location: idx/state/search_sessions.json  (gitignore it — it holds the
WhatsApp sender ids used as session keys).
Stdlib only.
"""
import json
import os
import tempfile
import time
from pathlib import Path

STATE_DIR = Path(__file__).resolve().parents[3] / "state"
STORE_PATH = STATE_DIR / "search_sessions.json"

# A search left alone this long starts fresh next time, so yesterday's
# "Irvine under $1M" doesn't silently leak into today's question.
SESSION_TTL_SECONDS = 2 * 60 * 60

FILTER_KEYS = ("city", "maxPrice", "beds", "baths", "sqft", "type", "pool", "hasView", "maxHoa")


def _empty_session() -> dict:
    return {
        "filters": {k: None for k in FILTER_KEYS},
        "sort": "price_asc",
        "page": 1,
        "asked": [],            # follow-up questions already asked (ask each once)
        "lastResults": [],      # brief rows from the last search (for Week 7 "similar to #2")
        "conversationStep": 0,  # how many search turns in this session
        "updatedAt": 0,
    }


def _load_store() -> dict:
    if not STORE_PATH.exists():
        return {}
    try:
        return json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}  # corrupt/locked file -> behave as if no sessions, never crash the bot


def _save_store(store: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # Write to a temp file then atomically replace, so a crash mid-write can't
    # leave half a JSON file behind.
    fd, tmp = tempfile.mkstemp(dir=STATE_DIR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, default=str)
    os.replace(tmp, STORE_PATH)


def get_session(user_id: str) -> dict:
    store = _load_store()
    session = store.get(user_id)
    if not session or time.time() - session.get("updatedAt", 0) > SESSION_TTL_SECONDS:
        return _empty_session()
    base = _empty_session()
    base.update(session)
    return base


def update_session(user_id: str, updates: dict) -> dict:
    store = _load_store()
    session = get_session(user_id)
    session.update(updates)
    session["updatedAt"] = time.time()
    store[user_id] = session
    _save_store(store)
    return session


def clear_session(user_id: str) -> None:
    store = _load_store()
    if store.pop(user_id, None) is not None:
        _save_store(store)


def merge_filters(current: dict, parsed: dict) -> tuple[dict, list[str]]:
    """Apply one message's parsed filters on top of the session's filters.

    - A value the user just gave replaces the old one ("under 900k" after "under 1.2M").
    - Fields in parsed["clear"] are removed ("no pool", "any price").
    - Everything else is kept, which is what makes follow-ups work.
    Returns (merged_filters, list_of_fields_that_changed).
    """
    merged = dict(current)
    changed = []
    for key in FILTER_KEYS:
        new = parsed.get(key)
        if new is not None and merged.get(key) != new:
            merged[key] = new
            changed.append(key)
    for key in parsed.get("clear", []):
        if merged.get(key) is not None:
            merged[key] = None
            changed.append(key)
    return merged, changed
