#!/usr/bin/env python3
"""Check a running Go Deep self-host server end to end, the way a 0.1.7 headset does.

    python tools/smoke_test.py http://127.0.0.1:8000 --editor-password YOURPASS

What it does:
  * logs in a throwaway test account (accountID o_1000000000000001, "KitTester")
    through POST /questLogIntoAccount
  * exercises the fake Cognito Identity and STS endpoints
  * calls every important g3_* lambda with a real gameSessionID and checks the
    reply envelope + body shape
  * checks stale-session refusal and refreshGameSessionID rotation
  * signs in to the editor, edits the test player, saves a global and a bundle,
    grants an item and checks the log
  * deletes the test account again (pass --keep to leave it in place)

Every line says PASS or FAIL; the script exits 1 on any failure.
"""
import argparse
import base64
import hashlib
import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://127.0.0.1:8000", help="server address")
ap.add_argument("--editor-password", default="", help="EDITOR_PASSWORD from server/.env (skips editor checks if empty)")
ap.add_argument("--keep", action="store_true", help="keep the test account in the database")
a = ap.parse_args()
BASE = a.base.rstrip("/")
ACC = "o_1000000000000001"
NAME = "KitTester"
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
failed = []


def req(path, body=None, headers=None, method=None, form=None, raw=False, use_opener=True):
    # Cloudflare's bot check rejects Python's default User-Agent with "error code: 1010".
    # Send the same kind of User-Agent the game's UnityWebRequest / AWS SDK use.
    hdr = {"User-Agent": "UnityPlayer/6000.5.2f1 (UnityWebRequest/1.0)"}
    hdr.update(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdr.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif body is not None:
        data = json.dumps(body).encode()
        hdr.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if data is not None else "GET"), headers=hdr)
    try:
        with (opener if use_opener else urllib.request.build_opener()).open(r, timeout=30) as resp:
            text = resp.read().decode("utf-8", "replace")
            return resp.status, (text if raw else _json(text))
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        return e.code, (text if raw else _json(text))
    except Exception as e:
        return 0, (str(e) if raw else {})


def _json(text):
    try:
        return json.loads(text)
    except Exception:
        return {}


