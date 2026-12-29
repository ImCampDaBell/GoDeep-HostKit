"""Account lifecycle: login, game sessions, currencies, default data."""
import time

import config
from services import catalog as CAT
from services import content_key as CK
from services import defaults as D
from services import inventory as INV

COLL = "accounts"


def get_account(store, account_id: str):
    if not account_id:
        return None
    return store.get(COLL, account_id)


def save_account(store, account: dict) -> None:
    store.put(COLL, account["accountID"], account)


def add_researched(acc: dict, kind: str, key: str) -> bool:
    """Adds one key to researched_<kind> and the legacy ownedResearchables list."""
    key = str(key or "")
    if kind not in D.RESEARCH_KINDS or not key:
        return False
    changed = False
    lst = acc.get(f"researched_{kind}")
    if not isinstance(lst, list):
        lst = []
        acc[f"researched_{kind}"] = lst
        changed = True
    if key not in lst:
        lst.append(key)
        changed = True
    legacy = acc.get("ownedResearchables")
    if not isinstance(legacy, list):
        legacy = []
        acc["ownedResearchables"] = legacy
    if key not in legacy:
        legacy.append(key)
        changed = True
    return changed


def add_researchable(acc: dict, key: str, kind: str = "") -> bool:
    """Adds a researchable key, looking its kind up in the catalog when unknown."""
    key = str(key or "")
    if kind not in D.RESEARCH_KINDS:
        kind = CAT.kind_of(key) or ""
    if kind:
        return add_researched(acc, kind, key)
    # Not in the catalog (e.g. a custom/test key): keep it in the legacy list only.
    legacy = acc.setdefault("ownedResearchables", [])
    if key and key not in legacy:
        legacy.append(key)
        return True
    return False


def grant_all_researchables(acc: dict) -> int:
    """Writes every key in the catalog into the account's researched_* lists.

    This is normal ownership stored on the account (not a per-login overlay),
    so it stays in the player's account even if the host later turns
    config.main.grant_all_researchables off. Returns how many keys were added.
    """
    added = 0
    for kind, keys in CAT.all_researchable_keys().items():
        for key in keys:
            if add_researched(acc, kind, key):
                added += 1
    return added


def researched_for_login(store, acc: dict) -> dict:
    """kind -> keys sent as researched_<kind> in the login account object.

    The account document holds what this player owns. While
    config.main.grant_all_researchables is on the whole catalog
    (every item, block, block set and cosmetic, plus outfit group keys) is
    merged in as a safety net, so the client always gets everything even for an
    account that has not been through apply_starting_grants yet.
    """
    cfg = get_config(store)
    grant_all = bool(cfg.get("grant_all_researchables", False))
    full = CAT.all_researchable_keys() if grant_all else {}
    out = {}
    for kind in D.RESEARCH_KINDS:
        seen = []
        vals = acc.get(f"researched_{kind}")
        for v in (vals if isinstance(vals, list) else []):
            if isinstance(v, str) and v and v not in seen:
                seen.append(v)
        for v in full.get(kind, []):
            if v not in seen:
                seen.append(v)
        out[kind] = seen
    return out


def apply_starting_grants(store, acc: dict, created: bool) -> bool:
    """Makes an account own everything per config.main (new or returning).

    * new accounts: default_owned_researchables sorted into researched_<kind>
    * grant_all_researchables (editor switch, default off): every catalog key is written into
      this account's researched_item / researched_block / researched_blockSet /
      researched_cosmetic lists, so owning everything is the account's normal,
      persistent state
    * grant_all_items (editor switch, default off): the first time the flag sees an account
      (account.allItemsGranted empty), inv_<accountID> gets every item:
      stackables to all_item_stack_count, one unique instance of everything
      else. It is a one-time grant - using or moving items afterwards behaves
      normally and a relogin does not conjure them back. Clearing items with
      developerResetAccount (or the editor Grant everything button) resets the
      marker so the next login grants them again.

    Returns True when the account document was saved.
    """
    cfg = get_config(store)
    account_id = acc["accountID"]
    changed = False
    if created:
        extra = CAT.classify_researchables(cfg.get("default_owned_researchables") or [])
        for kind, keys in extra.items():
            for key in keys:
                if add_researched(acc, kind, key):
                    changed = True
    if bool(cfg.get("grant_all_researchables", False)):
        if grant_all_researchables(acc):
            changed = True
    if bool(cfg.get("grant_all_items", False)) and not acc.get("allItemsGranted"):
        try:
            stack_count = int(cfg.get("all_item_stack_count") or CAT.DEFAULT_STACK_COUNT)
        except (TypeError, ValueError):
            stack_count = CAT.DEFAULT_STACK_COUNT
        INV.grant_all_items(store, account_id, stack_count=stack_count)
        acc["allItemsGranted"] = D.now_iso()
        changed = True
    if changed:
        save_account(store, acc)
    return changed


