"""Web editor API (served at /editor). One role: the host.

Sign-in is any name + EDITOR_PASSWORD from server/.env. The session cookie is
HMAC-signed with EDITOR_SECRET (also from .env). Everything in here is plain
JSON; the page is server/static/editor_ui.html.
"""
import base64
import hashlib
import hmac
import json
import time

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

import config
from services import accounts as A
from services import catalog as CAT
from services import defaults as D
from services import inventory as INV

router = APIRouter(prefix="/editor")

COOKIE = "godeep_editor"


# ---- session helpers -----------------------------------------------------------
def _secret() -> bytes:
    return (config.EDITOR_SECRET or "godeep-dev-secret").encode()


def _sign(payload: str) -> str:
    mac = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{mac}"


def make_cookie(name: str) -> str:
    exp = int(time.time()) + config.EDITOR_SESSION_DAYS * 86400
    raw = base64.urlsafe_b64encode(json.dumps({"n": name, "e": exp}).encode()).decode().rstrip("=")
    return _sign(raw)


def read_cookie(token: str):
    if not token or "." not in token:
        return None
    payload, mac = token.rsplit(".", 1)
    want = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(mac, want):
        return None
    try:
        pad = "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload + pad))
    except Exception:
        return None
    if int(data.get("e", 0)) < time.time():
        return None
    return data


def current_user(request: Request):
    return read_cookie(request.cookies.get(COOKIE, ""))


def _need(request: Request):
    user = current_user(request)
    if not user:
        return None, JSONResponse({"ok": False, "error": "not signed in"}, status_code=401)
    return user, None


# ---- auth ------------------------------------------------------------------------
@router.post("/login")
async def login(request: Request):
    body = await request.json()
    name = str(body.get("name") or "").strip() or "host"
    password = str(body.get("password") or "")
    if not config.EDITOR_PASSWORD or password != config.EDITOR_PASSWORD:
        # small delay makes guessing uninteresting
        time.sleep(0.4)
        return JSONResponse({"ok": False, "error": "wrong password"}, status_code=403)
    resp = JSONResponse({"ok": True, "name": name})
    resp.set_cookie(COOKIE, make_cookie(name), httponly=True, samesite="lax", max_age=config.EDITOR_SESSION_DAYS * 86400)
    request.app.state.store.log("editor", f"editor sign-in by {name}")
    return resp