def check(name, cond, info=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {info}")
    if not cond:
        failed.append(name)


def lam(fn, body, session, account=ACC):
    payload = {"accountID": account, "gameSessionID": session, **body}
    if session is None:
        payload.pop("gameSessionID", None)
    s, env = req(f"/2015-03-31/functions/{fn}/invocations", payload)
    inner = {}
    if isinstance(env, dict) and isinstance(env.get("body"), str):
        inner = _json(env["body"])
    ok_env = s == 200 and isinstance(env, dict) and env.get("statusCode") == 200 and isinstance(env.get("body"), str)
    return ok_env, inner, env


def login(body):
    # Successful login replies are delivered inside {"data": ...} (what the client's
    # $jb.$Jb parser reads); error replies stay at the top level.
    s, d = req("/questLogIntoAccount", body)
    if isinstance(d, dict) and isinstance(d.get("data"), dict):
        d = d["data"]
    return s, d


# ---- health ---------------------------------------------------------------------
s, h = req("/health")
check("health", s == 200 and h.get("ok") is True, f"status {s}")

# ---- editor sign-in (needed later + to clean up first) ---------------------------------------
editor_ok = False
if a.editor_password:
    s, r = req("/editor/login", {"name": "smoke-test", "password": a.editor_password})
    editor_ok = s == 200 and r.get("ok") is True
    check("editor sign-in", editor_ok, f"status {s}" if not editor_ok else "")
    if editor_ok:
        s, r = req("/editor/api/me")
        check("editor access", s == 200 and r.get("tier") == "owner", f"tier={r.get('tier')!r}")
        # start from a clean slate so repeat runs are deterministic
        req(f"/editor/api/player/{ACC}", method="DELETE")
        s, r = req("/editor/api/config")
        orig_cfg_all = dict(r.get("config") or {})
        orig_free_kit = orig_cfg_all.get("free_kit_items", [])
        clean_cfg = dict(orig_cfg_all)
        clean_cfg.update({"free_kit_items": [], "grant_all_researchables": True, "grant_all_items": True, "all_item_stack_count": 64})
        req("/editor/api/config", clean_cfg, method="PUT")
    else:
        orig_free_kit = None
        orig_cfg_all = None
else:
    orig_free_kit = None
    orig_cfg_all = None
    print("skip  editor checks (pass --editor-password)")

# ---- login -------------------------------------------------------------------------
# Throwaway RSA-2048 public key (X.509 SPKI, base64) used to check the 0.1.7
# contentEncryptionKey handshake: the client sends contentKeyPublicKey and expects
# data.contentEncryptionKey = {fileName, version, wrappedKeyBase64} back.
TEST_CONTENT_PUBLIC_KEY = (
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAve74MY26Y8tyfqIdVdp7G6ds6gWgeNQH/LbibF+xPi4y"
    "3ytwAiAMPDoJ8u0fH71ARxwxSW777RbPTK93BpydYqDMbNdRzTsQTKc2GGeA92DcH0U/O8gQaPpBR1xFEpT31E3RcX"
    "nnlDpAaVAg+plGdhIRlGrUKkvu1bJ3UXywh4pfSpLQ6BT20Gx9FvSVfoRIhgsUbFNK32jvx+IIAnK+QZv8LqowrFGDF"
    "PryWZ3eUIoPW0O2FKiHFkeFoNjYSTKqX2L1diwBRbtmDj89PBXUSKekBwCJBLQYm1eaf7VNkoLCFWzhs7rtDYr3RMF9"
    "LK8E9MdA+JwJf17BmDM+2VegjwIDAQAB"
)
login_body = {
    "accountID": ACC, "oculusName": NAME, "applicationVersion": "0.1.7", "compatVersion": "smoke",
    "oculusNonce": "nonce-" + uuid.uuid4().hex[:8], "sessionNonce": hashlib.sha256(b"smoke").hexdigest(),
    "password": "n1h0KX*dm,~1!,-j",
    "contentBuild": 1, "contentKeyVersion": "5a6d33af13f6d926afb5dbce8e0c4731", "contentIntegrity": 1,
    "contentKeyPublicKey": TEST_CONTENT_PUBLIC_KEY,
}
s, d = login(login_body)
acc = d.get("account") if isinstance(d, dict) else None
check("login", s == 200 and isinstance(acc, dict) and bool(d.get("accountID")), f"status {s}" + (f" {str(d)[:100]}" if s != 200 else ""))
check("login: account fields", isinstance(acc, dict) and all(k in acc for k in (
    "displayName", "primaryBaseID", "currencyIsAtLimits", "appearance_activeCosmetics", "redeemedGlobalRotationRewards",
    "roleKeys", "privateServers", "ownedBundles", "freeKitResetTimestamp", "bases", "loginTime_first", "dataSegment", "banStatus",
    "researched_item", "researched_block", "researched_blockSet", "researched_cosmetic")),
    f"{len(acc or {})} keys")
check("login: display name", (acc or {}).get("displayName") == NAME, str((acc or {}).get("displayName")))
check("login: currency balances", isinstance((acc or {}).get("coins"), int) and isinstance((acc or {}).get("research_main"), int)
      and (acc or {}).get("currencyIsAtLimits", {}).get("coins") is False, f"coins={((acc or {}).get('coins'))} research_main={((acc or {}).get('research_main'))}")
check("login: banStatus shape", isinstance((acc or {}).get("banStatus"), dict) and (acc or {})["banStatus"].get("permBan") is False)
ns = d.get("newGameSession") if isinstance(d, dict) else None
sess = (ns or {}).get("gameSessionID", "")
check("login: new game session", isinstance(ns, dict) and bool(sess) and bool(ns.get("expireTimestamp")), str(sess[:12]))
check("login: serverTime", isinstance(d, dict) and bool(d.get("serverTime")), str((d or {}).get("serverTime")))
check("login: lists", isinstance(d, dict) and isinstance(d.get("metaIAPs"), list) and isinstance(d.get("pendingMessages"), list) and isinstance(d.get("privateServers"), list))
_ck = d.get("contentEncryptionKey") if isinstance(d, dict) else None
_ck_wrapped = b""
try:
    _ck_wrapped = base64.b64decode((_ck or {}).get("wrappedKeyBase64") or "")
except Exception:
    pass
check("login: contentEncryptionKey handshake",
      isinstance(_ck, dict) and set(_ck.keys()) == {"fileName", "version", "wrappedKeyBase64"}
      and _ck.get("fileName") == "trass_terrain.bundle"
      and _ck.get("version") == "5a6d33af13f6d926afb5dbce8e0c4731"
      and len(_ck_wrapped) == 256,
      f"{sorted(_ck.keys()) if isinstance(_ck, dict) else _ck!r} wrapped={len(_ck_wrapped)}")
if editor_ok:
    # editor_ok means grant_all_researchables was switched on above
    _ri = (acc or {}).get("researched_item") or []
    _rb = (acc or {}).get("researched_block") or []
    _rs = (acc or {}).get("researched_blockSet") or []
    _rc = (acc or {}).get("researched_cosmetic") or []
    check("login: every researchable granted", len(_ri) == 83 and len(_rb) == 600 and len(_rs) == 39 and len(_rc) == 49
          and all(k in _rc for k in ("hairM0", "miner", "hipsterHat", "bodyColor_red")) and "sword_bronze" in _ri,
          f"item={len(_ri)} block={len(_rb)} blockSet={len(_rs)} cosmetic={len(_rc)}")

s, d2 = login(login_body)
sess2 = ((d2.get("newGameSession") or {}) if isinstance(d2, dict) else {}).get("gameSessionID", "")
check("login: second login rotates session", s == 200 and sess2 and sess2 != sess, f"{sess[:8]} -> {sess2[:8]}")
check("login: first-login time stable", isinstance(d2, dict) and (d2.get("account") or {}).get("loginTime_first") == (acc or {}).get("loginTime_first"))
check("login: missing accountID refused", req("/questLogIntoAccount", {"applicationVersion": "0.1.7"})[1].get("err_type") == "INVALID_INPUT")
sess = sess2 or sess

# ---- fake AWS: Cognito Identity + STS ------------------------------------------------------------
s, r = req("/", {"IdentityPoolId": "us-west-1:e33bf007-f8c8-44af-a532-4f7ddb5f91ad"},
           {"X-Amz-Target": "AWSCognitoIdentityService.GetId", "Content-Type": "application/x-amz-json-1.1"})
ident = r.get("IdentityId", "") if isinstance(r, dict) else ""
check("cognito GetId", s == 200 and ident.startswith("us-west-1:"), ident)
s, r = req("/", {"IdentityId": ident}, {"X-Amz-Target": "AWSCognitoIdentityService.GetCredentialsForIdentity",
                                        "Content-Type": "application/x-amz-json-1.1"})
cr = (r.get("Credentials") or {}) if isinstance(r, dict) else {}
check("cognito GetCredentialsForIdentity", s == 200 and bool(cr.get("AccessKeyId")) and bool(cr.get("SecretKey")) and bool(cr.get("SessionToken")) and isinstance(cr.get("Expiration"), (int, float)),
      f"{str(cr.get('AccessKeyId'))[:8]}...")
s, r = req("/", {"IdentityId": ident}, {"X-Amz-Target": "AWSCognitoIdentityService.GetOpenIdToken",
                                        "Content-Type": "application/x-amz-json-1.1"})
check("cognito GetOpenIdToken", s == 200 and bool((r or {}).get("Token")))
s, xml = req("/", form={"Action": "GetCallerIdentity", "Version": "2011-06-15"}, raw=True)
check("sts GetCallerIdentity", s == 200 and "<Account>123456789012</Account>" in xml, f"status {s}")
s, xml = req("/", form={"Action": "AssumeRoleWithWebIdentity", "Version": "2011-06-15", "RoleArn": "arn:aws:iam::123456789012:role/godeep",
                        "RoleSessionName": "guest", "WebIdentityToken": "x"}, raw=True)
check("sts AssumeRoleWithWebIdentity", s == 200 and "<SecretAccessKey>" in xml and "AssumeRoleWithWebIdentityResponse" in xml, f"status {s}")

# ---- lambdas: reads ----------------------------------------------------------------------------------
ok, inner, _ = lam("g3_fetchIsAlphaOpen", {}, sess)
check("lambda fetchIsAlphaOpen", ok and inner is True, repr(inner))

ok, inner, _ = lam("g3_fetchAccountBanStatus", {}, sess)
check("lambda fetchAccountBanStatus", ok and inner.get("type") == "none" and inner.get("permBan") is False, str(inner)[:80])

ok, inner, _ = lam("g3_fetchGlobal", {"globalKey": "newsData"}, sess)
check("lambda fetchGlobal newsData", ok and "newsHeadline" in inner and "newsMessage" in inner and "newsTimestamp" in inner, str(inner)[:90])
ok, inner, _ = lam("g3_fetchGlobal", {"globalKey": "activeBundleKey_A"}, sess)
check("lambda fetchGlobal activeBundleKey_A", ok and isinstance(inner, str), repr(inner)[:60])
ok, inner, _ = lam("g3_fetchGlobal", {"globalKey": "conversion_coins_research_main"}, sess)
check("lambda fetchGlobal conversion", ok and inner.get("inputCurrencyType") == "coins" and inner.get("outputCurrencyType") == "research_main", str(inner)[:90])
ok, inner, _ = lam("g3_fetchGlobal", {"globalKey": "applicationVersion"}, sess)
check("lambda fetchGlobal applicationVersion", ok and isinstance(inner, str) and inner != "", repr(inner))

ok, inner, _ = lam("g3_fetchAccountBases", {"baseIDs": ["base_0"]}, sess)
check("lambda fetchAccountBases empty", ok and inner == {"bases": []}, str(inner)[:80])

ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}", "isPositional": False, "worldID": "world"}, sess)
check("lambda fetchContainer", ok and isinstance(inner, dict) and isinstance(inner.get("positional"), list) and isinstance(inner.get("unsorted"), list), str(inner)[:80])
if editor_ok:
    _stack = [k for k in inner if k.startswith("loadedItems:")] if isinstance(inner, dict) else []
    _uniq = [k for k in inner if k.startswith("loadedUniqueItems:")] if isinstance(inner, dict) else []
    check("inventory granted every item", inner.get("loadedItems:resource_wood") == 64 and len(_stack) == 38 and len(_uniq) == 45
          and any(k.startswith("loadedUniqueItems:sword_bronze#") for k in _uniq),
          f"stackable={len(_stack)} unique={len(_uniq)}")
