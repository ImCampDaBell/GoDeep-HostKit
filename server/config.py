"""Settings for the Go Deep 0.1.7 self-host server.

Everything lives in server/.env (created on first run by start.bat / start.sh via
setup_env.py). Missing keys fall back to the defaults below so the server also
runs with no .env at all (handy for tests).
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load_env(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


_FILE_ENV = _load_env(os.path.join(HERE, ".env"))
for _k, _v in _FILE_ENV.items():
    os.environ.setdefault(_k, _v)


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


def env_int(key: str, default: int) -> int:
    try:
        return int(env(key, str(default)))
    except ValueError:
        return default


def env_bool(key: str, default: bool = False) -> bool:
    return env(key, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


# ---- network ---------------------------------------------------------------
PORT = env_int("PORT", 8000)
HOST = env("HOST", "0.0.0.0")
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

# ---- storage ---------------------------------------------------------------
# SQLite file holding every account, world global, bundle and editor setting.
# No database server to install: back it up by copying this one file.
DATA_DIR = env("DATA_DIR", "./data")
if not os.path.isabs(DATA_DIR):
    DATA_DIR = os.path.normpath(os.path.join(HERE, DATA_DIR))
DB_PATH = env("DB_PATH", "")
if not DB_PATH:
    DB_PATH = os.path.join(DATA_DIR, "godeep.sqlite3")
elif not os.path.isabs(DB_PATH):
    DB_PATH = os.path.normpath(os.path.join(HERE, DB_PATH))

# ---- editor ------------------------------------------------------------------
EDITOR_PASSWORD = env("EDITOR_PASSWORD", "")
EDITOR_SECRET = env("EDITOR_SECRET", "")
EDITOR_SESSION_DAYS = env_int("EDITOR_SESSION_DAYS", 7)

# ---- world ---------------------------------------------------------------------
SEED_WORLD = env_bool("SEED_WORLD", True)
# When 1, logins always get a fresh session id (and refreshGameSessionID rotates
# it). Turn off only for debugging a stuck session.
ROTATE_SESSION_ON_LOGIN = env_bool("ROTATE_SESSION_ON_LOGIN", True)
SESSION_HOURS = env_int("SESSION_HOURS", 24)

# ---- client gates ----------------------------------------------------------------
# The stock 0.1.7 client sends the versions below. Logging the values it really
# sends is always on (server/logs or the editor's Log tab); ENFORCE_VERSION=1
# additionally rejects mismatched clients with INCOMPATIBLE_VERSION.
EXPECTED_APP_VERSION = env("EXPECTED_APP_VERSION", "0.1.7")
EXPECTED_COMPAT_VERSION = env("EXPECTED_COMPAT_VERSION", "")
ENFORCE_VERSION = env_bool("ENFORCE_VERSION", False)
# Accept only these account ids (comma separated; blank = everyone).
ALLOWED_ACCOUNT_IDS = [x.strip() for x in env("ALLOWED_ACCOUNT_IDS", "").split(",") if x.strip()]

# ---- community links -----------------------------------------------------------
DISCORD_INVITE_URL = env("DISCORD_INVITE_URL", "https://discord.gg/godeepvr")
ADMIN_DISCORD_WEBHOOK = env("ADMIN_DISCORD_WEBHOOK", "")

# ---- AWS constants the stock 0.1.7 client was built with ------------------------
# Used for the fake Cognito Identity / STS replies and the client-fingerprint
# (build gate) checks in the mod.
GODEEP_API_HOST = "o88uiifo0f.execute-api.us-west-1.amazonaws.com"
GODEEP_AWS_REGION = "us-west-1"
GODEEP_COGNITO_POOL = "us-west-1:e33bf007-f8c8-44af-a532-4f7ddb5f91ad"
GODEEP_SHARED_PASSWORD = "n1h0KX*dm,~1!,-j"
GODEEP_LAMBDA_PREFIX = "g3_"
