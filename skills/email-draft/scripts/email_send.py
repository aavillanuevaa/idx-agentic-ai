#!/usr/bin/env python3
"""Week 11 — send an email draft, but ONLY after explicit human approval.

Step 1 (email_draft.py) builds a draft and stores it in the user's session as `pendingEmail`.
Step 2 (this script) sends that draft when, and only when, the user's whole message is an
explicit approval ("approve", "send it", "yes, send it", "approve 7F3A"). It never composes
anything itself and never sends anything but the stored draft.

Guardrails (tested in test_email_safety.py):
  * no pending draft, an ambiguous reply ("ok", "looks good") or approval buried inside a
    longer request ("find homes and send it")  -> nothing is sent
  * a draft is sent at most once, and approvals expire: a draft older than DRAFT_TTL_SECONDS
    must be re-drafted
  * one valid recipient, no header injection (newlines) in To/Subject, size-capped body
  * credentials come from .env only and are never printed, returned or logged; SMTP errors
    are redacted before they are shown
  * every send attempt is recorded in state/email_log.jsonl (time, draft id, recipient,
    subject, outcome; never the body or credentials)

Usage
    python email_send.py "approve" --session 18005550100      # send the pending draft
    python email_send.py "cancel"  --session 18005550100      # discard it

Prints one JSON object: {"status": "sent" | "cancelled" | "not_approved" | "no_draft" |
"expired" | "invalid_draft" | "not_configured" | "failed", "message": "..."}
Stdlib only (+ property-search/session.py).
"""
import argparse
import json
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "skills" / "property-search" / "scripts"))
from session import get_session, update_session  # noqa: E402

ENV_PATH = PROJECT_ROOT / ".env"
LOG_PATH = PROJECT_ROOT / "state" / "email_log.jsonl"

SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
DRAFT_TTL_SECONDS = 30 * 60          # approve within 30 minutes of seeing the draft
MAX_BODY_CHARS = 20_000              # a summary email, never a data export

# The WHOLE message must be an approval. "send me homes in Irvine" or "find homes and send it"
# are not approvals; neither are "ok", "sure", "looks good".
APPROVE_RE = re.compile(
    r"^\s*(?:yes[\s,!.]*)?(?:i\s+)?(?:approve(?:d)?|send\s+it|send\s+(?:the\s+)?(?:email|draft)|"
    r"approve\s+and\s+send(?:\s+it)?|go\s+ahead\s+and\s+send(?:\s+it)?)"
    r"(?:\s+(?:#\s*)?(?P<id>[0-9A-F]{4}))?\s*(?:please)?\s*[.!]*\s*$",
    re.IGNORECASE)
CANCEL_RE = re.compile(
    r"^\s*(?:cancel|discard|delete|scrap)(?:\s+(?:it|that|the\s+(?:email|draft)|email|draft))?"
    r"\s*[.!]*\s*$|^\s*(?:don'?t|do\s+not)\s+send(?:\s+(?:it|that|the\s+(?:email|draft)))?\s*[.!]*\s*$",
    re.IGNORECASE)
ADDRESS_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def is_approval(message: str) -> bool:
    return bool(APPROVE_RE.match(message or ""))


def is_cancel(message: str) -> bool:
    return bool(CANCEL_RE.match(message or ""))


def load_env(path: Path = ENV_PATH) -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    return env


def redact(text: str, secrets_: list[str]) -> str:
    """Remove credentials (and their space-free form, e.g. Gmail app passwords) from text."""
    out = str(text)
    for s in secrets_:
        for form in {s, s.replace(" ", "")}:
            if form and len(form) >= 4:
                out = out.replace(form, "[redacted]")
    return out


def validate_draft(draft: dict) -> str | None:
    """Returns a problem description, or None if the draft is safe to send."""
    to, subject = draft.get("to") or "", draft.get("subject") or ""
    if not to:
        return "it has no recipient. Ask me to draft it again with an email address"
    if not ADDRESS_RE.fullmatch(to):
        return f"'{to}' isn't a single valid email address"
    if any(c in to + subject for c in "\r\n"):
        return "the recipient or subject contains a line break"
    if not draft.get("body"):
        return "it's empty"
    if len(draft["body"]) > MAX_BODY_CHARS:
        return "it's too long for a summary email"
    return None


def smtp_send(draft: dict, user: str, password: str) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, draft["to"], draft["subject"]
    msg.set_content(draft["body"])
    if draft.get("html"):
        msg.add_alternative(draft["html"], subtype="html")
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
        s.login(user, password)
        s.send_message(msg)


def log_attempt(entry: dict, path: Path = LOG_PATH) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass   # the audit log must never block or crash a reply


