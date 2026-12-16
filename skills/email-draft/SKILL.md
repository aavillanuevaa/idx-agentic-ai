---
name: email-draft
description: Draft an email summarising property listings, a market summary or a weekly market report, and send it ONLY after the user explicitly approves the draft. Normally called by the orchestrator skill.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"] },
      },
  }
---

# Email Agent: draft, then approve, then send

Normally the `orchestrator` skill calls this for you. Prefer the orchestrator: pass the
user's message to it, including "approve", "send it" and "cancel".

## Step 1: draft (never sends)

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/email_draft.py" "<the user's message>" --session "<session id>"
```

With no other input, it summarises the listings the user was shown last (the session's
`lastResults`). The orchestrator passes fresh listings and/or market stats as JSON on stdin
(`--stdin`). Asking for a *weekly* or *market report* ("email me the weekly market report
for Pasadena at me@example.com") uses the weekly market report template, filled from
`california_sold`: headline numbers, the last four months and plain-language signals.

The draft is stored in the session as `pendingEmail` with a 4-character id, and returned
with `status: "pending_approval"`. Show the preview and say clearly that **nothing has been
sent**. If `missing` contains `"to"`, ask who it should go to.

## Step 2: send, only after explicit approval

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/email_send.py" "<the user's message>" --session "<session id>"
```

It sends the pending draft through Gmail (`EMAIL_USER` / `EMAIL_PASSWORD` in `.env`) only
when the user's **whole message** is an approval: "approve", "send it", "yes, send it",
"approve 7F3A". "cancel" / "don't send it" discards the draft. Anything else sends nothing.

## Safety (non-negotiable)

- Never send an email yourself, and never pass "approve" on the user's behalf.
- A draft is sent at most once and expires 30 minutes after it was drafted.
- One valid recipient, no line breaks in To/Subject, at most 10 listings: a summary,
  never a data export.
- Credentials stay in `.env`: never print, log or email them. SMTP errors are redacted.
- Every send attempt is logged to `state/email_log.jsonl` (no body, no credentials).

Tests: `venv\Scripts\python.exe skills\email-draft\scripts\test_email_safety.py` (offline,
fake Gmail, no email is sent).
