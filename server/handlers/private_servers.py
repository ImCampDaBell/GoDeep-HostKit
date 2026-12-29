"""Private server lambdas (best-effort CRUD matching PrivateServerData JSON).

The stock client validates PrivateServerData strictly (PrivateServerData.$Mrb):
serverKey must be a UUID, slotID a small int, displayName non-empty, accounts a
map accountID -> {isAdmin, isPendingInvite}, basePlotAssignments a map slot ->
{accountID, baseID} (or list). Everything here emits that shape.
"""
import re
import uuid

from services import accounts as A
from services import defaults as D

COLL = "private_servers"
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MAX_SLOTS = 32


def _valid_server_key(key) -> bool:
    return isinstance(key, str) and bool(UUID_RE.match(key))


def _shape(ps: dict, viewer_id: str) -> dict:
    accounts = ps.get("accounts") or {}
    me = accounts.get(viewer_id) or {}
    return {
        "serverKey": ps.get("serverKey"),
        "slotID": int(ps.get("slotID") or 0),
        "isAdmin": bool(me.get("isAdmin")),
        "isPendingInvite": bool(me.get("isPendingInvite")),
        "displayName": ps.get("displayName") or "Private Server",
        "accounts": accounts,
        "basePlotAssignments": ps.get("basePlotAssignments") or {},
    }


def _list_for(store, account_id: str) -> list:
    out = []
    for key, ps in store.all(COLL).items():
        if account_id in (ps.get("accounts") or {}):
            out.append(_shape(ps, account_id))
    out.sort(key=lambda x: (int(x.get("slotID") or 0), str(x.get("serverKey"))))
    return out


def _ok(store, acc, extra=None):
    out = {"privateServers": _list_for(store, acc["accountID"]), "success": True}
    if extra:
        out.update(extra)
    return out


def fetch_account_private_server_list(store, acc, body):
    return {"privateServers": _list_for(store, acc["accountID"])}


def create_private_server(store, acc, body):
    name = str(body.get("displayName") or body.get("serverName") or "").strip() or f"{acc.get('displayName', 'Player')}'s Server"
    used = {int(ps.get("slotID") or 0) for ps in store.all(COLL).values() if ps.get("ownerAccountID") == acc["accountID"]}
    slot = 0
    while slot in used and slot < MAX_SLOTS:
        slot += 1
    key = str(uuid.uuid4())
    ps = {
        "serverKey": key,
        "slotID": slot,
        "displayName": name[:40],
        "ownerAccountID": acc["accountID"],
        "accounts": {acc["accountID"]: {"isAdmin": True, "isPendingInvite": False}},
        "basePlotAssignments": {"0": {"accountID": acc["accountID"], "baseID": acc.get("primaryBaseID") or "base_0"}},
        "createdAt": D.now_iso(),
    }
    store.put(COLL, key, ps)
    store.log("private", f"{acc.get('displayName')} created private server {name}", {"serverKey": key})
    return _ok(store, acc, {"serverKey": key})


def _load(store, body):
    key = str(body.get("serverKey") or body.get("privateServerKey") or "")
    ps = store.get(COLL, key)
    return key, ps if isinstance(ps, dict) else None


def _is_admin(ps, account_id):
    return bool(((ps.get("accounts") or {}).get(account_id) or {}).get("isAdmin"))


def delete_private_server(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    if not _is_admin(ps, acc["accountID"]):
        return {"err_type": "NO_ACCESS", "message": "Not a server admin"}
    store.delete(COLL, key)
    return _ok(store, acc)


def edit_private_server_properties(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    if not _is_admin(ps, acc["accountID"]):
        return {"err_type": "NO_ACCESS", "message": "Not a server admin"}
    if isinstance(body.get("displayName"), str) and body["displayName"].strip():
        ps["displayName"] = body["displayName"].strip()[:40]
    store.put(COLL, key, ps)
    return _ok(store, acc)


def invite_to_private_server(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    if not _is_admin(ps, acc["accountID"]):
        return {"err_type": "NO_ACCESS", "message": "Not a server admin"}
    target = str(body.get("targetAccountID") or body.get("accountID") or "")
    if not target:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    accounts = ps.setdefault("accounts", {})
    entry = accounts.setdefault(target, {"isAdmin": False, "isPendingInvite": True})
    if target != acc["accountID"]:
        entry["isPendingInvite"] = True
    store.put(COLL, key, ps)
    return _ok(store, acc)


def accept_private_server_invite(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    entry = (ps.get("accounts") or {}).get(acc["accountID"])
    if not entry:
        return {"err_type": "NO_ACCESS", "message": "No invite"}
    entry["isPendingInvite"] = False
    store.put(COLL, key, ps)
    return _ok(store, acc)


def leave_private_server(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    accounts = ps.setdefault("accounts", {})
    accounts.pop(acc["accountID"], None)
    # remove plot assignments owned by the leaving account
    for skey, plot in list((ps.get("basePlotAssignments") or {}).items()):
        if isinstance(plot, dict) and plot.get("accountID") == acc["accountID"]:
            del ps["basePlotAssignments"][skey]
    if not accounts:
        store.delete(COLL, key)
    else:
        store.put(COLL, key, ps)
    return _ok(store, acc)


def remove_from_private_server(store, acc, body):
    key, ps = _load(store, body)
    if not ps:
        return {"err_type": "INVALID_INPUT", "message": "Unknown private server"}
    if not _is_admin(ps, acc["accountID"]):
        return {"err_type": "NO_ACCESS", "message": "Not a server admin"}
    target = str(body.get("targetAccountID") or body.get("accountID") or "")
    if target and target != acc["accountID"]:
        (ps.get("accounts") or {}).pop(target, None)
        for skey, plot in list((ps.get("basePlotAssignments") or {}).items()):
            if isinstance(plot, dict) and plot.get("accountID") == target:
                del ps["basePlotAssignments"][skey]
        store.put(COLL, key, ps)
    return _ok(store, acc)


def fetch_server_bases(store, acc, body):
    """Bases (plots) that live in a private server: return stored base docs."""
    key = str(body.get("serverKey") or body.get("privateServerKey") or "")
    ps = store.get(COLL, key) if key else None
    out = []
    if isinstance(ps, dict):
        for plot in (ps.get("basePlotAssignments") or {}).values():
            if not isinstance(plot, dict):
                continue
            owner = plot.get("accountID")
            base_id = plot.get("baseID")
            if not owner or not base_id:
                continue
            doc = store.get("bases", f"{owner}|{base_id}")
            if isinstance(doc, dict):
                out.append({
                    "baseID": base_id,
                    "baseMapSaveData": doc.get("baseMapSaveData", ""),
                    "baseMapDataVersion": int(doc.get("baseMapDataVersion", 0) or 0),
                    "baseMapInternalStateData": doc.get("baseMapInternalStateData", ""),
                    "storageContents": doc.get("storageContents") or [],
                })
    return {"bases": out}
