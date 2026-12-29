"""Account lambdas (g3_* names without the prefix)."""
from datetime import timedelta

from services import accounts as A
from services import defaults as D


def _ban_fields(acc: dict) -> dict:
    ban = acc.get("banStatus") or D.default_ban_status()
    out = D.default_ban_status()
    out.update(ban)
    return out


def fetch_account_ban_status(store, acc, body):
    return _ban_fields(acc)


def put_active_cosmetics(store, acc, body):
    cosmetics = body.get("activeCosmetics")
    if isinstance(cosmetics, list):
        acc["appearance_activeCosmetics"] = [str(c) for c in cosmetics if isinstance(c, str)]
        A.save_account(store, acc)
    return {}


def fetch_account_datas(store, acc, body):
    """Map accountID -> requested profile fields (used for name tags/cosmetics)."""
    ids = body.get("targetAccountIDs") or []
    props = [str(p) for p in (body.get("targetAccountProperties") or [])]
    if not ids and isinstance(body.get("targetAccountID"), str):
        ids = [body["targetAccountID"]]
    out = {}
    for aid in ids:
        target = A.get_account(store, str(aid))
        if not target:
            continue
        row = {}
        if not props or "displayName" in props or "appearance_activeCosmetics" in props:
            row["displayName"] = target.get("displayName", "")
            row["appearance_activeCosmetics"] = list(target.get("appearance_activeCosmetics") or [])
        for p in props:
            if p not in row and p in target:
                row[p] = target[p]
        out[str(aid)] = row
    return out


def convert_currency(store, acc, body):
    in_type = str(body.get("inputCurrencyType") or "")
    out_type = str(body.get("outputCurrencyType") or "")
    try:
        in_amt = int(body.get("inputAmount") or 0)
        out_amt = int(body.get("outputAmount") or 0)
    except (TypeError, ValueError):
        return {"err_type": "INVALID_FORMAT", "message": "Invalid format"}
    if not in_type or not out_type or in_amt <= 0 or out_amt <= 0:
        return {"err_type": "INVALID_FORMAT", "message": "Invalid format"}
    if A.get_currency(acc, in_type) < in_amt:
        return {"err_type": "INSUFFICIENT_CURRENCY", "message": "Not enough currency"}
    A.add_currency(acc, in_type, -in_amt)
    A.add_currency(acc, out_type, out_amt)
    A.save_account(store, acc)
    return {
        "inputCurrencyType": in_type,
        "inputAmount": in_amt,
        "outputCurrencyType": out_type,
        "outputAmount": out_amt,
        "isAtCurrencyLimit": False,
    }


def quest_purchase_currency(store, acc, body):
    sku = str(body.get("sku") or body.get("currencySKU") or "")
    cfg = A.get_config(store)
    entry = (cfg.get("store_purchase_skus") or {}).get(sku)
    if not entry:
        return {"err_type": "INVALID_INPUT", "message": "Unknown currency SKU", "currencyAmount": 0, "currencyType": ""}
    ctype = str(entry.get("currencyType") or "coins")
    amount = int(entry.get("currencyAmount") or 0)
    # Real purchases go through Meta IAPs; this is the server-side grant path
    # for hosts that want the in-game store buttons to work without Meta.
    A.add_currency(acc, ctype, amount)
    A.save_account(store, acc)
    store.log("purchase", f"{acc['displayName']} bought currency SKU {sku}", {"accountID": acc["accountID"], "amount": amount})
    return {"currencyAmount": amount, "currencyType": ctype, "sku": sku}


def quest_purchase_bundle(store, acc, body):
    sku = str(body.get("bundleSKU") or body.get("sku") or "")
    bundle = store.get("bundles", sku)
    if not isinstance(bundle, dict):
        return {"err_type": "INVALID_INPUT", "message": "Unknown bundle", "currencyAmount": 0, "currencyType": ""}
    ctype = str(bundle.get("currencyType") or "coins")
    amount = int(bundle.get("currencyAmount") or 0)
    if amount:
        A.add_currency(acc, ctype, amount)
    res = bundle.get("researchables") or {}
    if isinstance(res, dict):
        # Bundle researchables are keyed by kind: {"item": [keys], "block": [...],
        # "blockSet": [...], "cosmetic": [...]} ($Cl.$cGB / $Cl.$CGB). Unknown
        # dict keys (custom/test bundles) are only recorded in the legacy list.
        for rkey, listed in res.items():
            if rkey in D.RESEARCH_KINDS:
                for key in (listed if isinstance(listed, list) else []):
                    A.add_researchable(acc, str(key), rkey)
            else:
                A.add_researchable(acc, str(rkey))
    if sku and sku not in acc.setdefault("ownedBundles", []):
        acc["ownedBundles"].append(sku)
    A.save_account(store, acc)
    return {
        "currencyAmount": amount,
        "currencyType": ctype,
        "newResearchables": res if isinstance(res, dict) else {},
    }