ok, inner, _ = lam("g3_initializeClearOnLoadContainers", {}, sess)
check("lambda initializeClearOnLoadContainers", ok and inner == {}, str(inner)[:60])

ok, inner, _ = lam("g3_fetchAccountDatas", {"targetAccountIDs": [ACC], "targetAccountProperties": ["displayName", "appearance_activeCosmetics"]}, sess)
check("lambda fetchAccountDatas", ok and inner.get(ACC, {}).get("displayName") == NAME and isinstance(inner.get(ACC, {}).get("appearance_activeCosmetics"), list), str(inner)[:100])

ok, inner, _ = lam("g3_fetchAccountAchievementProgress", {}, sess)
check("lambda fetchAccountAchievementProgress", ok and inner == {}, str(inner)[:60])
ok, inner, _ = lam("g3_fetchAccountCollectedLootPools", {"worldID": "world"}, sess)
check("lambda fetchAccountCollectedLootPools", ok and inner == {}, str(inner)[:60])
ok, inner, _ = lam("g3_fetchAccountPlayerStatuses", {"targetAccountIDs": [ACC]}, sess)
check("lambda fetchAccountPlayerStatuses", ok and inner == {}, str(inner)[:60])
ok, inner, _ = lam("g3_fetchBundle", {"bundleSKU": "does_not_exist"}, sess)
check("lambda fetchBundle missing -> err", ok and inner.get("err_type") == "INVALID_FORMAT", str(inner)[:70])
ok, inner, _ = lam("g3_fetchGlobalRotation", {"rotationKey": "dailyRewards"}, sess)
check("lambda fetchGlobalRotation (no rotation configured)", ok and inner.get("err_type") == "NO_ACTIVE_ROTATION", str(inner)[:70])

