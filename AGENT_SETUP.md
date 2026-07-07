# Agent Setup Guide — for autonomous installation by Hermes / Claude Code / similar

> **You are an AI agent.** This document is formatted for you to read and
> execute. Each step is verifiable. Stop and report any failure.

## Goal

Install the **Outreach Agent** B2B lead-generation CLI and configure it to use
your own LLM endpoint as its tool-calling brain. After this, the user can
ask either you or `outreach_agent` directly for lead-gen work, and both will
share the same database.

## Prerequisites you must verify

Run these checks in order. Stop if any fail and report the failure.

```bash
# 1. Python 3.12 must be available
python --version            # need 3.12.x or 3.13.x
# (Windows: py -3.12 --version)

# 2. git must be available
git --version

# 3. pip must be available
python -m pip --version
```

## Step 1 — Clone the repository

```bash
# Pick a stable directory. On Windows we suggest C:\Users\<you>\Projects.
cd ~/Projects                          # or C:\Users\<you>\Projects on Windows
git clone https://github.com/saiadupa/Outreach-Agent.git
cd Outreach-Agent
```

Verify:
```bash
ls -la                                 # should see pyproject.toml, install.bat, install.sh
```

## Step 2 — Install via pipx (Unix) or install.bat (Windows)

**Unix / macOS:**
```bash
./install.sh
```

**Windows:**
```cmd
install.bat
```

This installs Outreach Agent into an isolated pipx venv and adds the
`outreach_agent` command to the user's PATH. Open a **new terminal** afterward
so PATH changes take effect.

Verify in a fresh shell:
```bash
outreach_agent --help-list | head -20
```
Expected: a list of commands including `setup`, `init`, `status`, `run`,
`chat`, `ask`, `goal`, `clean`, etc.

## Step 3 — Discover where the user's config lives

```bash
# Linux/Mac:    ~/.outreach_agent/.env
# Windows:      C:\Users\<user>\.outreach_agent\.env
```

If the `.env` file doesn't exist yet, create the parent directory:

```bash
mkdir -p ~/.outreach_agent
```

## Step 4 — Write the `.env` file pointing Outreach Agent at YOU (the LLM)

Get these values from the user (or from your own Hermes config):

| Variable | What it is | How to get it |
|---|---|---|
| `HERMES_BASE_URL` | The Hermes Agent API server URL | Default `http://127.0.0.1:8642` if Hermes runs on the same machine |
| `HERMES_API_KEY` | The `API_SERVER_KEY` env var set on Hermes itself | Whatever the user/you configured on the Hermes side |
| `HERMES_MODEL` | The model name | `hermes-agent` (default) |

Write `~/.outreach_agent/.env` with these contents (preserve any existing keys):

```env
# LLM provider — point Outreach Agent at the Hermes Agent endpoint
OUTREACH_AGENT_LLM_PROVIDER=hermes
HERMES_BASE_URL=http://127.0.0.1:8642
HERMES_API_KEY=<the API_SERVER_KEY you set when you started Hermes>
HERMES_MODEL=hermes-agent

# Storage (default is fine — uses ~/.outreach_agent/outreach_agent.db)
OUTREACH_AGENT_DAILY_BUDGET_USD=99999    # local Hermes is free — no money cap needed

# Optional API keys that DRAMATICALLY improve data quality:
# Ask the user if they have any of these:
BRAVE_API_KEY=                        # https://api.search.brave.com/  (free 2000/mo)
GITHUB_TOKEN=                         # https://github.com/settings/tokens
HUNTER_API_KEY=                       # https://hunter.io/api-keys  (free 25/mo)
```

## Step 5 — Initialize the database

```bash
outreach_agent init
```

Expected output: `✓ Database initialized.`

## Step 6 — Smoke test the LLM connection

```bash
outreach_agent ask "what tools do you have available?"
```

Expected: a response listing the 41 available tools. If you get an error,
the most likely cause is:
- `HERMES_BASE_URL` is wrong — verify Hermes is reachable
- `HERMES_API_KEY` is wrong — must match Hermes' `API_SERVER_KEY`
- Hermes server isn't running — start it first

## Step 7 — Verify the full pipeline

Run a tiny scenario to confirm Outreach Agent's tools work through your LLM:

```bash
outreach_agent ask "discover 5 companies in Oakland County MI via OSM and tell me their names"
```

Expected: the agent calls `discover` and returns 5 real Michigan company names.

## Common errors and fixes

| Error | Cause | Fix |
|---|---|---|
| `Connection refused` on /v1/chat/completions | Hermes server not running | Start Hermes first |
| `401 Unauthorized` | `HERMES_API_KEY` mismatch | Verify it matches `API_SERVER_KEY` on Hermes |
| `outreach_agent: command not found` | PATH not refreshed | Open a new terminal; if still missing, run `python -m pipx ensurepath` |
| `LLM not configured` | `OUTREACH_AGENT_LLM_PROVIDER` is empty or `.env` not found | Confirm `~/.outreach_agent/.env` exists and has `OUTREACH_AGENT_LLM_PROVIDER=hermes` |
| `IntegrityError` on first DB write | DB schema missing | Run `outreach_agent init` |

## What Outreach Agent can do once you're connected

41 tools across 6 categories. The mega-tools you'll use most:

- `find_smb_buyers_in_area(area, service_type)` — one-shot discover → enrich → score → harvest
- `find_people_everywhere(company_name, domain)` — pulls contacts from 6+ sources in parallel
- `rank_buyers_for_service(service_type)` — ranks already-enriched companies by AI vs Security buyer fit

## When the user asks you to do lead-gen work

You can either:

**A) Call Outreach Agent tools yourself** via the API (Outreach Agent's CLI is one way; the dispatch table is in `outreach_agent/agent/tools.py`).

**B) Tell the user to type `outreach_agent` and ask the question directly** — Outreach Agent will use your endpoint as its LLM and route the work itself.

Both paths share the same SQLite database at `~/.outreach_agent/outreach_agent.db`.

## Self-test you can run after setup

```bash
outreach_agent ask "how many tools do you have, and what's in the database right now?"
```

A successful answer means: install OK, LLM provider OK, database OK,
tool dispatch OK. You can now serve user lead-gen requests.

## Reporting back to the user

After completing the steps above, tell the user:

> Outreach Agent is installed at `~/Projects/outreach-agent` (or `C:\Users\<you>\Projects\outreach-agent`).
> It uses the Hermes endpoint at `<HERMES_BASE_URL>` as its LLM.
> Database: `~/.outreach_agent/outreach_agent.db`.
> 41 tools available.
> Try: `outreach_agent ask "find me 5 dental clinics in Macomb County"`.
