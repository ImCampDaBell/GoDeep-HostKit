"""Inventory / container / loot / free-kit lambdas."""
from datetime import timedelta

from services import accounts as A
from services import defaults as D
from services import inventory as INV


def _container_owner(store, acc, container_id: str) -> str:
    return INV.find_owner_of(store, container_id, acc["accountID"])


def fetch_container(store, acc, body):
    cid = str(body.get("containerID") or "")
    if not cid:
        return {}
    cont = INV.get_container(store, acc["accountID"], cid)
    # The client tolerates a missing/partial document; always send the shape it parses.
    return {
        "positional": cont.get("positional") or [],
        "unsorted": cont.get("unsorted") or [],
        **{k: v for k, v in cont.items() if k.startswith(INV.LOADED_PREFIX) or k.startswith(INV.UNIQUE_PREFIX)},
    }


def initialize_clear_on_load_containers(store, acc, body):
    # Clear-on-load containers are per-world caches; this kit keeps no world
    # state on the server (Fusion peers own the simulation).
    return {}


def transfer_multiple_items(store, acc, body):
    from_id = str(body.get("fromContainerID") or "")
    to_id = str(body.get("toContainerID") or "")
    items = body.get("items") or []
    if not from_id or not to_id or not isinstance(items, list):
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    from_owner = _container_owner(store, acc, from_id)
    to_owner = _container_owner(store, acc, to_id)
    moved = INV.move_items(store, from_owner, from_id, to_owner, to_id, items)
    return {"success": True, "moved": moved}


def transfer_entire_container(store, acc, body):
    from_id = str(body.get("fromContainerID") or "")
    to_id = str(body.get("toContainerID") or "")
    if not from_id or not to_id:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    from_owner = _container_owner(store, acc, from_id)
    to_owner = _container_owner(store, acc, to_id)
    fc = INV.get_container(store, from_owner, from_id)
    items = INV.container_list(fc)
    moved = INV.move_items(store, from_owner, from_id, to_owner, to_id, items)
    return {"success": True, "moved": moved}


def create_donation(store, acc, body):
    from_id = str(body.get("fromContainerID") or "")
    items = body.get("items") or []
    if not from_id or not isinstance(items, list):
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    owner = _container_owner(store, acc, from_id)
    cont = INV.get_container(store, owner, from_id)
    taken = []
    for raw in items:
        it = INV.normalize_item(raw)
        n = INV.container_remove(cont, it)
        if n > 0:
            taken.append({"itemKey": it["itemKey"], "count": n, "uniqueID": it.get("uniqueID", "")})
    if not taken:
        return {"err_type": "NO_ITEMS", "message": "No items were donated"}
    INV.save_container(store, owner, from_id, cont)
    dono_id = D.new_id(12)
    store.put("donations", dono_id, {"donoID": dono_id, "fromAccountID": acc["accountID"], "items": taken, "ts": D.now_iso()})
    return {"donoID": dono_id, "items": taken}


def accept_donation(store, acc, body):
    dono_id = str(body.get("donoID") or "")
    to_id = str(body.get("toContainerID") or "")
    if not dono_id or not to_id:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    dono = store.get("donations", dono_id)
    if not isinstance(dono, dict):
        return {"err_type": "NO_ITEMS", "message": "No items were returned"}
    owner = _container_owner(store, acc, to_id)
    cont = INV.get_container(store, owner, to_id)
    returned = []
    for it in dono.get("items") or []:
        INV.container_add(cont, it)
        returned.append(INV.normalize_item(it))
    INV.save_container(store, owner, to_id, cont)
    store.delete("donations", dono_id)
    return {"items": returned}


def redeem_free_kit(store, acc, body):
    now = D.now_utc()
    reset = D.parse_dt(acc.get("freeKitResetTimestamp"))
    if reset and now < reset:
        return {"err_type": "NOT_READY", "message": "You cannot redeem another free kit yet"}
    cfg = A.get_config(store)
    kit = cfg.get("free_kit_items")
    if not isinstance(kit, list):
        kit = []
    # one stackable copy of each configured item, plus unique IDs for items
    # that need them (anything with count == 1 and no explicit unique flag stays stacked)
    inventory_id = "inv_" + acc["accountID"]
    inv = INV.get_container(store, acc["accountID"], inventory_id)
    new_items = []
    for raw in kit:
        it = INV.normalize_item(raw)
        if not it["itemKey"] or it["count"] <= 0:
            continue
        if not it.get("uniqueID") and isinstance(raw, dict) and raw.get("unique", False):
            it["uniqueID"] = D.new_unique_id()
        INV.container_add(inv, it)
        new_items.append(dict(it))
    INV.save_container(store, acc["accountID"], inventory_id, inv)
    next_reset = D.iso(now + timedelta(hours=24))
    acc["freeKitResetTimestamp"] = next_reset
    A.save_account(store, acc)
    # Also hand the items straight back: the client adds newItems to the local
    # inventory model without re-fetching containers.
    return {"newRefreshTimestamp": next_reset, "newItems": new_items}


def use_loot_pool(store, acc, body):
    pool_key = str(body.get("lootPoolKey") or "")
    loot_id = str(body.get("lootID") or "")
    if not pool_key or not loot_id:
        return {"err_type": "INVALID_INPUT", "message": "Invalid input"}
    pools = acc.setdefault("lootPools", {})
    redeemed = pools.setdefault(pool_key, [])
    if loot_id in redeemed:
        return {"err_type": "ALREADY_REDEEMED", "message": "Loot already redeemed"}
    # Consume the cost items (if any) from the sender's inventory container.
    consumed = body.get("consumedItemContainers")
    if isinstance(consumed, dict):
        for cid, items in consumed.items():
            if not isinstance(items, list):
                continue
            owner = _container_owner(store, acc, str(cid))
            cont = INV.get_container(store, owner, str(cid))
            for raw in items:
                INV.container_remove(cont, raw)
            INV.save_container(store, owner, str(cid), cont)
    redeemed.append(loot_id)
    A.save_account(store, acc)
    # No configured loot tables by default: the pool resolves to an empty drop
    # (the client still plays the opening animation and consumes the key item).
    return {"coolness": 0, "newItems": [], "targetAccountIDs": [acc["accountID"]], "redeemedLootIDs": [loot_id]}


def fetch_collected_loot_pools(store, acc, body):
    return acc.get("lootPools") or {}