# ---- lambdas: stale session + refresh -----------------------------------------------------------------------
ok, inner, _ = lam("g3_fetchContainer", {"containerID": "x", "gameSessionID": "not-a-real-session"}, sess)
check("lambda stale session refused", inner.get("err_type") == "INVALID_GAME_SESSION", str(inner)[:80])
ok, inner, _ = lam("g3_refreshGameSessionID", {"prevGameSessionID": sess}, "stale-session-id")
new_sess = inner.get("gameSessionID", "")
check("lambda refreshGameSessionID", ok and bool(new_sess) and new_sess != sess and bool(inner.get("expireTimestamp")), f"{sess[:8]} -> {new_sess[:8]}")
sess = new_sess or sess
ok, inner, _ = lam("g3_fetchContainer", {"containerID": "x"}, sess)
check("lambda with refreshed session", ok, str(inner)[:60])

# ---- lambdas: mutations -----------------------------------------------------------------------------------------
ok, inner, _ = lam("g3_putActiveCosmetics", {"accountID": ACC, "activeCosmetics": ["cosmetic_smoke_hat"]}, sess)
check("lambda putActiveCosmetics", ok and inner == {}, str(inner)[:60])
ok, inner, _ = lam("g3_fetchAccountDatas", {"targetAccountIDs": [ACC], "targetAccountProperties": ["displayName", "appearance_activeCosmetics"]}, sess)
check("cosmetics persisted", inner.get(ACC, {}).get("appearance_activeCosmetics") == ["cosmetic_smoke_hat"], str(inner)[:100])

ok, inner, _ = lam("g3_progressAchievement", {"achievementID": "smoke_ach", "progressData": {"progress": 3, "uniqueProgressID": "u1"}}, sess)
check("lambda progressAchievement", ok and isinstance(inner.get("progress"), dict), str(inner)[:80])
ok, inner, _ = lam("g3_fetchAccountAchievementProgress", {}, sess)
check("achievement progress stored", inner.get("smoke_ach", {}).get("progress") == 3, str(inner)[:100])
ok, inner, _ = lam("g3_redeemAchievement", {"achievementID": "smoke_ach", "threshold": 1}, sess)
check("lambda redeemAchievement", ok and inner.get("currencyAmount") == 0 and isinstance(inner.get("items"), list), str(inner)[:90])

ok, inner, _ = lam("g3_putPlayerStatus", {"isClear": True, "photonRoomName": "room", "privateServerKey": "", "type": 0}, sess)
check("lambda putPlayerStatus", ok and inner == {}, str(inner)[:60])
ok, inner, _ = lam("g3_fetchAccountPlayerStatuses", {"targetAccountIDs": [ACC]}, sess)
check("player status stored", inner.get(ACC, {}).get("isClear") is True and inner.get(ACC, {}).get("photonRoomName") == "room", str(inner)[:120])
ok, inner, _ = lam("g3_reportAccount", {"targetAccountID": "someone", "reason": "smoke test"}, sess)
check("lambda reportAccount", ok and inner == {}, str(inner)[:60])

