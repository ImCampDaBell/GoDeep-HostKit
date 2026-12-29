#!/usr/bin/env bash
# Start the optional Go Deep Discord bot (see README "Optional: Discord bot").
# Needs server/.env with DISCORD_BOT_TOKEN and EDITOR_PASSWORD; run ./start.sh once first.
set -e
cd "$(dirname "$0")"
if [ ! -x server/.venv/bin/python ]; then
  echo "Run ./start.sh once first to create server/.venv"
  exit 1
fi
if ! server/.venv/bin/python -c "import discord" >/dev/null 2>&1; then
  echo "Installing bot dependency (discord.py)..."
  server/.venv/bin/pip install -r server/requirements-bot.txt
fi
exec server/.venv/bin/python tools/discord_bot.py
