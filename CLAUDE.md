# CLAUDE.md

Guide for Claude Code working in this repo. Read this first.

## What this is

An unofficial, self-hosted private-server backend for **Go Deep 0.1.7** (FastAPI +
stdlib sqlite3) with a web editor at `/editor`. This is the **server side only**: there
is no game client, APK, mod or patching code in this repository.

Server layout:

| Path | What |
|---|---|
| `server/main.py` | FastAPI app: `POST /questLogIntoAccount`, `/health`, lambda router, AWS router, editor mount |
| `server/config.py` | `.env` loading and constants (`EXPECTED_APP_VERSION`, paths, etc.) |
| `server/services/store.py` | Tiny SQLite document store (`docs` + `logs` tables, collections: accounts, globals, bundles, containers, bases, private_servers, player_statuses, donations, reports, config, rotations) |
| `server/services/defaults.py` | Default documents: account, container, globals, `config.main` switches, bundles |
| `server/services/accounts.py` | `do_login`, `researched_for_login`, `apply_starting_grants`, `add_researched`, sessions |
| `server/services/catalog.py` | Researchable catalog lists for 0.1.7 and classify helpers |
| `server/services/inventory.py` | Inventory container helpers (`grant_all_items`, item add/remove) |
| `server/handlers/` | Business logic: account, inventory, bases, world, private servers |
| `server/routers/lambda_router.py` | Lambda envelope + 33 `g3_*` lambdas + 9 private-server lambdas |
| `server/routers/aws_router.py` | Fake Cognito Identity and STS |
| `server/routers/editor_router.py` | Editor API (`/editor/api/...`) |
| `server/static/editor_ui.html` | Single-page editor UI |
| `tools/smoke_test.py` | End-to-end test against a running server |
| `tools/discord_bot.py`, `server/requirements-bot.txt`, `start-bot.bat`/`start-bot.sh` | Optional `discord.py` admin slash-command bot (`/status`, `/players`, `/player <id>`, `/logs`); uses the editor API with `EDITOR_PASSWORD`; `discord.py` is optional and not imported by the server |

## Typical tasks

**Start a local server**

- Windows: `start.bat`; Linux/macOS: `./start.sh`. First run creates `server/.venv`,
  installs `requirements.txt`, creates `server/.env` (random `EDITOR_PASSWORD` /
  `EDITOR_SECRET`), starts uvicorn on `PORT` (default 8000).
- Manual: from `server/`, `.venv\Scripts\python -m uvicorn main:app --host 0.0.0.0 --port 8000`.

**Run the tests**

```
server\.venv\Scripts\python tools/smoke_test.py http://127.0.0.1:8000 --editor-password <pw>
```

It must end with `ALL PASS`. It logs in the throwaway account `o_1000000000000001`
("KitTester"), exercises Cognito/STS and every lambda, checks the editor API and cleans
up the test player (pass `--keep` to leave it). Against a public URL, requests need a
Unity-like `User-Agent` (the script already sends one) because of Cloudflare bot checks.

**Server changes**

- Match the surrounding style; comments explain why.
- Run `smoke_test.py` against a running server after changes.
- The database is `server/data/godeep.sqlite3` (gitignored; `DATA_DIR` in `.env`).
  Deleting it resets everything; `SEED_WORLD=1` re-seeds default config/globals/bundles.

## Wire protocol

- **Login** `POST /questLogIntoAccount`: request JSON has `applicationVersion`,
  `compatVersion`, `oculusNonce`, `sessionNonce`, `accountID` (numeric user id),
  `oculusName`, `password`; the 0.1.7 client also adds `contentBuild`,
  `contentKeyVersion` (`"5a6d33af13f6d926afb5dbce8e0c4731"`), `contentIntegrity` and
  `contentKeyPublicKey` (base64 X.509 RSA-2048 public key). Success reply is
  `{"data": <reply>}` - the 0.1.7 client parses login fields from `parsed["data"]`, so
  successful replies **must** be wrapped. The inner reply has `account`, `metaIAPs`,
  `accountID`, `serverTime`, `pendingMessages`, `newGameSession` (`gameSessionID`,
  `expireTimestamp`), `privateServers`. When the request contains `contentKeyPublicKey`,
  the reply must also include `contentEncryptionKey` with **exactly three keys**:
  `fileName` = `"trass_terrain.bundle"`, `version` =
  `"5a6d33af13f6d926afb5dbce8e0c4731"`, `wrappedKeyBase64` =
  base64(RSA-OAEP-SHA256(clientPublicKey, 32-byte content key)); the client validates
  those keys and Base64 round-trip and decrypts the wrapped key, otherwise the login
  fails with "Please sign in again.". `server/services/content_key.py` implements the
  DER parser and OAEP-SHA256 encryption with the standard library only
  (`build_content_encryption_key`). Errors stay raw at the top level:
  `{"err_type": "<CODE>", "message": "..."}`. Dates are ISO-8601 UTC strings
  (`YYYY-MM-DDTHH:MM:SS.mmmZ`).
- **Account researchables** inside `account`: string lists `researched_item`,
  `researched_block`, `researched_blockSet`, `researched_cosmetic` (outfit group keys
  like `miner` count as cosmetic). The camelCase `researched*Keys` fields are only a
  client-side PlayerPrefs cache and are not used in the login reply.
- **Lambdas** `POST /2015-03-31/functions/<name>/invocations`: every reply is
  `{"statusCode": 200, "body": "<JSON string>"}` (body is always a JSON **string**, even
  for booleans/strings). An `err_type` inside `body` is an application error. The client
  injects `accountID` and `gameSessionID` into each body; a stale session gets
  `{"err_type":"INVALID_GAME_SESSION"}` and the client calls `refreshGameSessionID`.
  `server/routers/lambda_router.py` lists all lambda names and payload shapes.
- **Cognito/STS** at `POST /`: `X-Amz-Target: AWSCognitoIdentityService.<Op>` JSON for
  Cognito Identity, form `Action=...` XML for STS. Signatures are not checked.
- **Editor** `/editor` + `/editor/api/...` (signed `HttpOnly` cookie via `EDITOR_SECRET`).

## Config (`server/.env`)

`DATA_DIR`, `PORT`, `PUBLIC_BASE_URL`, `EDITOR_PASSWORD`, `EDITOR_SECRET`, `SEED_WORLD`,
`SESSION_HOURS`, `ENFORCE_VERSION`, `EXPECTED_APP_VERSION`, `EXPECTED_COMPAT_VERSION`,
`ALLOWED_ACCOUNT_IDS`, `DISCORD_INVITE_URL`, `ADMIN_DISCORD_WEBHOOK`. Optional Discord
bot settings: `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_ADMIN_ROLE_ID`,
`DISCORD_BOT_API_URL` (see `tools/discord_bot.py` and README "Optional: Discord bot").
See `server/.env.example`. `server/.env` is gitignored - never commit it or print its
secrets.

Runtime-editable settings live in the SQLite `config` collection (`config.main` in the
editor Config page): `grant_all_researchables` (default false), `grant_all_items`
(default false), `all_item_stack_count` (64), `free_kit_items`, store SKUs,
`grind_multiplier`, `default_owned_researchables`, `default_owned_bundles`. The Players
page has **Grant everything** (`POST /editor/api/player/<id>/grant_all`) for existing
players.

## Conventions

- Plain text in anything players or hosts see: no emojis. US spelling.
- Never commit secrets (`.env`, keys), databases or logs; `.gitignore` covers them.
- Match the surrounding code style. After server changes run `tools/smoke_test.py`.
- This repo is server-only: do not add game binaries, client patches or assets here.