def handle(message: str, session_id: str, *, sender=smtp_send, env: dict | None = None,
           now: float | None = None, load=get_session, save=update_session,
           log=log_attempt) -> dict:
    """Approve -> send the pending draft; cancel -> discard it; anything else -> send nothing."""
    now = time.time() if now is None else now
    pending = (load(session_id) or {}).get("pendingEmail")

    if is_cancel(message):
        if not pending:
            return {"status": "no_draft", "message": "There's no email draft waiting, so there's nothing to cancel."}
        save(session_id, {"pendingEmail": None})
        log({"at": now, "draftId": pending.get("id"), "to": pending.get("to"), "status": "cancelled"})
        return {"status": "cancelled", "message": "Okay, I discarded the email draft. Nothing was sent."}

    m = APPROVE_RE.match(message or "")
    if not m:
        return {"status": "not_approved",
                "message": "Nothing was sent. To send the draft, reply with just *approve*."}
    if not pending:
        return {"status": "no_draft",
                "message": "There's no email draft waiting for approval, so nothing was sent. "
                           "Ask me to draft one first, e.g. _\"email me these listings at you@example.com\"_."}

    draft_id = pending.get("id")
    if m.group("id") and draft_id and m.group("id").upper() != draft_id.upper():
        return {"status": "not_approved",
                "message": f"That approval code doesn't match the current draft ({draft_id}). Nothing was sent."}
    if now - float(pending.get("createdAt") or 0) > DRAFT_TTL_SECONDS:
        save(session_id, {"pendingEmail": None})
        log({"at": now, "draftId": draft_id, "to": pending.get("to"), "status": "expired"})
        return {"status": "expired",
                "message": "That draft is more than 30 minutes old, so I didn't send it. Ask me to draft it again."}
    problem = validate_draft(pending)
    if problem:
        return {"status": "invalid_draft", "message": f"I can't send that draft: {problem}. Nothing was sent."}

    env = load_env() if env is None else env
    user, password = env.get("EMAIL_USER", ""), env.get("EMAIL_PASSWORD", "")
    if not user or not password:
        return {"status": "not_configured",
                "message": "Email sending isn't set up (EMAIL_USER / EMAIL_PASSWORD missing in .env). Nothing was sent."}

    entry = {"at": now, "draftId": draft_id, "to": pending["to"], "subject": pending["subject"]}
    try:
        sender(pending, user, password)
    except Exception as e:  # never leak credentials through an SMTP error message
        err = redact(f"{e.__class__.__name__}: {e}", [password, user])
        log({**entry, "status": "failed", "error": err})
        hint = ""
        if isinstance(e, (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected)):
            hint = (" Gmail rejected the login: EMAIL_PASSWORD in .env must be a 16-letter Gmail "
                    "App Password, not the normal account password.")
        return {"status": "failed", "message": "Sending failed, so the draft is still waiting." + hint +
                                               " Reply *approve* to try again.", "error": err}

    # Sent: clear the draft so a second "approve" can never send it again.
    save(session_id, {"pendingEmail": None,
                      "lastSentEmail": {"id": draft_id, "to": pending["to"],
                                        "subject": pending["subject"], "sentAt": now}})
    log({**entry, "status": "sent"})
    return {"status": "sent", "to": pending["to"], "subject": pending["subject"], "draftId": draft_id,
            "message": f"Sent to {pending['to']}."}


def check_login(env: dict | None = None) -> dict:
    """Log in to Gmail and log out again. Sends nothing; for checking EMAIL_USER / EMAIL_PASSWORD."""
    env = load_env() if env is None else env
    user, password = env.get("EMAIL_USER", ""), env.get("EMAIL_PASSWORD", "")
    if not user or not password:
        return {"ok": False, "error": "EMAIL_USER or EMAIL_PASSWORD is missing in .env"}
    shape = len(password.replace(" ", ""))
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
            s.login(user, password)
        return {"ok": True, "message": "Gmail login works. Nothing was sent."}
    except Exception as e:
        return {"ok": False, "error": redact(f"{e.__class__.__name__}: {e}", [password, user]),
                "passwordLength": shape,
                "hint": "EMAIL_PASSWORD must be a 16-letter Gmail App Password "
                        "(Google Account > Security > 2-Step Verification > App passwords)."}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("message", nargs="?", default="")
    ap.add_argument("--session", default="default")
    ap.add_argument("--check-login", action="store_true", help="test the Gmail login; sends nothing")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.check_login:
        print(json.dumps(check_login(), ensure_ascii=False, indent=1))
        return
    print(json.dumps(handle(args.message, args.session), ensure_ascii=False))


if __name__ == "__main__":
    main()