ok, inner, _ = lam("g3_createDonation", {"fromContainerID": f"inv_{ACC}", "items": [{"itemKey": "smoke_item", "count": 2, "uniqueID": ""}]}, sess)
check("createDonation empty inventory -> NO_ITEMS", ok and inner.get("err_type") == "NO_ITEMS", str(inner)[:70])

ok, inner, _ = lam("g3_fetchAccountPrivateServerList", {}, sess)
check("lambda fetchAccountPrivateServerList", ok and inner.get("privateServers") == [], str(inner)[:70])
ok, inner, _ = lam("createPrivateServer", {"displayName": "Smoke Server"}, sess)
ps_key = inner.get("serverKey", "")
check("lambda createPrivateServer", ok and bool(ps_key) and len(inner.get("privateServers") or []) == 1, str(inner)[:110])
ok, inner, _ = lam("fetchAccountPrivateServerList", {}, sess)
check("private server listed", ok and any(x.get("serverKey") == ps_key and x.get("isAdmin") for x in inner.get("privateServers") or []), str(inner)[:110])
ok, inner, _ = lam("deletePrivateServer", {"serverKey": ps_key}, sess)
check("lambda deletePrivateServer", ok and inner.get("privateServers") == [], str(inner)[:80])
ok, inner, _ = lam("g3_fetchAccountPrivateServerList", {}, sess)
check("private server gone", inner.get("privateServers") == [], str(inner)[:70])

# ---- redeemFreeKit (twice: first ok, second NOT_READY) --------------------------------------------------------------
ok, inner, _ = lam("g3_redeemFreeKit", {}, sess)
check("lambda redeemFreeKit", ok and bool(inner.get("newRefreshTimestamp")) and isinstance(inner.get("newItems"), list), str(inner)[:100])
ok, inner, _ = lam("g3_redeemFreeKit", {}, sess)
check("redeemFreeKit second call NOT_READY", ok and inner.get("err_type") == "NOT_READY", str(inner)[:70])

