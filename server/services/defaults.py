"""Default documents and small helpers shared by the Go Deep handlers and editor.

The shapes here follow what the stock 0.1.7 client reads out of
`questLogIntoAccount` and the `g3_*` lambdas (see CLAUDE.md, "Wire protocol").
Unknown / missing JSON fields are tolerated by the client's `$Jb` accessors, so
defaults stay intentionally small and every extra key can be edited in the
editor or seeded from server/seed/.
"""
import copy
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from config import SESSION_HOURS

# Currency type strings accepted by AccountManager.$cob: "coins" and
# "research_main". Keep them in this order for the editor.
CURRENCY_TYPES = ["coins", "research_main"]

# Researchable kinds ($cl enum, minus 0): the login account field for each kind
# is "researched_<kind>". Matches services/catalog.py:KINDS.
RESEARCH_KINDS = ("item", "block", "blockSet", "cosmetic")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """ISO-8601 UTC with milliseconds and Z (parsed by .NET DateTime.TryParse)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def now_iso() -> str:
    return iso(now_utc())


def parse_dt(value, default=None):
    """Best-effort parse of the date strings the client sends back."""
    if value is None:
        return default
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except Exception:
            return default
    s = str(value).strip()
    if not s:
        return default
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%m/%d/%Y %H:%M:%S"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return default
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def new_id(nbytes: int = 16) -> str:
    return secrets.token_hex(nbytes)


def new_game_session_id() -> str:
    return uuid.uuid4().hex


def session_expiry() -> str:
    return iso(now_utc() + timedelta(hours=SESSION_HOURS))


def default_ban_status() -> dict:
    return {
        "type": "none",
        "mute": False,
        "tempBan": False,
        "permBan": False,
        "banReason": "",
        "warnReason": "",
        "remainingBanDuration": 0,
    }


def default_account(account_id: str, display_name: str = "") -> dict:
    """A fresh account document. Editable in the editor (Players tab)."""
    now = now_iso()
    name = (display_name or "").strip() or f"Player-{account_id[-4:] if account_id else '0000'}"
    return {
        "accountID": account_id,
        "displayName": name,
        "createdAt": now,
        "loginTime_first": now,
        "lastLoginAt": now,
        "dataSegment": "default",
        "primaryBaseID": "base_0",
        "bases": ["base_0"],
        "currencies": {"coins": 0, "research_main": 0},
        "currencyIsAtLimits": {},
        "appearance_activeCosmetics": [],
        "redeemedGlobalRotationRewards": {},
        "roleKeys": [],
        "privateServers": [],
        "ownedBundles": [],
        # The account object at login carries four researched key lists, one per
        # researchable kind (see account_for_login and services/catalog.py).
        "researched_item": [],
        "researched_block": [],
        "researched_blockSet": [],
        "researched_cosmetic": [],
        # legacy flat list shown in the editor; the four lists above are what the client reads
        "ownedResearchables": [],
        "research": {},
        "freeKitResetTimestamp": now,
        "freeKitLastRedeem": "",
        "grindLastRedeem": "",
        "achievements": {},
        "banStatus": default_ban_status(),
        "lootPools": {},
        # server-side bookkeeping (never sent verbatim to the client)
        # timestamp of the one-time grant_all_items inventory grant ("" = not yet granted)
        "allItemsGranted": "",
        "gameSessionID": "",
        "gameSessionExpire": "",
        "gameSessionHistory": [],
        "loginCount": 0,
        "lastClientVersion": "",
    }


def account_for_login(account: dict, researched=None) -> dict:
    """The `account` object inside the questLogIntoAccount reply.

    AccountManager.$XNb reads the currency balances from top-level int fields
    named after the currency type ("coins", "research_main") and the at-limit
    flags from the "currencyIsAtLimits" object (same keys -> bool). It also
    reads the owned researchables from four top-level string lists:
    researched_item, researched_block, researched_blockSet, researched_cosmetic
    (built at runtime as "researched_" + $Cl.$cGB(kind)). `researched` is the
    kind -> keys mapping from services/accounts.py:researched_for_login; when
    omitted the account document's own lists are sent.
    """
    currencies = account.get("currencies") or {}
    raw_limits = account.get("currencyIsAtLimits") or {}
    limits = {k: bool(raw_limits.get(k, False)) for k in CURRENCY_TYPES}
    for k, v in raw_limits.items():
        limits.setdefault(k, bool(v))
    if researched is None:
        researched = {kind: list(account.get(f"researched_{kind}") or []) for kind in RESEARCH_KINDS}
    out = {
        "displayName": account.get("displayName", ""),
        "primaryBaseID": account.get("primaryBaseID", "base_0"),
        "currencyIsAtLimits": limits,
        "appearance_activeCosmetics": list(account.get("appearance_activeCosmetics", []) or []),
        "redeemedGlobalRotationRewards": account.get("redeemedGlobalRotationRewards", {}) or {},
        "roleKeys": list(account.get("roleKeys", []) or []),
        "privateServers": list(account.get("privateServers", []) or []),
        "ownedBundles": list(account.get("ownedBundles", []) or []),
        "freeKitResetTimestamp": account.get("freeKitResetTimestamp") or now_iso(),
        "bases": list(account.get("bases", []) or []),
        "loginTime_first": account.get("loginTime_first") or account.get("createdAt") or now_iso(),
        "dataSegment": account.get("dataSegment", "default"),
        "banStatus": account.get("banStatus") or default_ban_status(),
    }
    for k in CURRENCY_TYPES:
        try:
            out[k] = int(currencies.get(k, 0))
        except (TypeError, ValueError):
            out[k] = 0
    for kind in RESEARCH_KINDS:
        vals = researched.get(kind) or []
        out[f"researched_{kind}"] = [str(v) for v in vals if isinstance(v, str) and v]
    return out


def default_globals() -> dict:
    """World globals served by the g3_fetchGlobal lambda.

    Keys match the client's $tb enum: applicationVersion, activeBundleKey_A,
    price_newBase, conversion_coins_research_main, newsData, isAlphaOpen,
    activeBundleKey_B.
    """
    return {
        "applicationVersion": "0.1.7",
        "activeBundleKey_A": "",
        "activeBundleKey_B": "",
        "price_newBase": 100,
        "conversion_coins_research_main": {
            "inputCurrencyType": "coins",
            "inputAmount": 100,
            "outputCurrencyType": "research_main",
            "outputAmount": 1,
        },
        "newsData": {
            "newsHeadline": "Welcome to Go Deep",
            "newsMessage": "This world runs on a private server hosted with GoDeep-HostKit.",
            "newsTimestamp": now_iso(),
        },
        "isAlphaOpen": True,
    }


def default_bundle(sku: str = "") -> dict:
    """A bundle the g3_fetchBundle lambda can serve. centCost is in cents."""
    return {
        "bundleSKU": sku,
        "displayName": sku or "Bundle",
        "centCost": 0,
        "currencyType": "coins",
        "currencyAmount": 0,
        "expireTimestamp": iso(now_utc() + timedelta(days=3650)),
        "researchables": {},
    }


def default_config() -> dict:
    """Misc server-side knobs stored in the `config` collection (id `main`)."""
    return {
        # sku -> {currencyType, currencyAmount} paid out by questPurchaseCurrency
        "store_purchase_skus": {
            "coins_small": {"currencyType": "coins", "currencyAmount": 100},
            "coins_medium": {"currencyType": "coins", "currencyAmount": 500},
            "coins_large": {"currencyType": "coins", "currencyAmount": 1200},
        },
        # multiplier applied to the client's idealAmount in redeemGrindCurrency
        "grind_multiplier": 1.0,
        # Optional admin switch (Config page). When true, every login reply
        # grants every researchable in services/catalog.py on top of whatever
        # the account has already researched. Off by default.
        "grant_all_researchables": False,
        # Optional admin switch. When true, every login tops the player's
        # inventory (inv_<accountID>) up with every item in the catalog
        # (stackables to all_item_stack_count, one unique instance of every
        # other item). Off by default.
        "grant_all_items": False,
        # copies of each stackable item handed out by grant_all_items
        "all_item_stack_count": 64,
        # extra researchable keys every new account gets for free (flat list;
        # keys are sorted into researched_<kind> by the catalog)
        "default_owned_researchables": [],
        # bundles every new account owns
        "default_owned_bundles": [],
    }


def default_container() -> dict:
    """Empty $gg-shaped container (fetchContainer reply)."""
    return {}


def item(key: str, count: int = 1, unique_id: str = "", metadata=None) -> dict:
    """One inventory item in the JSON shape ItemSavingManager.$qRA accepts."""
    it = {"itemKey": key, "count": int(count), "uniqueID": unique_id}
    if metadata:
        it["metadata"] = metadata if isinstance(metadata, str) else json.dumps(metadata, separators=(",", ":"))
    return it


def new_unique_id() -> str:
    return uuid.uuid4().hex


def deep_copy(x):
    return copy.deepcopy(x)
