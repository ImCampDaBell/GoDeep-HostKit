#!/usr/bin/env python3
"""Optional Discord bot for a Go Deep private server.

Slash commands for admins (Manage Server permission or DISCORD_ADMIN_ROLE_ID):
    /status             server overview (accounts, online recently, bases, bundles, ...)
    /players [search]   list players (name, account ID, logins, last login)
    /player <id>        details for one account
    /logs [category]    recent server log lines

The bot talks to the running server's editor API over HTTP using EDITOR_PASSWORD
from server/.env. Configure server/.env:

    DISCORD_BOT_TOKEN=<bot token from https://discord.com/developers/applications>
    DISCORD_GUILD_ID=<optional: your Discord server ID for instant command sync>
    DISCORD_ADMIN_ROLE_ID=<optional: role ID allowed to use the commands>
    DISCORD_BOT_API_URL=<optional: default http://127.0.0.1:<PORT>>

Requires discord.py (server/requirements-bot.txt); start-bot.bat / start-bot.sh
install it and run this script. See README.md ("Optional: Discord bot").
"""
import asyncio
import http.cookiejar
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import discord
    from discord import app_commands
    from discord.ext import commands
except ImportError:
    print("discord.py is not installed. Run: server\\.venv\\Scripts\\python -m pip install -r server\\requirements-bot.txt")
    raise SystemExit(1)

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / "server" / ".env"


def load_settings() -> dict:
    """Reads server/.env, letting real environment variables override it."""
    vals = {}
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    for k in ("DISCORD_BOT_TOKEN", "DISCORD_GUILD_ID", "DISCORD_ADMIN_ROLE_ID",
              "DISCORD_BOT_API_URL", "EDITOR_PASSWORD", "PORT", "PUBLIC_BASE_URL"):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


class ApiError(Exception):
    def __init__(self, message: str, status=None):
        super().__init__(message)
        self.status = status


class EditorApi:
    """Small blocking client for the server's editor API (run it via asyncio.to_thread)."""

    def __init__(self, base_url: str, password: str):
        self.base = base_url.rstrip("/")
        self.password = password
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self._lock = threading.Lock()
        self._logged_in = False

    def _request(self, method: str, path: str, body=None, auth=True):
        headers = {"User-Agent": "GoDeepDiscordBot/1.0", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=10) as r:
                text = r.read().decode("utf-8", "replace")
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(text)
            except Exception:
                payload = {}
            if e.code == 401 and auth:
                self._logged_in = False
            raise ApiError(payload.get("error") or payload.get("detail") or f"HTTP {e.code}", e.code)
        except Exception as e:
            raise ApiError(str(e))

    def login(self):
        payload = self._request("POST", "/editor/login", {"name": "discord-bot", "password": self.password}, auth=False)
        if not payload.get("ok"):
            raise ApiError("editor login failed - check EDITOR_PASSWORD in server/.env")
        self._logged_in = True

    def call(self, method: str, path: str, body=None, auth=True):
        with self._lock:
            if auth and not self._logged_in:
                self.login()
            try:
                return self._request(method, path, body, auth=auth)
            except ApiError as e:
                if e.status == 401 and auth:
                    # Session cookie expired: sign in again and retry once.
                    self.login()
                    return self._request(method, path, body, auth=False)
                raise

    def health(self):
        return self.call("GET", "/health", auth=False)

    def overview(self):
        return self.call("GET", "/editor/api/overview")

    def players(self, q: str = "", limit: int = 25):
        return self.call("GET", "/editor/api/players?" + urllib.parse.urlencode({"q": q, "limit": limit}))

    def player(self, account_id: str):
        return self.call("GET", "/editor/api/player/" + urllib.parse.quote(account_id, safe=""))

    def logs(self, limit: int = 10, category: str = ""):
        return self.call("GET", "/editor/api/logs?" + urllib.parse.urlencode({"limit": limit, "category": category}))