@router.post("/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@router.get("/api/me")
async def me(request: Request):
    user, err = _need(request)
    if err:
        return err
    return {"name": user.get("n", "host"), "tier": "owner"}


# ---- overview -----------------------------------------------------------------------
@router.get("/api/overview")
async def overview(request: Request):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    accs = store.all("accounts")
    online = 0
    now = time.time()
    for a in accs.values():
        if a.get("lastLoginAt"):
            dt = D.parse_dt(a.get("lastLoginAt"))
            if dt and now - dt.timestamp() < 600:
                online += 1
    return {
        "ok": True,
        "service": "godeep-hostkit",
        "version": "0.1.7",
        "accounts": len(accs),
        "online_recent": online,
        "containers": store.count("containers"),
        "bases": store.count("bases"),
        "bundles": len(store.all("bundles")),
        "private_servers": len(store.all("private_servers")),
        "globals": store.all("globals"),
        "public_base_url": config.PUBLIC_BASE_URL,
        "port": config.PORT,
        "enforce_version": config.ENFORCE_VERSION,
        "data_path": config.DB_PATH,
    }


# ---- players ------------------------------------------------------------------------------
def _account_summary(a: dict) -> dict:
    return {
        "accountID": a.get("accountID", ""),
        "displayName": a.get("displayName", ""),
        "roleKeys": a.get("roleKeys") or [],
        "currencies": a.get("currencies") or {},
        "ownedBundles": a.get("ownedBundles") or [],
        "bases": a.get("bases") or [],
        "banStatus": a.get("banStatus") or D.default_ban_status(),
        "loginCount": a.get("loginCount", 0),
        "lastLoginAt": a.get("lastLoginAt", ""),
        "lastClientVersion": a.get("lastClientVersion", ""),
        "createdAt": a.get("createdAt", ""),
    }


@router.get("/api/players")
async def players(request: Request, q: str = "", limit: int = 200):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    ql = q.strip().lower()
    out = []
    for aid, a in store.all("accounts").items():
        if ql and ql not in aid.lower() and ql not in str(a.get("displayName", "")).lower():
            continue
        out.append(_account_summary(a))
    out.sort(key=lambda x: str(x.get("lastLoginAt", "")), reverse=True)
    return {"ok": True, "players": out[: max(1, min(int(limit), 1000))], "total": len(out)}


def _player_doc(store, account_id: str):
    a = A.get_account(store, account_id)
    if not a:
        return None
    conts = {}
    prefix = account_id + "|"
    for doc_id, doc in store.all("containers").items():
        if doc_id.startswith(prefix):
            cid = doc_id[len(prefix):]
            conts[cid] = {"raw": doc, "items": INV.container_list(doc)}
    bases = {}
    for doc_id, doc in store.all("bases").items():
        if doc_id.startswith(prefix):
            bases[doc_id[len(prefix):]] = doc
    out = dict(a)
    out["_containers"] = conts
    out["_bases"] = bases
    return out


@router.get("/api/player/{account_id}")
async def player_get(request: Request, account_id: str):
    user, err = _need(request)
    if err:
        return err
    doc = _player_doc(request.app.state.store, account_id)
    if doc is None:
        return JSONResponse({"ok": False, "error": "no such player"}, status_code=404)
    return {"ok": True, "player": doc, "config": A.get_config(request.app.state.store)}


EDITABLE_PLAYER_FIELDS = (
    "displayName", "primaryBaseID", "dataSegment", "roleKeys", "ownedBundles",
    "ownedResearchables", "researched_item", "researched_block", "researched_blockSet",
    "researched_cosmetic", "appearance_activeCosmetics", "bases", "currencies",
    "currencyIsAtLimits", "banStatus", "freeKitResetTimestamp",
)


@router.put("/api/player/{account_id}")
async def player_put(request: Request, account_id: str):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    a = A.get_account(store, account_id)
    if not a:
        return JSONResponse({"ok": False, "error": "no such player"}, status_code=404)
    body = await request.json()
    for k in EDITABLE_PLAYER_FIELDS:
        if k in body:
            a[k] = body[k]
    # normalize a few shapes so a typo in the editor can't brick a login
    if not isinstance(a.get("roleKeys"), list):
        a["roleKeys"] = []
    if not isinstance(a.get("ownedBundles"), list):
        a["ownedBundles"] = []
    for kind in D.RESEARCH_KINDS:
        field = f"researched_{kind}"
        if field in body:
            vals = body.get(field)
            a[field] = [str(v).strip() for v in vals if isinstance(v, str) and v.strip()] if isinstance(vals, list) else []
    if not isinstance(a.get("appearance_activeCosmetics"), list):
        a["appearance_activeCosmetics"] = []
    if not isinstance(a.get("bases"), list):
        a["bases"] = []
    if not isinstance(a.get("currencies"), dict):
        a["currencies"] = {}
    ban = a.get("banStatus") if isinstance(a.get("banStatus"), dict) else {}
    base_ban = D.default_ban_status()
    base_ban.update(ban)
    a["banStatus"] = base_ban
    A.save_account(store, a)
    store.log("editor", f"updated player {account_id}", {"fields": [k for k in EDITABLE_PLAYER_FIELDS if k in body]})
    return {"ok": True, "player": _player_doc(store, account_id)}


@router.post("/api/player/{account_id}/grant")
async def player_grant(request: Request, account_id: str):
    """Adds an item to the player's inventory container inv_<accountID>."""
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    a = A.get_account(store, account_id)
    if not a:
        return JSONResponse({"ok": False, "error": "no such player"}, status_code=404)
    body = await request.json()
    key = str(body.get("itemKey") or "").strip()
    try:
        count = max(1, int(body.get("count") or 1))
    except (TypeError, ValueError):
        count = 1
    if not key:
        return JSONResponse({"ok": False, "error": "itemKey required"}, status_code=400)
    cid = str(body.get("containerID") or ("inv_" + account_id))
    cont = INV.get_container(store, account_id, cid)
    it = {"itemKey": key, "count": count, "uniqueID": str(body.get("uniqueID") or "")}
    if body.get("unique"):
        it["uniqueID"] = D.new_unique_id()
    INV.container_add(cont, it)
    INV.save_container(store, account_id, cid, cont)
    store.log("editor", f"granted {key} x{count} to {account_id} ({cid})")
    return {"ok": True, "containerID": cid, "items": INV.container_list(cont)}


@router.post("/api/player/{account_id}/grant_all")
async def player_grant_all(request: Request, account_id: str):
    """Gives the player everything in services/catalog.py.

    Optional JSON body: {"items": true, "research": true, "stack_count": 64}.
    research writes every item/block/blockSet/cosmetic key (plus outfit group
    keys) into the account's researched_<kind> lists, so it sticks even when
    config grant_all_researchables is later switched off. items fills
    inv_<accountID>: stackables to stack_count, one unique instance of every
    other item (existing unique instances are left alone).
    """
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    a = A.get_account(store, account_id)
    if not a:
        return JSONResponse({"ok": False, "error": "no such player"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    do_items = bool(body.get("items", True))
    do_research = bool(body.get("research", True))
    try:
        stack_count = max(1, int(body.get("stack_count") or CAT.DEFAULT_STACK_COUNT))
    except (TypeError, ValueError):
        stack_count = CAT.DEFAULT_STACK_COUNT
    full = CAT.all_researchable_keys()
    research_added = 0
    if do_research:
        for kind, keys in full.items():
            for key in keys:
                if A.add_researched(a, kind, key):
                    research_added += 1
        A.save_account(store, a)
    items_added = []
    if do_items:
        _, items_added = INV.grant_all_items(store, account_id, stack_count=stack_count)
        # counts as this account's one-time grant_all_items grant (no relogin refill)
        a["allItemsGranted"] = D.now_iso()
        A.save_account(store, a)
    store.log("editor", f"granted everything to {account_id}", {"research_added": research_added, "items_added": len(items_added)})
    return {
        "ok": True,
        "research_added": research_added,
        "items_added": len(items_added),
        "research_total": {k: len(v) for k, v in full.items()},
        "player": _player_doc(store, account_id),
    }


@router.post("/api/player/{account_id}/container")
async def player_container_put(request: Request, account_id: str):
    """Replace a container's raw document (advanced / import)."""
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    body = await request.json()
    cid = str(body.get("containerID") or "").strip()
    raw = body.get("raw")
    if not cid or not isinstance(raw, dict):
        return JSONResponse({"ok": False, "error": "containerID and raw object required"}, status_code=400)
    INV.save_container(store, account_id, cid, raw)
    return {"ok": True, "items": INV.container_list(raw)}


@router.delete("/api/player/{account_id}")
async def player_delete(request: Request, account_id: str):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    A.delete_account(store, account_id)
    store.log("editor", f"deleted player {account_id}")
    return {"ok": True}


@router.post("/api/player/{account_id}/ban")
async def player_ban(request: Request, account_id: str):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    a = A.get_account(store, account_id)
    if not a:
        return JSONResponse({"ok": False, "error": "no such player"}, status_code=404)
    body = await request.json()
    ban = D.default_ban_status()
    ban["type"] = str(body.get("type") or "none")
    ban["mute"] = bool(body.get("mute", False))
    ban["tempBan"] = bool(body.get("tempBan", False))
    ban["permBan"] = bool(body.get("permBan", False))
    ban["banReason"] = str(body.get("banReason") or "")
    ban["warnReason"] = str(body.get("warnReason") or "")
    try:
        ban["remainingBanDuration"] = int(body.get("remainingBanDuration") or 0)
    except (TypeError, ValueError):
        ban["remainingBanDuration"] = 0
    a["banStatus"] = ban
    A.save_account(store, a)
    store.log("editor", f"ban status of {account_id} -> {ban['type']}")
    return {"ok": True, "banStatus": ban}


# ---- globals / bundles / config ---------------------------------------------------------------
@router.get("/api/globals")
async def globals_get(request: Request):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    out = D.default_globals()
    out.update(store.all("globals"))
    return {"ok": True, "globals": out, "defaults": D.default_globals()}


@router.put("/api/globals")
async def globals_put(request: Request):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    body = await request.json()
    values = body.get("globals") if isinstance(body.get("globals"), dict) else body
    defaults = D.default_globals()
    for k, v in values.items():
        if k in defaults or body.get("allow_new"):
            store.put("globals", str(k), v)
    store.log("editor", "updated globals", {"keys": sorted(values.keys())})
    out = defaults
    out.update(store.all("globals"))
    return {"ok": True, "globals": out}


@router.get("/api/bundles")
async def bundles_get(request: Request):
    user, err = _need(request)
    if err:
        return err
    return {"ok": True, "bundles": request.app.state.store.all("bundles")}


@router.put("/api/bundles/{sku}")
async def bundle_put(request: Request, sku: str):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    body = await request.json()
    doc = D.default_bundle(sku)
    doc.update(body if isinstance(body, dict) else {})
    doc["bundleSKU"] = sku
    try:
        doc["centCost"] = int(doc.get("centCost") or 0)
        doc["currencyAmount"] = int(doc.get("currencyAmount") or 0)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "centCost/currencyAmount must be numbers"}, status_code=400)
    if not isinstance(doc.get("researchables"), dict):
        doc["researchables"] = {}
    store.put("bundles", sku, doc)
    store.log("editor", f"saved bundle {sku}")
    return {"ok": True, "bundle": doc}


@router.delete("/api/bundles/{sku}")
async def bundle_delete(request: Request, sku: str):
    user, err = _need(request)
    if err:
        return err
    request.app.state.store.delete("bundles", sku)
    return {"ok": True}


@router.get("/api/config")
async def config_get(request: Request):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    cfg = A.get_config(store)
    cfg["meta_iaps"] = store.get("config", "meta_iaps", []) or []
    cfg["pending_messages"] = store.get("config", "pending_messages", []) or []
    catalog = {
        "items": len(CAT.ITEMS),
        "blocks": len(CAT.BLOCKS),
        "block_sets": len(CAT.BLOCK_SETS),
        "cosmetics": len(CAT.COSMETICS),
        "cosmetic_groups": list(CAT.COSMETIC_GROUP_KEYS),
        "researchable_total": sum(len(v) for v in CAT.all_researchable_keys().values()),
    }
    return {"ok": True, "config": cfg, "catalog": catalog}


@router.put("/api/config")
async def config_put(request: Request):
    user, err = _need(request)
    if err:
        return err
    store = request.app.state.store
    body = await request.json()
    cfg = A.get_config(store)
    for k in ("store_purchase_skus", "grind_multiplier", "default_owned_researchables", "default_owned_bundles", "free_kit_items",
              "grant_all_researchables", "grant_all_items", "all_item_stack_count"):
        if k in body:
            cfg[k] = body[k]
    if not isinstance(cfg.get("store_purchase_skus"), dict):
        cfg["store_purchase_skus"] = {}
    if not isinstance(cfg.get("free_kit_items"), list):
        cfg["free_kit_items"] = []
    try:
        cfg["grind_multiplier"] = float(cfg.get("grind_multiplier") or 1.0)
    except (TypeError, ValueError):
        cfg["grind_multiplier"] = 1.0
    cfg["grant_all_researchables"] = bool(cfg.get("grant_all_researchables", True))
    cfg["grant_all_items"] = bool(cfg.get("grant_all_items", True))
    try:
        cfg["all_item_stack_count"] = max(1, int(cfg.get("all_item_stack_count") or CAT.DEFAULT_STACK_COUNT))
    except (TypeError, ValueError):
        cfg["all_item_stack_count"] = CAT.DEFAULT_STACK_COUNT
    A.save_config(store, cfg)
    if "meta_iaps" in body and isinstance(body["meta_iaps"], list):
        store.put("config", "meta_iaps", body["meta_iaps"])
    if "pending_messages" in body and isinstance(body["pending_messages"], list):
        store.put("config", "pending_messages", [str(x) for x in body["pending_messages"]])
    store.log("editor", "updated server config")
    return {"ok": True}


# ---- private servers / reports / logs -----------------------------------------------------------
@router.get("/api/private_servers")
async def private_servers(request: Request):
    user, err = _need(request)
    if err:
        return err
    return {"ok": True, "private_servers": request.app.state.store.all("private_servers")}


@router.delete("/api/private_servers/{key}")
async def private_server_delete(request: Request, key: str):
    user, err = _need(request)
    if err:
        return err
    request.app.state.store.delete("private_servers", key)
    return {"ok": True}


@router.get("/api/reports")
async def reports(request: Request):
    user, err = _need(request)
    if err:
        return err
    return {"ok": True, "reports": request.app.state.store.all("reports")}


@router.get("/api/logs")
async def logs(request: Request, limit: int = 200, category: str = ""):
    user, err = _need(request)
    if err:
        return err
    return {"ok": True, "logs": request.app.state.store.logs(limit=max(1, min(int(limit), 2000)), category=category)}