def backfill_all_accounts(store) -> int:
    """Runs apply_starting_grants over every existing account (server startup).

    Gives players who were created before a grant-all (or before the catalog
    existed) the same normal ownership as new accounts. Returns the number of
    account documents updated.
    """
    updated = 0
    for acc in store.all(COLL).values():
        if not isinstance(acc, dict) or not acc.get("accountID"):
            continue
        if apply_starting_grants(store, acc, created=False):
            updated += 1
    return updated


def ensure_account(store, account_id: str, display_name: str = "") -> tuple[dict, bool]:
    """Returns (account, created)."""
    acc = get_account(store, account_id)
    if acc is not None:
        # forward-fill fields added by newer kit versions
        changed = False
        base = D.default_account(account_id, display_name)
        for k, v in base.items():
            if k not in acc:
                acc[k] = v
                changed = True
        if changed:
            save_account(store, acc)
        apply_starting_grants(store, acc, created=False)
        return acc, False
    acc = D.default_account(account_id, display_name)
    cfg = get_config(store)
    acc["ownedBundles"] = list(cfg.get("default_owned_bundles") or [])
    acc["ownedResearchables"] = list(cfg.get("default_owned_researchables") or [])
    save_account(store, acc)
    apply_starting_grants(store, acc, created=True)
    return acc, True


def get_config(store) -> dict:
    cfg = store.get("config", "main")
    if not isinstance(cfg, dict):
        return D.default_config()
    base = D.default_config()
    for k, v in base.items():
        cfg.setdefault(k, v)
    return cfg


def save_config(store, cfg: dict) -> None:
    store.put("config", "main", cfg)


def private_servers_for_account(store, account_id: str) -> list:
    out = []
    for key, ps in store.all("private_servers").items():
        accounts = ps.get("accounts") or {}
        if account_id in accounts:
            item = {
                "serverKey": ps.get("serverKey", key),
                "slotID": int(ps.get("slotID", 0)),
                "isAdmin": bool(accounts[account_id].get("isAdmin")),
                "isPendingInvite": bool(accounts[account_id].get("isPendingInvite")),
                "displayName": ps.get("displayName", ""),
                "accounts": accounts,
                "basePlotAssignments": ps.get("basePlotAssignments") or {},
            }
            out.append(item)
    out.sort(key=lambda x: x.get("serverKey", ""))
    return out


def do_login(store, body: dict) -> dict:
    """Handles POST /questLogIntoAccount. Returns the JSON reply."""
    account_id = str(body.get("accountID") or "").strip()
    oculus_name = str(body.get("oculusName") or "").strip()
    app_ver = str(body.get("applicationVersion") or "")
    compat = str(body.get("compatVersion") or "")
    if not account_id:
        store.log("login", "rejected: missing accountID", {"keys": sorted(body.keys())})
        return {"err_type": "INVALID_INPUT", "message": "Missing accountID"}

    if config.ALLOWED_ACCOUNT_IDS and account_id not in config.ALLOWED_ACCOUNT_IDS:
        store.log("login", f"rejected: {account_id} not in ALLOWED_ACCOUNT_IDS")
        return {"err_type": "NO_ACCESS", "message": "This account cannot join right now."}

    if config.ENFORCE_VERSION:
        if config.EXPECTED_APP_VERSION and app_ver and app_ver != config.EXPECTED_APP_VERSION:
            store.log("login", f"rejected: app {app_ver} != {config.EXPECTED_APP_VERSION}", {"accountID": account_id})
            return {"err_type": "INCOMPATIBLE_VERSION", "message": "Outdated Version"}
        if config.EXPECTED_COMPAT_VERSION and compat and compat != config.EXPECTED_COMPAT_VERSION:
            store.log("login", f"rejected: compat {compat} != {config.EXPECTED_COMPAT_VERSION}", {"accountID": account_id})
            return {"err_type": "INCOMPATIBLE_VERSION", "message": "Outdated Version"}

    acc, created = ensure_account(store, account_id, oculus_name)
    if oculus_name and created:
        acc["displayName"] = oculus_name
    acc["lastLoginAt"] = D.now_iso()
    acc["lastClientVersion"] = app_ver
    acc["loginCount"] = int(acc.get("loginCount", 0)) + 1
    if created or not acc.get("loginTime_first"):
        acc["loginTime_first"] = D.now_iso()

    # ban gate: permBan / tempBan block login
    ban = acc.get("banStatus") or D.default_ban_status()
    if ban.get("permBan"):
        store.log("login", f"blocked (permBan): {account_id}", {"reason": ban.get("banReason", "")})
        return {"err_type": "BANNED", "message": ban.get("banReason") or "This account is banned."}

    # fresh game session
    prev_sessions = [s for s in (acc.get("gameSessionHistory") or []) if isinstance(s, str)]
    if config.ROTATE_SESSION_ON_LOGIN or not acc.get("gameSessionID"):
        new_sid = D.new_game_session_id()
        acc["gameSessionID"] = new_sid
        acc["gameSessionExpire"] = D.session_expiry()
        prev_sessions.append(new_sid)
        acc["gameSessionHistory"] = prev_sessions[-8:]

    priv = private_servers_for_account(store, account_id)
    acc["privateServers"] = [p["serverKey"] for p in priv]
    save_account(store, acc)

    cfg = store.get("config", "meta_iaps", []) or []
    pending = store.get("config", "pending_messages", []) or []
    if not isinstance(cfg, list):
        cfg = []
    if not isinstance(pending, list):
        pending = []

    store.log("login", f"{'new' if created else 'returning'} login {acc['displayName']} ({account_id})",
              {"app": app_ver, "compat": compat, "session": acc["gameSessionID"][:8]})
    reply = {
        "account": D.account_for_login(acc, researched_for_login(store, acc)),
        "metaIAPs": cfg,
        "accountID": account_id,
        "serverTime": D.now_iso(),
        "pendingMessages": pending,
        "newGameSession": {
            "gameSessionID": acc["gameSessionID"],
            "expireTimestamp": acc.get("gameSessionExpire") or D.session_expiry(),
        },
        "privateServers": priv,
    }
    # The 0.1.7 client's session sync requires a contentEncryptionKey object
    # wrapping the content key with the RSA public key the client generated for
    # this login (contentKeyPublicKey in the request).
    if body.get("contentKeyPublicKey"):
        try:
            ck = CK.build_content_encryption_key(body)
            if ck:
                reply["contentEncryptionKey"] = ck
        except Exception as exc:
            store.log("login", f"contentKeyPublicKey rejected: {exc}", {"accountID": account_id})
    return reply


