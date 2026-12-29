# Go Deep 0.1.7 private server (self-host backend)

Run your own Go Deep 0.1.7 backend on your own PC, with a web editor for players,
globals, bundles and logs. This repository is the **server side only**: the FastAPI
backend, the SQLite store, the API Gateway / Lambda / Cognito-compatible endpoints and
the `/editor` web admin site. It does not contain any game files, game client or client
modification code.

It is an unofficial, fan-made project for private, self-hosted play. It is not
affiliated with, sponsored by or endorsed by Trass Games. See
[Disclaimer and compliance](#disclaimer-and-compliance).

## What you get

- **A server** that runs in a console window on your PC (`start.bat` on Windows,
  `start.sh` on Linux/macOS): login and accounts, inventories, bases, bundles, globals,
  private servers, achievements, fake AWS Cognito/STS credentials, and a web editor at
  `/editor`.
- **One SQLite file** (`server/data/godeep.sqlite3`) stores everything: accounts,
  containers, bases, private servers, config, logs. No database server to install.
- **An end-to-end smoke test** (`tools/smoke_test.py`) that logs in a throwaway account
  and exercises all endpoints against a running server.
- **Optional admin switches** on the Config page: `grant_all_researchables`,
  `grant_all_items`, `all_item_stack_count`, free kit items, store SKUs, grind multiplier,
  and a **Grant everything** button on the Players page. Both grant switches are off by
  default, so a fresh install behaves like a normal private server.

## What you need

- A PC that stays on while people play (Windows, Linux or macOS).
- **Python 3.11+**: on Windows get it from https://www.python.org/downloads/ and tick
  "Add python.exe to PATH" (the `python` that opens the Microsoft Store does not work).
- A Go Deep 0.1.7 client that connects to your server address (not included here).
- Optional: a domain or Cloudflare tunnel (`start.bat --tunnel` / `./start.sh --tunnel`)
  if players connect over the internet instead of your LAN.

## Setup

### 1. Start the server

Windows: double-click `start.bat`. Linux/macOS: `./start.sh`.

The first run installs the Python packages (`fastapi`, `uvicorn`) into `server/.venv`,
creates `server/.env` with a random editor password (printed in the window and stored as
`EDITOR_PASSWORD` in `server/.env`), and starts the server on port 8000.

Check it: `python tools/smoke_test.py http://127.0.0.1:8000 --editor-password <password>`

It should end with `ALL PASS`. The test account (`o_1000000000000001`) is deleted again
unless you pass `--keep`.

### 2. Open the editor

Go to `http://127.0.0.1:8000/editor` (or `https://<your-domain>/editor`) and sign in
with any name and the `EDITOR_PASSWORD` from `server/.env`.

Pages: Overview, Players (edit, reset, give items, grant everything, delete), Config
(feature switches), Globals, Bundles, Private servers, Logs, Reports.

### 3. Point your players at your server

Set `PUBLIC_BASE_URL` in `server/.env` to the address your players will use (for example
`http://192.168.1.20:8000` on your LAN or `https://godeep.your-domain.com` for a tunnel),
restart the server, and use that same address in the client that connects to it.

## Optional: Discord login notifications (webhook)

The server can post a short message to one of your Discord channels whenever a player
logs in. This uses a Discord **webhook** (not a full bot):

1. In Discord, open your server's **Server Settings -> Integrations -> Webhooks** (or the
   channel's **Edit Channel -> Integrations -> Webhooks**) and click **New Webhook**.
2. Give it a name, choose the channel, and click **Copy Webhook URL**.
3. In `server/.env`, set `ADMIN_DISCORD_WEBHOOK=<the webhook URL>` and restart the server.
4. Each login now posts a message like `[GoDeep] Player (100...) logged in`. Leave the
   setting blank to turn notifications off. Keep the webhook URL private - anyone who has
   it can post to that channel.

## Optional: Discord bot (slash commands)

The repository includes an optional Discord bot (`tools/discord_bot.py`) with read-only
admin slash commands: `/status` (server overview), `/players [search]` (player list),
`/player <account_id>` (one account's details) and `/logs [category] [limit]` (recent
log lines). It talks to the running server's editor API using `EDITOR_PASSWORD`.

1. Open https://discord.com/developers/applications -> **New Application** -> **Bot** ->
   **Reset Token** and copy the token.
2. Invite it to your Discord server: **OAuth2 -> URL Generator**, tick the scopes `bot`
   and `applications.commands`, tick permissions **Send Messages** and **Embed Links**,
   open the generated URL and add it to your server.
3. In `server/.env` set `DISCORD_BOT_TOKEN=<token>`. Optional: `DISCORD_GUILD_ID=<your
   Discord server ID>` makes slash commands appear immediately (Discord Settings ->
   Advanced -> Developer Mode, right-click your server -> Copy Server ID);
   `DISCORD_ADMIN_ROLE_ID=<role ID>` lets that role use the commands (members with the
   **Manage Server** permission can always use them).
4. Start the server, then run `start-bot.bat` (Windows) or `./start-bot.sh`
   (Linux/macOS). The first run installs `discord.py` into `server/.venv` from
   `server/requirements-bot.txt`. Keep its window open.
5. In Discord use `/status`, `/players`, `/player <account_id>` or `/logs`; replies are
   ephemeral (only you see them).

Notes: the bot token is a secret - keep it in `server/.env` and never commit it. The bot
connects to `DISCORD_BOT_API_URL` (default `http://127.0.0.1:<PORT>`); if you run the bot
on another machine, set `DISCORD_BOT_API_URL=https://your-domain` and `EDITOR_PASSWORD`.
`discord.py` is a separate optional dependency only needed when you run the bot. The
official Go Deep Discord bot / account linking is not part of this private server.

## Hosting on your own server or with your own domain

The server is also the website: it serves the editor at `/editor`, the health check at
`/health` and all game API endpoints on the same address, so you do not need a separate
web server. `deploy/` has ready-to-edit `godeep.service` (systemd) and `Caddyfile`
(automatic HTTPS).

### Option A - LAN only (same Wi-Fi)

1. Start the server: `./start.sh` (Linux/macOS) or `start.bat` (Windows).
2. Find your PC's LAN address (for example `192.168.1.20`) and set
   `PUBLIC_BASE_URL=http://192.168.1.20:8000` in `server/.env`, then restart the server.
3. Allow TCP port 8000 through your firewall (on Windows, allow Python on Private networks).
4. Players use `http://192.168.1.20:8000` as their server address; you open
   `http://192.168.1.20:8000/editor` (or `http://127.0.0.1:8000/editor` on the PC itself).

### Option B - VPS / always-on server + your own domain (HTTPS website)

1. Install Python 3.11+ and git on the VPS, then copy/clone this repository to
   `/opt/godeep/GoDeep-HostKit`.
2. Create the virtualenv and settings on the server:

   ```
   cd /opt/godeep/GoDeep-HostKit/server
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   .venv/bin/python setup_env.py
   ```

3. Edit `server/.env`: set `PUBLIC_BASE_URL=https://godeep.your-domain.com`, keep
   `PORT=8000`, and keep the generated `EDITOR_PASSWORD` / `EDITOR_SECRET` private.
4. Point your domain's DNS A/AAAA record at the VPS and allow TCP ports 80 and 443 in the
   VPS firewall / cloud security group.
5. Put an HTTPS reverse proxy in front of the app. With [Caddy](https://caddyserver.com)
   (certificates are obtained and renewed automatically): install Caddy, copy
   `deploy/Caddyfile` to `/etc/caddy/Caddyfile`, replace `godeep.your-domain.com` with
   your domain, then `sudo systemctl reload caddy`. Nginx or Apache work the same way:
   proxy `https://godeep.your-domain.com` to `http://127.0.0.1:8000`.
6. Run the server as a service so it survives reboots and crashes: copy
   `deploy/godeep.service` to `/etc/systemd/system/godeep.service`, adjust `User`,
   `WorkingDirectory` and the paths, then:

   ```
   sudo systemctl daemon-reload
   sudo systemctl enable --now godeep
   ```

7. Check it: `curl https://godeep.your-domain.com/health` should return
   `{"ok":true,...}`. Your website/editor is `https://godeep.your-domain.com/editor`;
   players use `https://godeep.your-domain.com` as their server address.
8. Back up `server/data/godeep.sqlite3` (the entire database) regularly.

### Option C - Cloudflare Tunnel (no open ports)

- **Temporary URL for testing:** `start.bat --tunnel` (Windows) or `./start.sh --tunnel`
  prints a random `https://....trycloudflare.com` address. Put that address in
  `PUBLIC_BASE_URL` (or use the `godeep-config.txt` override on test headsets) and in the
  client. Quick-tunnel addresses change on every restart.
- **Permanent URL with your own domain:** install `cloudflared`, then
  `cloudflared tunnel login`, `cloudflared tunnel create godeep`,
  `cloudflared tunnel route dns godeep godeep.your-domain.com`, and run the tunnel with a
  config that routes `godeep.your-domain.com` to `http://127.0.0.1:8000` (install
  cloudflared as a service so it starts on boot). Set
  `PUBLIC_BASE_URL=https://godeep.your-domain.com`.

### Free website / landing page options

- **GitHub Pages** (free for public repos) can host a static website at
  `https://<your-username>.github.io/<repo>/` - handy as a landing page with your server
  address, instructions and links. GitHub Pages is static-only, so it cannot run this
  Python server or the SQLite database itself; the server still runs on your PC/VPS or
  through a tunnel, and the game client still uses that server address.
- Other free static hosts work the same way: **Cloudflare Pages**, **Netlify** and
  **Vercel** all offer free static sites (and free subdomains; your own domain can be
  attached if you have one).
- Free/cheap places to run the Python server itself: free-tier cloud VMs (for example
  Oracle Cloud Always Free, Google Cloud e2-micro free tier) or free web-service tiers
  (Render, Railway, Fly.io, PythonAnywhere). Check their current limits: the server
  needs a persistent disk for `server/data/godeep.sqlite3` (SQLite), and free web-service
  tiers often sleep when idle or wipe ephemeral disks on redeploy.
- The built-in `/editor` page is already served by the server at your server address
  (for example `https://godeep.your-domain.com/editor`), so a separate website is
  optional.

### Hosting notes

- Bind uvicorn to `127.0.0.1` (as in `deploy/godeep.service`) when Caddy, Nginx or
  cloudflared is in front of it; bind to `0.0.0.0` only when players connect directly to
  `PORT`.
- Use an `https://` address for anything on the internet.
- The editor has a single shared password (`EDITOR_PASSWORD`): anyone with the URL and
  password can edit players, so use a long password and do not share it.
- Restart the server after changing `server/.env` (`sudo systemctl restart godeep` on a
  VPS). On a public domain, run
  `python tools/smoke_test.py https://your-domain --editor-password <pw>` to verify the
  full path; the script sends a Unity-like User-Agent to pass Cloudflare bot checks.

## Settings (`server/.env`)

| Key | Meaning |
|---|---|
| `DATA_DIR` | Folder for `godeep.sqlite3` (relative to `server/` unless absolute) |
| `PORT` | Listen port, default 8000 |
| `PUBLIC_BASE_URL` | Address players use to reach this server |
| `EDITOR_PASSWORD` / `EDITOR_SECRET` | Editor sign-in and session cookie signing (generated on first run; never commit `.env`) |
| `SEED_WORLD` | Insert default globals/bundles/config into an empty database at startup |
| `SESSION_HOURS` | How long a login game session stays valid |
| `ENFORCE_VERSION` / `EXPECTED_APP_VERSION` / `EXPECTED_COMPAT_VERSION` | Optional client version gate (`INCOMPATIBLE_VERSION` reply) |
| `ALLOWED_ACCOUNT_IDS` | Optional comma-separated allowlist of account IDs (blank = everyone) |
| `ADMIN_DISCORD_WEBHOOK` | Optional webhook for login notifications |

## Wire protocol (summary)

- `POST /questLogIntoAccount` - plain JSON login. On success the reply must be wrapped in
  `{"data": { ... }}` (the 0.1.7 client reads login fields from `parsed["data"]`). When
  the request includes `contentKeyPublicKey` (base64 X.509 RSA public key), the reply
  also includes `contentEncryptionKey` (`fileName` `"trass_terrain.bundle"`, `version`
  `"5a6d33af13f6d926afb5dbce8e0c4731"`, `wrappedKeyBase64` = RSA-OAEP-SHA256 wrapped
  32-byte key), which the client requires for session sync. Login errors stay at the top
  level: `{"err_type": "<CODE>", "message": "..."}`.
- `POST /2015-03-31/functions/<name>/invocations` - Lambda invoke endpoint. Every reply is
  an API-Gateway envelope `{"statusCode": 200, "body": "<JSON string>"}` (the body is a
  string, even for booleans). Bodies that contain an `err_type` are application errors.
- `POST /` - fake Cognito Identity (`X-Amz-Target: AWSCognitoIdentityService.*`) and STS
  (`Action=...`, XML) responses.
- `GET /health` - `{"ok": true}` health check.

`server/routers/lambda_router.py` lists all 33 `g3_*` account/world lambdas and the 9
private-server lambdas. `CLAUDE.md` has a more detailed contributor guide.

## Project layout

```
start.bat, start.sh          one-command setup / start
deploy/                      example godeep.service (systemd) + Caddyfile (HTTPS proxy)
server/main.py               FastAPI app: login, /health, routers, editor
server/config.py             .env loading and server constants
server/services/             SQLite store, defaults, accounts, catalog, inventory
server/handlers/             account, inventory, bases, world, private servers
server/routers/              lambda_router, aws_router, editor_router
server/static/editor_ui.html single-page editor
tools/smoke_test.py          end-to-end server test
```

## Development

- Run a local server: `server\.venv\Scripts\python -m uvicorn main:app --host 0.0.0.0 --port 8000` from `server/`.
- After server changes, run `tools/smoke_test.py` against the running server and make sure it ends with `ALL PASS`.
- Data lives in `server/data/godeep.sqlite3` (gitignored). Delete it to reset; defaults are
  seeded again at startup when `SEED_WORLD=1`.
- Never commit `server/.env`, `server/data/`, `.venv/` or logs.

## FAQ

- **Why doesn't this repository include the APK configuration or build template
  files?** This public repository is server-side only: it holds the backend, web editor
  and server tooling as a clean, self-contained web service. The APK template and
  configuration tools are kept separate and are not published in this repository. See
  "What you get" above for what is included here.

## Disclaimer and compliance

- This is an unofficial, fan-made private-server backend. It is not affiliated with,
  sponsored by or endorsed by Trass Games. Go Deep and its assets belong to Trass Games.
- This repository contains server code only. No game files, assets or client binaries are
  included or redistributed. You need your own legitimate copy of Go Deep 0.1.7 and a
  compatible client.
- Use it only for private, self-hosted play on your own server. Do not use it to attack,
  disrupt or harm the official game or other services, and do not use it to infringe
  others' rights.
- Never commit secrets: `server/.env`, editor passwords, signing keys and databases are
  gitignored. Keep your credentials private.
- The project's own code is MIT licensed (see `LICENSE`). Third-party Python packages
  installed at runtime (FastAPI, Uvicorn) keep their own licenses.
- If you are a rights holder and want something changed or removed, open an issue in this
  repository.