SETTINGS = load_settings()
API_BASE = (SETTINGS.get("DISCORD_BOT_API_URL") or ("http://127.0.0.1:" + str(SETTINGS.get("PORT") or "8000"))).rstrip("/")
API = EditorApi(API_BASE, SETTINGS.get("EDITOR_PASSWORD", ""))
ADMIN_ROLE_ID = str(SETTINGS.get("DISCORD_ADMIN_ROLE_ID") or "").strip()

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
tree = bot.tree


def _admin(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if ADMIN_ROLE_ID and any(str(r.id) == ADMIN_ROLE_ID for r in interaction.user.roles):
        return True
    perms = interaction.user.guild_permissions
    return bool(perms.administrator or perms.manage_guild)


def _admin_check(interaction: discord.Interaction) -> bool:
    return _admin(interaction)


def _short_time(value) -> str:
    s = str(value or "").strip()
    if not s:
        return "never"
    return s.replace("T", " ").replace("Z", " UTC")[:23]


def _trunc(s, n: int) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


@bot.event
async def on_ready():
    guild_id = str(SETTINGS.get("DISCORD_GUILD_ID") or "").strip()
    try:
        if guild_id:
            synced = await tree.sync(guild=discord.Object(id=int(guild_id)))
        else:
            synced = await tree.sync()
        print(f"Logged in as {bot.user} ({bot.user.id}); synced {len(synced)} slash command(s) "
              f"({'guild ' + guild_id if guild_id else 'global'}).")
    except Exception as e:
        print(f"Logged in as {bot.user}, but command sync failed: {e}")
    print(f"Using server API {API_BASE}")


@tree.command(name="status", description="Show Go Deep private server status")
@app_commands.check(_admin_check)
async def status_cmd(interaction: discord.Interaction):
    try:
        health = await asyncio.to_thread(API.health)
        ov = await asyncio.to_thread(API.overview)
    except ApiError as e:
        await interaction.response.send_message(f"Server error: {_trunc(e, 300)}", ephemeral=True)
        return
    embed = discord.Embed(title="Go Deep server status", color=discord.Color.blurple())
    embed.add_field(name="Server", value=_trunc(ov.get("public_base_url") or API_BASE, 200), inline=False)
    embed.add_field(name="Accounts", value=f"{ov.get('accounts', 0)} ({ov.get('online_recent', 0)} active in last 10 min)")
    embed.add_field(name="Bases", value=str(ov.get("bases", 0)))
    embed.add_field(name="Bundles", value=str(ov.get("bundles", 0)))
    embed.add_field(name="Containers", value=str(ov.get("containers", 0)))
    embed.add_field(name="Private servers", value=str(ov.get("private_servers", 0)))
    embed.add_field(name="Version", value=str(health.get("version") or ov.get("version") or "0.1.7"))
    embed.add_field(name="Health", value="ok" if health.get("ok") else "unavailable")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="players", description="List players on the Go Deep server")
@app_commands.describe(search="Filter by display name or account ID", limit="How many players to show (1-25)")
@app_commands.check(_admin_check)
async def players_cmd(interaction: discord.Interaction, search: str = "", limit: int = 10):
    limit = max(1, min(int(limit), 25))
    try:
        data = await asyncio.to_thread(API.players, search, limit)
    except ApiError as e:
        await interaction.response.send_message(f"Server error: {_trunc(e, 300)}", ephemeral=True)
        return
    players = data.get("players") or []
    total = data.get("total", len(players))
    if not players:
        await interaction.response.send_message("No players found.", ephemeral=True)
        return
    lines = []
    for p in players:
        b = p.get("banStatus") or {}
        banned = " [banned]" if (b.get("permBan") or b.get("tempBan")) else ""
        lines.append(f"**{_trunc(p.get('displayName') or '?', 40)}** `{p.get('accountID')}`{banned} - "
                     f"{p.get('loginCount', 0)} login(s), last {_short_time(p.get('lastLoginAt'))}")
    embed = discord.Embed(title="Players", description=_trunc("\n".join(lines), 4000), color=discord.Color.blurple())
    embed.set_footer(text=f"Showing {len(players)} of {total}")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="player", description="Show details for one Go Deep player")
