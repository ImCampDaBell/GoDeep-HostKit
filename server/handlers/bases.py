"""Base (player build plot) persistence lambdas: fetchAccountBases / putBase."""
from services import accounts as A
from services import defaults as D

COLL = "bases"


def _base_doc_id(account_id: str, base_id: str) -> str:
    return f"{account_id}|{base_id}"


def fetch_account_bases(store, acc, body):
    base_ids = body.get("baseIDs") or []
    if not isinstance(base_ids, list):
        base_ids = []
    out = []
    seen = set()
    for bid in base_ids:
        bid = str(bid)
        if not bid or bid in seen:
            continue
        seen.add(bid)
        doc = store.get(COLL, _base_doc_id(acc["accountID"], bid))
        if not isinstance(doc, dict):
            continue  # absent -> the client builds a fresh empty base for this ID
        out.append({
            "baseID": bid,
            "baseMapSaveData": doc.get("baseMapSaveData", ""),
            "baseMapDataVersion": int(doc.get("baseMapDataVersion", 0) or 0),
            "baseMapInternalStateData": doc.get("baseMapInternalStateData", ""),
            "storageContents": doc.get("storageContents") or [],
        })
    return {"bases": out}


def put_base(store, acc, body):
    bid = str(body.get("baseID") or "")
    if not bid:
        return {"err_type": "INVALID_INPUT", "message": "No base ID provided"}
    save_data = body.get("baseMapSaveData")
    if not isinstance(save_data, str) or not save_data:
        return {"err_type": "INVALID_INPUT", "message": "Invalid packaged data"}
    try:
        version = int(body.get("baseMapDataVersion") or 0)
    except (TypeError, ValueError):
        version = 0
    old = store.get(COLL, _base_doc_id(acc["accountID"], bid)) or {}
    doc = {
        "accountID": acc["accountID"],
        "baseID": bid,
        "baseMapSaveData": save_data,
        "baseMapDataVersion": version,
        "baseMapInternalStateData": str(body.get("baseMapInternalStateData") or ""),
        "storageContents": body.get("storageContents") if isinstance(body.get("storageContents"), list) else old.get("storageContents") or [],
        "updatedAt": D.now_iso(),
    }
    store.put(COLL, _base_doc_id(acc["accountID"], bid), doc)
    bases = acc.setdefault("bases", [])
    if bid not in bases:
        bases.append(bid)
        A.save_account(store, acc)
    return {"baseID": bid, "success": True}
