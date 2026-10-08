# IDX Multi-Agent Real Estate Assistant

AI Agentic Engineer internship project (IDX Exchange, Summer 2026) — a
multi-agent AI assistant over two MLS datasets (`rets_property`,
`california_sold`), built on [OpenClaw](https://github.com/openclaw/openclaw),
using Google Gemini as the model provider.

## Repo layout

- `openclaw/` — OpenClaw framework clone (not tracked here; see Setup below).
- `venv/` — Python virtual environment (not tracked; see Setup below).
- `*.sql` — MLS data dumps (not tracked; too large for git, see Setup below).
- `*.pdf` — program handbook and reference docs (not tracked; marked
  Confidential by IDX, keep local only).
- `.env.example` — required environment variables (copy to `.env`, fill in,
  never commit it).

## Setup

1. Clone OpenClaw into `openclaw/` and follow its install steps.
2. Create the Python venv and install dependencies:
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install pandas google-genai mysql-connector-python sqlalchemy scikit-learn numpy
   ```
3. Copy `.env.example` to `.env` and fill in real values (Gemini API key,
   MySQL credentials, email app password).
4. Import the MLS SQL dumps into a local MySQL `idx_exchange` schema (dumps
   are not in this repo — obtain them separately and keep them local).
5. Run `openclaw onboard` from `openclaw/` and select Google/Gemini as the
   model provider.

## Status

Currently working through the 12-week program handbook. See commit history
for progress.
