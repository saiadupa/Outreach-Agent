# Outreach Agent

![Outreach Agent](docs/banner.png)

Autonomous B2B lead-generation agent. Discovers ICP companies from free OSS sources, deeply enriches them, and verifies legitimacy across 5 stages (domain → business → web → person → contact). Outputs scored, verified contacts to a local SQLite database.

Type `outreach_agent` and you're in an interactive agent shell — natural-language goals, slash commands, web research, goal-driven autonomy.

---

## Install (one time, any machine)

You need Python 3.12 or 3.13 installed.

### Windows

```cmd
git clone https://github.com/saiadupa/Outreach-Agent.git
cd Outreach-Agent
install.bat
```

### macOS / Linux

```bash
git clone https://github.com/saiadupa/Outreach-Agent.git
cd Outreach-Agent
./install.sh
```

That's it. The installer uses [`pipx`](https://pipx.pypa.io) to put Outreach Agent into its own isolated environment and adds the `outreach_agent` command to your PATH. **No venv to activate, ever.** Open a fresh terminal after install and `outreach_agent` works in any directory.

---

## First-time configuration

```cmd
outreach_agent setup
```

Walks you through:
- `ANTHROPIC_API_KEY`
- Daily Anthropic budget
- Tick interval (for autonomous mode)
- Optional `GOOGLE_PLACES_KEY`

Everything is written to `~/.outreach_agent/` (Windows: `C:\Users\<you>\.outreach_agent\`). The database, config, and exports all live there — so the tool works the same from any directory.

---

## Use it

From **any** folder on your system:

```cmd
outreach_agent
```

Drops you into the interactive shell with the banner + status panel.

Inside the shell:
```
outreach_agent ❯ /status
outreach_agent ❯ find 30 verified contacts in healthcare clinics in Macomb County, MI, don't stop till done
outreach_agent ❯ research who Acme Widgets Inc is
outreach_agent ❯ search the web for managed-service buyers in Detroit and add the 10 most promising
outreach_agent ❯ /export 70
outreach_agent ❯ /exit
```

Or one-shot from the command line:
```cmd
outreach_agent status
outreach_agent ask "how many verified contacts do I have?"
outreach_agent goal "find 50 verified contacts at MI manufacturers"
outreach_agent export --format csv --min-confidence 70
```

---

## All commands

```
outreach_agent                            Launch the interactive agent shell
outreach_agent setup                      First-time setup (writes to ~/.outreach_agent/)
outreach_agent init                       Initialize the SQLite database
outreach_agent status                     Pipeline counts
outreach_agent discover --area <name>     One-shot discovery from a source
outreach_agent enrich  --pending          Enrich pending companies
outreach_agent verify  --pending          Run the 5-stage verification ladder
outreach_agent harvest --pending          Harvest + verify contacts
outreach_agent run [--once]               Autonomous tick loop (every 15min)
outreach_agent ask "<question>"           One-shot question to the agent
outreach_agent goal "<target>"            Fire-and-forget goal-driven run
outreach_agent chat                       Interactive REPL (alias of `outreach_agent`)
outreach_agent inspect company <id>       Drill into a company
outreach_agent inspect contact <id>       Drill into a contact
outreach_agent export --format csv        Export verified contacts
outreach_agent cost --window 7d           Anthropic spend report
outreach_agent schedule [--write]         Generate a Windows Task Scheduler entry
outreach_agent --help-list                Show this list
```

---

## File locations (after install)

| What | Where |
|---|---|
| Config | `~/.outreach_agent/.env`, `~/.outreach_agent/outreach_agent.yaml` |
| Database | `~/.outreach_agent/outreach_agent.db` |
| Exports | `~/.outreach_agent/out/` |
| Logs | `~/.outreach_agent/outreach_agent.log` |

To override the home directory, set `OUTREACH_AGENT_HOME=...` in your environment.

**Per-project overrides:** if an `outreach_agent.yaml` or `.env` exists in the current directory when you run `outreach_agent`, it takes precedence over the home version — handy if you want different ICPs for different clients.

---

## What the agent can do

16 tools at its disposal:

| Category | Tools |
|---|---|
| Pipeline | `discover`, `enrich_batch`, `verify_batch`, `harvest_batch` |
| Inspection | `queue_stats`, `list_recent_contacts`, `inspect_company`, `source_yields` |
| Web research | `web_search`, `find_company_homepages`, `research_company`, `add_company_from_url` |
| Goal control | `start_goal`, `check_goal`, `complete_goal` |
| Meta | `log_decision` |

## The 5-stage verification ladder

1. **Domain** — DNS A/MX, WHOIS age, disposable check, Wayback first capture, SPF/DMARC
2. **Business** — multi-source agreement, address, NAICS, geo
3. **Web** — reachable, not parked, sized, has contact/about, tech detected
4. **Person** — name on company site, title plausible, email pattern match
5. **Contact** — RFC format, MX, SMTP RCPT probe (with catch-all detection), libphonenumber validation

Every contact gets a 0–100 confidence score. `verified=True` requires all hard-fail checks to pass + score ≥ threshold (default 70).

## Use a Hermes Agent endpoint instead of Anthropic

You can point Outreach Agent at a [Hermes Agent](https://hermes-agent.nousresearch.com/) OpenAI-compatible endpoint:

```
OUTREACH_AGENT_LLM_PROVIDER=hermes
HERMES_BASE_URL=http://127.0.0.1:8642     # or your Hermes deployment
HERMES_API_KEY=...                         # the Hermes API_SERVER_KEY
HERMES_MODEL=hermes-agent
```

Set those in `~/.outreach_agent/.env` and the agent loop uses Hermes for tool-use orchestration.

## Architecture

See `docs/ARCHITECTURE.md`.

## Upgrade / uninstall

```cmd
REM upgrade after pulling new code:
install.bat

REM uninstall:
pipx uninstall outreach-agent
```

## License

MIT-style — adapt to your needs.
