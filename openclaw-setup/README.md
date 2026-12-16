# OpenClaw setup for the IDX assistant

OpenClaw keeps its configuration outside this repo, in `~/.openclaw/`. This folder records
the settings the assistant depends on, so a fresh machine can be set up the same way.
Run every command from the project root (`idx/`): OpenClaw loads the project `.env` from
the current folder, and the database skills report "needs setup" when run from anywhere else.

## 1. Model provider and WhatsApp

```
openclaw onboard                                  (choose Google / Gemini)
openclaw channels login --channel whatsapp        (scan the QR code: WhatsApp > Linked Devices)
```

The bot runs on a personal number in self-chat mode. `channels.whatsapp` in
`~/.openclaw/openclaw.json` should have `selfChatMode: true`, `dmPolicy: "allowlist"` and
your own number in `allowFrom`. Replies start with `[main]` because OpenClaw labels its
messages in a self-chat.

## 2. Load the project skills, and let only the orchestrator be called

In `~/.openclaw/openclaw.json`:

```json5
{
  skills: {
    load: { extraDirs: ["<path to idx>\\skills"] },
    entries: {
      // The orchestrator calls these itself. Disabled so the model can't call them directly.
      "property-search": { enabled: false },
      "market-stats": { enabled: false },
      "semantic-search": { enabled: false },
      "recommendations": { enabled: false },
      "rag": { enabled: false },
      "email-draft": { enabled: false },
    },
  },
}
```

## 3. Routing rules

Paste [AGENTS.routing.md](AGENTS.routing.md) near the top of `~/.openclaw/workspace/AGENTS.md`.
Without it, the model (Gemini Flash-Lite) ignores the skill descriptions and answers from web
search. The rules also tell it to pass the user's message unchanged, run the orchestrator
exactly once, and wait for it in a single `exec` call. Each of those fixed a real problem:
rewritten messages, duplicate runs, and up to 16 Gemini calls per message.

## 4. Cost settings

```
openclaw config patch --file openclaw-setup\cost-settings.json5
```

[cost-settings.json5](cost-settings.json5) applies all three settings below in one validated
write, without a restart.

| Setting | Why |
|---|---|
| Heartbeat off | The default 30-minute heartbeat ran in the main WhatsApp session and sent its whole history (about 180k tokens) to Gemini every time, even when nobody was using the bot. |
| Idle reset after 30 minutes | Without a reset the chat history grows forever, and every message resends all of it. |
| No `gemini-pro-latest` fallback | A failed Flash-Lite call would otherwise silently retry on the most expensive model. |

With these settings a message costs 1–2 Gemini calls. In WhatsApp, `/new` starts a fresh
session at no cost; send it before a demo.

## 5. Running and stopping

```
openclaw gateway run          (runs in this window with live logs; Ctrl+C stops it)
openclaw channels status      (in a second window: should say "Gateway reachable", WhatsApp connected)
```

`openclaw onboard` also registers a Windows scheduled task that starts the gateway in the
background at every logon. Running both leads to duplicate gateways fighting over the
same database. To control it by hand only:

```
schtasks /Change /TN "OpenClaw Gateway" /Disable
```

On a slow or busy machine the gateway can take several minutes to start, and WhatsApp
drops the connection if the process stalls for about a minute. Close heavy programs
(games) while testing or demoing.

## 6. Check it works without WhatsApp

```
venv\Scripts\python.exe skills\orchestrator\scripts\orchestrate.py "What does DOM mean?" --session test
venv\Scripts\python.exe skills\email-draft\scripts\email_send.py --check-login
```

The first runs the whole pipeline once and uses Gemini. The second logs in to Gmail and
sends nothing.