def check_session(account: dict, body: dict):
    """Returns an error body when the request's gameSessionID is stale, else None."""
    sid = str(body.get("gameSessionID") or "")
    if not sid:
        return None  # older callers / boot-time lambdas may omit it
    cur = str(account.get("gameSessionID") or "")
    hist = [s for s in (account.get("gameSessionHistory") or []) if isinstance(s, str)]
    # The client retries automatically after refreshGameSessionID when it sees
    # INVALID_GAME_SESSION / EXPIRED_GAME_SESSION.
    if sid == cur:
        return None
    if sid in hist:
        return None
    acc_id = account.get("accountID", "")
    if not cur:
        return {"err_type": "NO_GAME_SESSION", "message": "No game session", "accountID": acc_id}
    return {"err_type": "INVALID_GAME_SESSION", "message": "Invalid game session", "accountID": acc_id,
            "gameSessionID": cur}


def rotate_session(store, account: dict, prev: str) -> dict:
    new_sid = D.new_game_session_id()
    acc = account
    acc["gameSessionID"] = new_sid
    acc["gameSessionExpire"] = D.session_expiry()
    hist = [s for s in (acc.get("gameSessionHistory") or []) if isinstance(s, str)]
    if prev:
        hist.append(prev)
    hist.append(new_sid)
    acc["gameSessionHistory"] = hist[-8:]
    save_account(store, acc)
    return {
        "gameSessionID": new_sid,
        "expireTimestamp": acc["gameSessionExpire"],
        "prevGameSessionID": prev,
    }


def delete_account(store, account_id: str) -> None:
    """Removes an account and everything keyed to it (editor Delete button)."""
    store.delete(COLL, account_id)
    prefix = account_id + "|"
    for coll in ("containers", "bases"):
        for doc_id in list(store.ids(coll)):
            if doc_id.startswith(prefix):
                store.delete(coll, doc_id)
    store.delete("player_statuses", account_id)
    for key, ps in list(store.all("private_servers").items()):
        accounts = ps.get("accounts") or {}
        if account_id in accounts:
            del accounts[account_id]
            store.put("private_servers", key, ps)


def add_currency(account: dict, currency_type: str, amount: int) -> int:
    """Adds amount (may be negative, clamped at 0). Returns the new balance."""
    cur = account.setdefault("currencies", {})
    new_val = max(0, int(cur.get(currency_type, 0)) + int(amount))
    cur[currency_type] = new_val
    return new_val


def get_currency(account: dict, currency_type: str) -> int:
    return int((account.get("currencies") or {}).get(currency_type, 0))