def developer_reset_account(store, acc, body):
    target_id = str(body.get("accountID") or acc["accountID"])
    target = A.get_account(store, target_id)
    if not target:
        return {"err_type": "NO_ACCOUNT_LOADED", "message": "No account loaded"}
    flags = {k: bool(body.get(k)) for k in ("shouldDeleteBases", "shouldDeleteItems", "shouldDeletePrivateServers", "shouldDeleteProgress")}
    if flags["shouldDeleteBases"]:
        target["bases"] = []
        target["primaryBaseID"] = ""
        for doc_id in list(store.ids("bases")):
            if doc_id.startswith(target_id + "|"):
                store.delete("bases", doc_id)
    if flags["shouldDeleteItems"]:
        target["appearance_activeCosmetics"] = []
        # with config grant_all_items on, the next login grants every item again
        target["allItemsGranted"] = ""
        for doc_id in list(store.ids("containers")):
            if doc_id.startswith(target_id + "|"):
                store.delete("containers", doc_id)
    if flags["shouldDeletePrivateServers"]:
        target["privateServers"] = []
        for key, ps in list(store.all("private_servers").items()):
            if target_id in (ps.get("accounts") or {}):
                del ps["accounts"][target_id]
                store.put("private_servers", key, ps)
    if flags["shouldDeleteProgress"]:
        target["achievements"] = {}
        target["ownedResearchables"] = []
        for kind in D.RESEARCH_KINDS:
            target[f"researched_{kind}"] = []
        target["research"] = {}
        target["lootPools"] = {}
        target["redeemedGlobalRotationRewards"] = {}
        target["currencies"] = {"coins": 0, "research_main": 0}
    target["banStatus"] = D.default_ban_status()
    A.save_account(store, target)
    store.log("account", f"developerResetAccount on {target_id}", flags)
    return {"account": D.account_for_login(target, A.researched_for_login(store, target))}


def redeem_grind_currency(store, acc, body):
    ctype = str(body.get("currencyType") or "coins")
    try:
        ideal = int(body.get("idealAmount") or 0)
    except (TypeError, ValueError):
        ideal = 0
    cfg = A.get_config(store)
    try:
        mult = float(cfg.get("grind_multiplier", 1.0))
    except (TypeError, ValueError):
        mult = 1.0
    amount = max(0, int(round(ideal * mult)))
    # one grind redeem per 5 minutes (same cadence as the live game's daily-style grind)
    last = D.parse_dt(acc.get("grindLastRedeem"))
    now = D.now_utc()
    if last and (now - last).total_seconds() < 300:
        amount = 0
    if amount > 0:
        acc["grindLastRedeem"] = D.iso(now)
        A.add_currency(acc, ctype, amount)
        A.save_account(store, acc)
    return {
        "currencyAmount": amount,
        "currencyType": ctype,
        "isAtCurrencyLimit": False,
        "nextResetTime": D.iso(now + timedelta(seconds=300)),
    }


def fetch_achievement_progress(store, acc, body):
    return acc.get("achievements") or {}


def progress_achievement(store, acc, body):
    ach_id = str(body.get("achievementID") or "")
    if not ach_id:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    pdata = body.get("progressData")
    row = acc.setdefault("achievements", {}).setdefault(ach_id, {"progress": 0, "redeemedRewards": [], "uniqueProgressIDs": []})
    try:
        row["progress"] = max(int(row.get("progress", 0)), int(pdata.get("progress", 0) if isinstance(pdata, dict) else pdata or 0))
    except (TypeError, ValueError):
        pass
    if isinstance(pdata, dict):
        upid = pdata.get("uniqueProgressID")
        if isinstance(upid, str) and upid and upid not in row.setdefault("uniqueProgressIDs", []):
            row["uniqueProgressIDs"].append(upid)
    A.save_account(store, acc)
    return {"progress": row, "achievements": acc.get("achievements", {})}


def redeem_achievement(store, acc, body):
    ach_id = str(body.get("achievementID") or "")
    try:
        threshold = int(body.get("threshold") or 0)
    except (TypeError, ValueError):
        threshold = 0
    row = acc.setdefault("achievements", {}).setdefault(
        ach_id, {"progress": 0, "redeemedRewards": [], "uniqueProgressIDs": []}
    )
    if ach_id and threshold not in row.setdefault("redeemedRewards", []):
        row["redeemedRewards"].append(threshold)
        A.save_account(store, acc)
    return {"currencyAmount": 0, "currencyType": "", "isAtCurrencyLimit": False, "items": []}


def report_account(store, acc, body):
    target = str(body.get("targetAccountID") or "")
    reason = str(body.get("reason") or "")
    store.put("reports", D.new_id(8), {
        "ts": D.now_iso(), "reporter": acc["accountID"], "reporterName": acc.get("displayName", ""),
        "targetAccountID": target, "reason": reason,
    })
    store.log("report", f"{acc.get('displayName')} reported {target}", {"reason": reason})
    return {}