# ---- editor-driven checks: currencies, convert, grind, grant, base, config, bundles --------------------------------
if editor_ok:
    s, r = req(f"/editor/api/player/{ACC}")
    check("editor player read", s == 200 and r.get("player", {}).get("accountID") == ACC, f"status {s}")
    p = dict(r.get("player") or {})
    s, r = req(f"/editor/api/player/{ACC}", {"currencies": {"coins": 500, "research_main": 0}, "roleKeys": ["smoke", "vip"]}, method="PUT")
    check("editor player edit", s == 200 and r.get("player", {}).get("roleKeys") == ["smoke", "vip"], f"status {s}")

    # ---- normal ownership: the account itself owns the whole catalog ----
    s, r = req(f"/editor/api/player/{ACC}")
    pdoc0 = r.get("player") or {}
    check("account owns the whole catalog as normal data", len(pdoc0.get("researched_item") or []) == 83 and len(pdoc0.get("researched_block") or []) == 600
          and len(pdoc0.get("researched_blockSet") or []) == 39 and len(pdoc0.get("researched_cosmetic") or []) == 49 and bool(pdoc0.get("allItemsGranted")),
          f"{len(pdoc0.get('researched_item') or [])}/{len(pdoc0.get('researched_block') or [])}/{len(pdoc0.get('researched_blockSet') or [])}/{len(pdoc0.get('researched_cosmetic') or [])} itemsGranted={bool(pdoc0.get('allItemsGranted'))}")
    # the item grant is one-time: 64 wood moved to storage stay moved after a relogin
    ok, inner, _ = lam("g3_transferMultipleItems", {"fromContainerID": f"inv_{ACC}", "toContainerID": "smoke_storage", "items": [{"itemKey": "resource_wood", "count": 64, "uniqueID": ""}]}, sess)
    check("moved all resource_wood out of inventory", ok and (inner.get("moved") or [{}])[0].get("count") == 64, str(inner)[:80])
    login(login_body)
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("relogin does not refill moved items", ok and inner.get("loadedItems:resource_wood") is None, str(inner.get("loadedItems:resource_wood")))
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": "smoke_storage"}, sess)
    check("moved items stay in storage", ok and inner.get("loadedItems:resource_wood") == 64, str(inner.get("loadedItems:resource_wood")))

    # ---- researchable routing with grant-all switched off (then restored) ----
    s, r = req("/editor/api/config")
    cfg_backup = dict(r.get("config") or {})
    try:
        off_cfg = dict(cfg_backup)
        off_cfg.update({"grant_all_researchables": False, "grant_all_items": False})
        req("/editor/api/config", off_cfg, method="PUT")
        req(f"/editor/api/player/{ACC}", {"researched_item": [], "researched_block": [], "researched_blockSet": [], "researched_cosmetic": []}, method="PUT")
        s, d3 = login(login_body)
        acc3 = (d3.get("account") or {}) if isinstance(d3, dict) else {}
        check("login without grant_all: researched lists empty", s == 200 and acc3.get("researched_item") == [] and acc3.get("researched_cosmetic") == [], str(acc3.get("researched_item"))[:60])
        ok, inner, _ = lam("g3_purchaseResearchable", {"treeKey": "smoke_tree", "researchableKey": "sword_bronze"}, sess)
        check("lambda purchaseResearchable", ok and inner.get("success") is True and inner.get("researchableKey") == "sword_bronze", str(inner)[:90])
        s, r = req(f"/editor/api/player/{ACC}")
        pdoc = r.get("player") or {}
        check("purchaseResearchable -> researched_item", pdoc.get("researched_item") == ["sword_bronze"] and pdoc.get("researched_block") == [] and pdoc.get("researched_blockSet") == [] and pdoc.get("researched_cosmetic") == [], f"item={pdoc.get('researched_item')}")
        req("/editor/api/bundles/smoke_res_bundle", {"displayName": "Res Bundle", "centCost": 0, "currencyType": "coins", "currencyAmount": 0,
                                                     "expireTimestamp": "2030-01-01T00:00:00.000Z", "researchables": {"block": ["brick_1x1"], "cosmetic": ["miner"], "item": ["sword_bronze"]}}, method="PUT")
        ok, inner, _ = lam("g3_questPurchaseBundle", {"bundleSKU": "smoke_res_bundle"}, sess)
        check("lambda questPurchaseBundle researchables", ok and inner.get("newResearchables") == {"block": ["brick_1x1"], "cosmetic": ["miner"], "item": ["sword_bronze"]}, str(inner)[:90])
        s, r = req(f"/editor/api/player/{ACC}")
        pdoc = r.get("player") or {}
        check("bundle researchables routed by kind", pdoc.get("researched_item") == ["sword_bronze"] and pdoc.get("researched_block") == ["brick_1x1"] and pdoc.get("researched_cosmetic") == ["miner"], f"cosmetic={pdoc.get('researched_cosmetic')}")
        login(login_body)
        s, r = login(login_body)
        acc4 = (r.get("account") or {}) if isinstance(r, dict) else {}
        check("login carries researched lists", acc4.get("researched_item") == ["sword_bronze"] and acc4.get("researched_block") == ["brick_1x1"] and acc4.get("researched_cosmetic") == ["miner"], str(acc4.get("researched_cosmetic"))[:60])
        req("/editor/api/bundles/smoke_res_bundle", method="DELETE")
    finally:
        req("/editor/api/config", cfg_backup, method="PUT")

    ok, inner, _ = lam("g3_convertCurrency", {"inputCurrencyType": "coins", "inputAmount": 100, "outputCurrencyType": "research_main", "outputAmount": 1, "conversionKey": "coins_research_main", "multiplier": 1}, sess)
    check("lambda convertCurrency", ok and inner.get("outputAmount") == 1 and inner.get("outputCurrencyType") == "research_main", str(inner)[:110])

    ok, inner, _ = lam("g3_questPurchaseCurrency", {"sku": "coins_small"}, sess)
    check("lambda questPurchaseCurrency", ok and inner.get("currencyAmount") == 100 and inner.get("currencyType") == "coins", str(inner)[:90])
    ok, inner, _ = lam("g3_questPurchaseBundle", {"bundleSKU": "nope"}, sess)
    check("lambda questPurchaseBundle unknown -> error", ok and inner.get("err_type") == "INVALID_INPUT", str(inner)[:70])
    ok, inner, _ = lam("g3_redeemGrindCurrency", {"currencyType": "coins", "idealAmount": 10}, sess)
    check("lambda redeemGrindCurrency", ok and inner.get("currencyAmount") == 10 and inner.get("currencyType") == "coins" and inner.get("nextResetTime"), str(inner)[:110])

    s, r = req(f"/editor/api/player/{ACC}")
    cur = (r.get("player") or {}).get("currencies") or {}
    # 500 - 100 + 100 + 10 = 510 coins, 1 research_main
    check("currencies after convert/purchase/grind", cur.get("coins") == 510 and cur.get("research_main") == 1, str(cur))

    s, r = req(f"/editor/api/player/{ACC}/grant", {"itemKey": "smoke_item", "count": 5})
    check("editor grant item", s == 200 and any(i["itemKey"] == "smoke_item" and i["count"] == 5 for i in r.get("items", [])), f"status {s}")
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("granted item in fetchContainer", inner.get("loadedItems:smoke_item") == 5, str(inner)[:130])
    ok, inner, _ = lam("g3_transferMultipleItems", {"fromContainerID": f"inv_{ACC}", "toContainerID": "storage_0", "items": [{"itemKey": "smoke_item", "count": 2, "uniqueID": ""}]}, sess)
    check("lambda transferMultipleItems", ok and inner.get("moved", [{}])[0].get("count") == 2, str(inner)[:100])
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("inventory after transfer", inner.get("loadedItems:smoke_item") == 3, str(inner)[:100])
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": "storage_0"}, sess)
    check("target container after transfer", inner.get("loadedItems:smoke_item") == 2, str(inner)[:100])
    ok, inner, _ = lam("g3_transferEntireContainer", {"fromContainerID": "storage_0", "toContainerID": f"inv_{ACC}"}, sess)
    check("lambda transferEntireContainer", ok and len(inner.get("moved") or []) == 1, str(inner)[:100])
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("inventory after entire-container move", inner.get("loadedItems:smoke_item") == 5, str(inner)[:100])

    ok, inner, _ = lam("g3_putBase", {"baseID": "base_0", "baseMapSaveData": "smoke-save", "baseMapDataVersion": 1, "baseMapInternalStateData": ""}, sess)
    check("lambda putBase", ok and inner.get("baseID") == "base_0", str(inner)[:70])
    ok, inner, _ = lam("g3_fetchAccountBases", {"baseIDs": ["base_0"]}, sess)
    b0 = (inner.get("bases") or [{}])[0]
    check("lambda fetchAccountBases returns saved base", b0.get("baseID") == "base_0" and b0.get("baseMapSaveData") == "smoke-save" and b0.get("baseMapDataVersion") == 1, str(inner)[:120])

    # globals edit round-trip (keep the original value)
    s, r = req("/editor/api/globals")
    orig_news = (r.get("globals") or {}).get("newsData")
    if isinstance(orig_news, dict):
        edited = dict(orig_news)
        edited["newsHeadline"] = "Smoke headline"
        s, r = req("/editor/api/globals", {"globals": {"newsData": edited}}, method="PUT")
        ok_put = s == 200
        ok, inner, _ = lam("g3_fetchGlobal", {"globalKey": "newsData"}, sess)
        check("editor globals edit reaches fetchGlobal", ok_put and inner.get("newsHeadline") == "Smoke headline", str(inner)[:90])
        req("/editor/api/globals", {"globals": {"newsData": orig_news}}, method="PUT")

    # bundle round-trip
    s, r = req("/editor/api/bundles/smoke_bundle", {"displayName": "Smoke Bundle", "centCost": 100, "currencyType": "coins", "currencyAmount": 250,
                                                     "expireTimestamp": "2030-01-01T00:00:00.000Z", "researchables": {"smoke_res": ["a", "b"]}}, method="PUT")
    check("editor bundle save", s == 200 and r.get("bundle", {}).get("bundleSKU") == "smoke_bundle", f"status {s}")
    ok, inner, _ = lam("g3_fetchBundle", {"bundleSKU": "smoke_bundle"}, sess)
    check("lambda fetchBundle returns saved bundle", inner.get("displayName") == "Smoke Bundle" and inner.get("centCost") == 100 and inner.get("currencyAmount") == 250 and inner.get("researchables") == {"smoke_res": ["a", "b"]}, str(inner)[:120])
    ok, inner, _ = lam("g3_questPurchaseBundle", {"bundleSKU": "smoke_bundle"}, sess)
    check("lambda questPurchaseBundle known", ok and inner.get("currencyAmount") == 250, str(inner)[:100])
    s, r = req(f"/editor/api/player/{ACC}")
    check("bundle purchase recorded", "smoke_bundle" in ((r.get("player") or {}).get("ownedBundles") or []) and "smoke_res" in ((r.get("player") or {}).get("ownedResearchables") or []), str((r.get("player") or {}).get("ownedBundles")))
    req("/editor/api/bundles/smoke_bundle", method="DELETE")
    ok, inner, _ = lam("g3_fetchBundle", {"bundleSKU": "smoke_bundle"}, sess)
    check("bundle deleted", inner.get("err_type") == "INVALID_FORMAT", str(inner)[:60])

    # config round-trip: free kit items
    s, r = req("/editor/api/config")
    orig_cfg = r.get("config") or {}
    new_cfg = dict(orig_cfg)
    new_cfg.update({"grind_multiplier": 1.0, "free_kit_items": [{"itemKey": "kit_item", "count": 2}], "store_purchase_skus": orig_cfg.get("store_purchase_skus", {}),
                    "default_owned_researchables": orig_cfg.get("default_owned_researchables", []), "default_owned_bundles": orig_cfg.get("default_owned_bundles", []),
                    "meta_iaps": orig_cfg.get("meta_iaps", []), "pending_messages": orig_cfg.get("pending_messages", [])})
    s, r = req("/editor/api/config", new_cfg, method="PUT")
    check("editor config save", s == 200, f"status {s}")
    # reset the free kit timestamp so the next redeem grants the configured items
    pdoc = req(f"/editor/api/player/{ACC}")[1].get("player") or {}
    s, r = req(f"/editor/api/player/{ACC}", {"freeKitResetTimestamp": "2000-01-01T00:00:00.000Z"}, method="PUT")
    ok, inner, _ = lam("g3_redeemFreeKit", {}, sess)
    check("free kit grants configured items", ok and any(i.get("itemKey") == "kit_item" and i.get("count") == 2 for i in inner.get("newItems") or []), str(inner)[:130])
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("free kit items in inventory", inner.get("loadedItems:kit_item") == 2, str(inner)[:130])
    # restore config
    restore = dict(orig_cfg)
    req("/editor/api/config", restore, method="PUT")

    # developerResetAccount wipes the requested pieces
    ok, inner, _ = lam("g3_developerResetAccount", {"accountID": ACC, "shouldDeleteBases": True, "shouldDeleteItems": True, "shouldDeletePrivateServers": False, "shouldDeleteProgress": True}, sess)
    check("lambda developerResetAccount", ok and isinstance(inner.get("account"), dict), str(inner)[:80])
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    check("reset cleared inventory", inner.get("loadedItems:smoke_item") is None, str(inner)[:90])

    # editor grant_all refills researchables and inventory after the reset
    s, r = req(f"/editor/api/player/{ACC}/grant_all", {"items": True, "research": True}, method="POST")
    check("editor grant_all", s == 200 and r.get("ok") is True and r.get("items_added") == 83 and (r.get("research_added") or 0) >= 400,
          f"status {s} items={r.get('items_added')} research={r.get('research_added')}")
    ok, inner, _ = lam("g3_fetchContainer", {"containerID": f"inv_{ACC}"}, sess)
    _stack = [k for k in inner if k.startswith("loadedItems:")] if isinstance(inner, dict) else []
    _uniq = [k for k in inner if k.startswith("loadedUniqueItems:")] if isinstance(inner, dict) else []
    check("grant_all refilled inventory", ok and len(_stack) == 38 and len(_uniq) == 45, f"stackable={len(_stack)} unique={len(_uniq)}")
    s, r = req(f"/editor/api/player/{ACC}")
    pdoc = r.get("player") or {}
    check("grant_all wrote every researched list", len(pdoc.get("researched_item") or []) == 83 and len(pdoc.get("researched_block") or []) == 600
          and len(pdoc.get("researched_blockSet") or []) == 39 and len(pdoc.get("researched_cosmetic") or []) == 49,
          f"{len(pdoc.get('researched_item') or [])}/{len(pdoc.get('researched_block') or [])}/{len(pdoc.get('researched_blockSet') or [])}/{len(pdoc.get('researched_cosmetic') or [])}")

    # logs + reports + players search
    s, r = req("/editor/api/logs?limit=50&category=login")
    check("editor logs: login recorded", s == 200 and any("KitTester" in str(l.get("message", "")) for l in r.get("logs") or []), str(len(r.get("logs") or [])))
    s, r = req("/editor/api/logs?limit=100&category=lambda")
    check("editor logs: lambda calls recorded", s == 200 and len(r.get("logs") or []) > 10, str(len(r.get("logs") or [])))
    s, r = req("/editor/api/reports")
    reports = r.get("reports") if isinstance(r, dict) else {}
    report_values = reports.values() if isinstance(reports, dict) else (reports or [])
    check("editor reports list", s == 200 and any(isinstance(x, dict) and x.get("targetAccountID") == "someone" for x in report_values))
    s, r = req("/editor/api/players?limit=5&q=KitTester")
    check("editor player search", s == 200 and ACC in json.dumps(r))
    s, r = req("/editor/api/overview")
    check("editor overview", s == 200 and r.get("ok") is True and r.get("accounts", 0) >= 1, f"accounts={r.get('accounts')}")
    s, r = req("/editor/api/private_servers")
    check("editor private servers list", s == 200 and isinstance(r.get("private_servers"), dict))
    s, r = req("/editor/api/bundles")
    check("editor bundles list", s == 200 and isinstance(r.get("bundles"), dict))

    # wrong password refused
    s_bad, _ = req("/editor/login", {"name": "x", "password": "definitely-wrong"}, use_opener=False)
    check("editor wrong password refused", s_bad in (401, 403), f"status {s_bad}")

    # cleanup
    if not a.keep:
        s, r = req(f"/editor/api/player/{ACC}", method="DELETE")
        check("cleanup: test player deleted", s == 200)
        s, r = req("/editor/api/players?q=KitTester")
        check("cleanup: player gone", ACC not in json.dumps(r.get("players") or []))
        if orig_free_kit is not None:
            s, r = req("/editor/api/config")
            final_cfg = dict(r.get("config") or {})
            final_cfg["free_kit_items"] = orig_free_kit
            if orig_cfg_all:
                for _k in ("grant_all_researchables", "grant_all_items", "all_item_stack_count"):
                    if _k in orig_cfg_all:
                        final_cfg[_k] = orig_cfg_all[_k]
            req("/editor/api/config", final_cfg, method="PUT")
else:
    print("skip  editor-driven lambda checks (pass --editor-password)")

print("\nALL PASS" if not failed else f"\n{len(failed)} FAILED: {', '.join(failed)}")
sys.exit(1 if failed else 0)
