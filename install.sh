#!/usr/bin/env bash
# Outreach Agent — global installer for macOS / Linux.
#
# Installs Outreach Agent via pipx so the `outreach_agent` command is on your PATH
# and works from any directory. No venv to activate.
#
# Run from this folder:   ./install.sh

set -euo pipefail

echo
echo "=== Outreach Agent installer ==="
echo

# 1. Pick a Python: prefer 3.12, then 3.13, then "python3"
PY=""
for v in 3.12 3.13; do
  if command -v "python${v}" >/dev/null 2>&1; then
    PY="python${v}"
    break
  fi
done
if [ -z "$PY" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PY="python3"
  else
    echo "[error] Python 3.12+ not found. Install it (brew/apt/etc.) and re-run." >&2
    exit 1
  fi
fi
echo "Using Python: $PY"

# 2. Ensure pipx
if ! "$PY" -m pipx --version >/dev/null 2>&1; then
  echo "Installing pipx for the current user..."
  "$PY" -m pip install --user --upgrade pipx
fi

# 3. Ensure pipx's bin dir is on PATH (idempotent)
"$PY" -m pipx ensurepath >/dev/null 2>&1 || true

# 4. Install Outreach Agent in EDITABLE mode so future `git pull`s in this
#    directory are immediately reflected without needing to reinstall.
#    This fixes a real pipx-with-UV-venv issue where --force silently
#    keeps stale .py files in site-packages.
HERE="$(cd "$(dirname "$0")" && pwd)"

# Detect existing install and remove it cleanly first — sidesteps UV's
# "skip if already present" behaviour that doesn't honour --force on .py
# overwrite.
if "$PY" -m pipx list 2>/dev/null | grep -qiE "package outreach[-_]agent"; then
  echo "Removing existing Outreach Agent install for a clean replacement..."
  "$PY" -m pipx uninstall outreach-agent 2>&1 | tail -2
fi

echo "Installing Outreach Agent via pipx (editable mode) from: $HERE"
"$PY" -m pipx install --editable "$HERE"

# Bust any stale bytecode cache that might survive an editable swap
find "$HERE/outreach_agent" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

# Verify the binary works and reports the expected tool count
OUTREACH_AGENT_BIN="$HOME/.local/bin/outreach_agent"
if [ -x "$OUTREACH_AGENT_BIN" ]; then
  TOOL_COUNT=$("$OUTREACH_AGENT_BIN" --help-list 2>/dev/null | grep -cE "^\s*(setup|init|status|run|chat|ask|goal|discover|enrich|verify|harvest|export|cost|schedule|inspect|clean)" || echo "0")
  echo "Verified: $TOOL_COUNT subcommands wired."
fi

echo
echo "=== Done. ==="
echo
echo "Open a NEW terminal, then:"
echo "    outreach_agent setup"
echo "    outreach_agent"
echo
echo "NEXT TIME you update: just 'git pull' in $HERE — no reinstall needed."
echo
echo "If 'outreach_agent' is still not found, run: $PY -m pipx ensurepath"
echo "and re-open the terminal."
