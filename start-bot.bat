@echo off
rem Start the optional Go Deep Discord bot (see README "Optional: Discord bot").
rem Needs server\.env with DISCORD_BOT_TOKEN and EDITOR_PASSWORD; run start.bat once first.
setlocal
cd /d "%~dp0"
if not exist "server\.venv\Scripts\python.exe" (
  echo Run start.bat once first to create server\.venv
  pause
  exit /b 1
)
server\.venv\Scripts\python.exe -c "import discord" >nul 2>nul || (
  echo Installing bot dependency ^(discord.py^)...
  server\.venv\Scripts\python.exe -m pip install -r server\requirements-bot.txt || (pause & exit /b 1)
)
server\.venv\Scripts\python.exe tools\discord_bot.py
pause
