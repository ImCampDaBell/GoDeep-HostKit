"""Containers (inventories, base storage, world containers) and item moving.

Storage format is the exact JSON object the client parses in
ItemSavingManager.$gg..ctor (the g3_fetchContainer reply):
    {
      "loadedItems:<itemKey>": <int count>,                     # stackable items
      "loadedUniqueItems:<itemKey>#<uniqueID>": {item object},  # unique items
      "positional": [ {"positionKey": "<key>", ...item} ],      # placed items
      "unsorted":   [ {...item} ]
    }
Stored per account+container under collection "containers", id
"<accountID>|<containerID>".
"""
import copy
import uuid

from services import catalog as CAT

COLL = "containers"

LOADED_PREFIX = "loadedItems:"
UNIQUE_PREFIX = "loadedUniqueItems:"


def _doc_id(account_id: str, container_id: str) -> str:
    return f"{account_id}|{container_id}"


def get_container(store, account_id: str, container_id: str) -> dict:
    cont = store.get(COLL, _doc_id(account_id, container_id))
    if not isinstance(cont, dict):
        cont = {}
    cont.setdefault("positional", [])
    cont.setdefault("unsorted", [])
    return cont


def save_container(store, account_id: str, container_id: str, cont: dict) -> None:
    store.put(COLL, _doc_id(account_id, container_id), cont)


def find_owner_of(store, container_id: str, preferred_account_id: str):
    """Containers are normally owned by the requesting account; invitations
    / donations can target another account's container (e.g. base storage)."""
    if store.exists(COLL, _doc_id(preferred_account_id, container_id)):
        return preferred_account_id
    suffix = "|" + container_id
    for doc_id in store.ids(COLL):
        if doc_id.endswith(suffix):
            return doc_id[: -len(suffix)]
    return preferred_account_id


def clean_item(it: dict) -> dict:
    out = {
        "itemKey": str(it.get("itemKey") or ""),
        "count": int(it.get("count") or 0),
        "uniqueID": str(it.get("uniqueID") or ""),
    }
    if it.get("metadata"):
        meta = it["metadata"]
        out["metadata"] = meta if isinstance(meta, str) else json_dumps(meta)
    return out


def json_dumps(obj) -> str:
    import json
    return json.dumps(obj, separators=(",", ":"))


def normalize_item(it) -> dict:
    """Accepts either {"itemKey","count","uniqueID"} or {"itemKey": n} map form."""
    if not isinstance(it, dict):
        return {"itemKey": "", "count": 0, "uniqueID": ""}
    if "itemKey" in it:
        return clean_item(it)
    # older / compact map form: {"<itemKey>": count}
    for k, v in it.items():
        try:
            return {"itemKey": str(k), "count": int(v), "uniqueID": ""}
        except Exception:
            continue
    return {"itemKey": "", "count": 0, "uniqueID": ""}


def container_add(cont: dict, raw_item) -> None:
    it = normalize_item(raw_item)
    key = it["itemKey"]
    count = int(it["count"])
    if not key or count <= 0:
        return
    uid = it.get("uniqueID") or ""
    if uid:
        obj = dict(it)
        obj["uniqueID"] = uid
        cont[f"{UNIQUE_PREFIX}{key}#{uid}"] = obj
    else:
        k = f"{LOADED_PREFIX}{key}"
        cont[k] = int(cont.get(k, 0)) + count


def container_remove(cont: dict, raw_item) -> int:
    """Removes the requested amount. Returns how many were actually removed."""
    it = normalize_item(raw_item)
    key = it["itemKey"]
    count = int(it["count"])
    uid = it.get("uniqueID") or ""
    if not key or count <= 0:
        return 0
    if uid:
        k = f"{UNIQUE_PREFIX}{key}#{uid}"
        if k in cont:
            del cont[k]
            return 1
        return 0
    k = f"{LOADED_PREFIX}{key}"
    have = int(cont.get(k, 0))
    taken = min(have, count)
    if taken <= 0:
        return 0
    if have - taken <= 0:
        del cont[k]
    else:
        cont[k] = have - taken
    return taken


def container_has(cont: dict, raw_item) -> bool:
    it = normalize_item(raw_item)
    key = it["itemKey"]
    uid = it.get("uniqueID") or ""
    if uid:
        return f"{UNIQUE_PREFIX}{key}#{uid}" in cont
    return int(cont.get(f"{LOADED_PREFIX}{key}", 0)) >= int(it["count"])


def container_list(cont: dict) -> list:
    """All items in a container as a flat list (for the editor)."""
    out = []
    for k, v in cont.items():
        if k.startswith(LOADED_PREFIX):
            out.append({"itemKey": k[len(LOADED_PREFIX):], "count": int(v), "uniqueID": ""})
        elif k.startswith(UNIQUE_PREFIX):
            if isinstance(v, dict):
                out.append(clean_item(v))
    for it in cont.get("positional") or []:
        if isinstance(it, dict):
            out.append(clean_item(it))
    for it in cont.get("unsorted") or []:
        if isinstance(it, dict):
            out.append(clean_item(it))
    return out


def move_items(store, from_account: str, from_container: str, to_account: str, to_container: str, items: list) -> list:
    """Moves items between containers, returning the items actually moved."""
    fc = get_container(store, from_account, from_container)
    tc = get_container(store, to_account, to_container)
    moved = []
    for raw in items or []:
        it = normalize_item(raw)
        taken = container_remove(fc, it)
        if taken > 0:
            moved.append({"itemKey": it["itemKey"], "count": taken, "uniqueID": it.get("uniqueID", "")})
            container_add(tc, {"itemKey": it["itemKey"], "count": taken, "uniqueID": it.get("uniqueID", "")})
    save_container(store, from_account, from_container, fc)
    save_container(store, to_account, to_container, tc)
    return moved


def copy_container(cont: dict) -> dict:
    return copy.deepcopy(cont)


def grant_all_items(store, account_id: str, container_id: str = "", stack_count: int = 0) -> tuple:
    """Puts every item from services/catalog.py into a container.

    Default container is the player's inventory (inv_<accountID>). Stackable
    items are topped up to `stack_count` copies in loadedItems:<key>; every
    other item is stored as one unique instance in
    loadedUniqueItems:<key>#<uniqueID> (an existing instance is left alone, so
    calling this repeatedly does not duplicate items). Returns
    (container, added_items).
    """
    cid = container_id or ("inv_" + account_id)
    wanted = int(stack_count or CAT.DEFAULT_STACK_COUNT)
    if wanted < 1:
        wanted = CAT.DEFAULT_STACK_COUNT
    cont = get_container(store, account_id, cid)
    added = []
    for row in CAT.ITEMS:
        key = row[0]
        if CAT.ITEMS_BY_KEY[key]["isStackable"]:
            field = f"{LOADED_PREFIX}{key}"
            if int(cont.get(field, 0)) < wanted:
                cont[field] = wanted
                added.append({"itemKey": key, "count": wanted, "uniqueID": ""})
            continue
        prefix = f"{UNIQUE_PREFIX}{key}#"
        if any(str(k).startswith(prefix) for k in cont):
            continue
        uid = uuid.uuid4().hex
        obj = {"itemKey": key, "count": 1, "uniqueID": uid}
        cont[f"{UNIQUE_PREFIX}{key}#{uid}"] = obj
        added.append(dict(obj))
    if added:
        save_container(store, account_id, cid, cont)
    return cont, added