@app_commands.describe(account_id="The player's account ID (for example 10043662903128360)")
@app_commands.check(_admin_check)
async def player_cmd(interaction: discord.Interaction, account_id: str):
    account_id = account_id.strip()
    try:
        data = await asyncio.to_thread(API.player, account_id)
    except ApiError as e:
        await interaction.response.send_message(f"Player not found or server error: {_trunc(e, 300)}", ephemeral=True)
        return
    p = data.get("player") or {}
    cur = p.get("currencies") or {}
    res = {k: len(p.get("researched_" + k) or []) for k in ("item", "block", "blockSet", "cosmetic")}
    ban = p.get("banStatus") or {}
    embed = discord.Embed(title=f"Player: {_trunc(p.get('displayName') or '?', 80)}", color=discord.Color.blurple())
    embed.add_field(name="Account ID", value=f"`{p.get('accountID') or account_id}`")
    embed.add_field(name="Logins", value=str(p.get("loginCount", 0)))
    embed.add_field(name="Last login", value=_short_time(p.get("lastLoginAt")))
    embed.add_field(name="Created", value=_short_time(p.get("createdAt")))
    embed.add_field(name="Client", value=_trunc(p.get("lastClientVersion") or "-", 40))
    embed.add_field(name="Currencies", value=f"coins {cur.get('coins', 0)}, research_main {cur.get('research_main', 0)}")
    embed.add_field(name="Researched", value=f"items {res['item']}, blocks {res['block']}, block sets {res['blockSet']}, cosmetics {res['cosmetic']}")
    embed.add_field(name="Bases", value=str(len(p.get("bases") or [])))
    embed.add_field(name="Containers", value=str(len(p.get("_containers") or p.get("containers") or {})))
    banned = bool(ban.get("permBan") or ban.get("tempBan"))
    embed.add_field(name="Banned", value=("yes" if banned else "no") + (f" - {_trunc(ban.get('banReason'), 80)}" if banned and ban.get("banReason") else ""))
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="logs", description="Show recent Go Deep server log lines")
@app_commands.describe(category="Optional category filter: login, lambda, account, purchase, editor, report", limit="How many lines (1-25)")
@app_commands.check(_admin_check)
async def logs_cmd(interaction: discord.Interaction, category: str = "", limit: int = 10):
    limit = max(1, min(int(limit), 25))
    try:
        data = await asyncio.to_thread(API.logs, limit, category.strip())
    except ApiError as e:
        await interaction.response.send_message(f"Server error: {_trunc(e, 300)}", ephemeral=True)
        return
    rows = data.get("logs") or []
    if not rows:
        await interaction.response.send_message("No log entries found.", ephemeral=True)
        return
    lines = []
    for r in rows:
        raw_ts = r.get("ts")
        if isinstance(raw_ts, (int, float)):
            import datetime
            ts = datetime.datetime.fromtimestamp(raw_ts, datetime.timezone.utc).strftime("%m-%d %H:%M:%S UTC")
        else:
            ts = _short_time(raw_ts)
        lines.append(f"`{ts}` **{r.get('category', '')}** {_trunc(r.get('message', ''), 160)}")
    embed = discord.Embed(title="Recent logs" + (f" ({category})" if category else ""),
                          description=_trunc("\n".join(lines), 4000), color=discord.Color.blurple())
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.error
async def on_tree_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CheckFailure):
        msg = "You need the Manage Server permission (or the configured admin role) to use this command."
    else:
        msg = f"Command failed: {_trunc(error, 300)}"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


def main():
    token = str(SETTINGS.get("DISCORD_BOT_TOKEN") or "").strip()
    if not token:
        print("DISCORD_BOT_TOKEN is missing. Put your bot token in server/.env (see README, 'Optional: Discord bot').")
        return 1
    if not SETTINGS.get("EDITOR_PASSWORD"):
        print("EDITOR_PASSWORD is missing in server/.env. Start the server once (start.bat / ./start.sh) first.")
        return 1
    print(f"Starting Go Deep Discord bot (server API {API_BASE})...")
    try:
        bot.run(token)
    except discord.LoginFailure:
        print("Discord rejected DISCORD_BOT_TOKEN (check/reset the token in the Developer Portal).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
