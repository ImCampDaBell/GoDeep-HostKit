"""World / session / misc lambdas."""
from services import accounts as A
from services import defaults as D

ROTATION_KEYS = ("dailyRewards", "dailyChallenges", "mapReset")


def fetch_global(store, acc, body):
    key = str(body.get("globalKey") or "")
    stored = store.get("globals", key)
    if stored is None:
        defaults = D.default_globals()
        if key in defaults:
            return defaults[key]
        return ""
    return stored


def fetch_bundle(store, acc, body):
    sku = str(body.get("bundleSKU") or "")
    bundle = store.get("bundles", sku)
    if not isinstance(bundle, dict):
        return {"err_type": "INVALID_FORMAT", "message": "Invalid bundle data"}
    out = D.default_bundle(sku)
    out.update(bundle)
    out["bundleSKU"] = sku
    return out


def fetch_is_alpha_open(store, acc, body):
    # Root boolean: ClosedAlphaManager reads the whole reply as a bool.
    return True


def refresh_game_session_id(store, acc, body):
    prev = str(body.get("prevGameSessionID") or body.get("gameSessionID") or "")
    new_sid = D.new_game_session_id()
    acc["gameSessionID"] = new_sid
    acc["gameSessionExpire"] = D.session_expiry()
    hist = [s for s in (acc.get("gameSessionHistory") or []) if isinstance(s, str)]
    if prev:
        hist.append(prev)
    hist.append(new_sid)
    acc["gameSessionHistory"] = hist[-8:]
    A.save_account(store, acc)
    return {
        "gameSessionID": new_sid,
        "expireTimestamp": acc["gameSessionExpire"],
        "prevGameSessionID": prev,
    }


def fetch_global_rotation(store, acc, body):
    """No timed global rotations are configured by default; report that cleanly."""
    key = str(body.get("rotationKey") or "")
    rot = store.get("rotations", key)
    if isinstance(rot, dict):
        return rot
    return {"err_type": "NO_ACTIVE_ROTATION", "message": "No active rotation for " + (key or "?")}


def redeem_global_rotation_reward(store, acc, body):
    return {"err_type": "INVALID_INPUT", "message": "No active rotation"}


def put_player_status(store, acc, body):
    status = {
        "accountID": acc["accountID"],
        "isClear": bool(body.get("isClear", False)),
        "photonRoomName": str(body.get("photonRoomName") or ""),
        "privateServerKey": str(body.get("privateServerKey") or ""),
        "type": body.get("type", 0),
        "updatedAt": D.now_iso(),
    }
    store.put("player_statuses", acc["accountID"], status)
    return {}


def fetch_account_player_statuses(store, acc, body):
    ids = body.get("targetAccountIDs") or []
    if not ids and body.get("targetAccountID"):
        ids = [body["targetAccountID"]]
    out = {}
    for aid in ids:
        st = store.get("player_statuses", str(aid))
        if isinstance(st, dict):
            out[str(aid)] = st
    return out


def purchase_researchable(store, acc, body):
    tree = str(body.get("treeKey") or "")
    key = str(body.get("researchableKey") or "")
    if not tree or not key:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    # The request only carries treeKey + researchableKey; the catalog tells which
    # researched_<kind> list the key belongs to (item / block / blockSet / cosmetic).
    A.add_researchable(acc, key)
    acc.setdefault("research", {}).setdefault(tree, [])
    if key not in acc["research"][tree]:
        acc["research"][tree].append(key)
    A.save_account(store, acc)
    return {"treeKey": tree, "researchableKey": key, "success": True}


def voice_patrol_on_moderation_action(store, acc, body):
    store.put("moderation", D.new_id(8), {
        "ts": D.now_iso(), "accountID": acc["accountID"], "body": body,
    })
    return {"banStatus": acc.get("banStatus") or D.default_ban_status()}
