---
name: email-draft
description: Draft (never send) an email summarising property listings or a market report. Normally called by the orchestrator skill; returns a draft marked pending_approval.
metadata:
  {
    "openclaw":
      {
        "requires": { "bins": ["python"] },
      },
  }
---

# Email Draft Agent (draft only)

Normally the `orchestrator` skill calls this for you ("email me these listings",
"draft an email to bob@example.com with the Irvine market summary"). Prefer the
orchestrator.

```bash
"C:\Users\angel\OneDrive\Desktop\idx\venv\Scripts\python.exe" "{baseDir}/scripts/email_draft.py" "<the user's message>" --session "<session id>"
```

With no other input, it summarises the listings the user was shown last
(the session's `lastResults`). The orchestrator passes fresh listings and/or
market stats as JSON on stdin (`--stdin`).

## Result

- `status: "pending_approval"`: show the `draft` (to, subject, body) and say
  clearly that **nothing has been sent**. If `missing` contains `"to"`, ask who
  it should go to.
- `status: "need_info"`: reply with `error`.

## Safety (non-negotiable)

- This agent **never sends email**, and neither should you. Sending after
  explicit human approval is added in Week 11.
- At most 10 listings per email: a summary, never a data export.
- Never put credentials or API keys in an email or a log.

Tests are part of `skills/orchestrator/scripts/test_orchestrator.py` (TestEmailDraft).
