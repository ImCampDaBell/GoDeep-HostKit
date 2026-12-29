"""AWS Lambda Invoke dispatcher for the Go Deep client.

The stock client talks to AWS Lambda through the AWS SDK for .NET
(AmazonLambdaClient.InvokeAsync). The mod rewrites the SDK's HTTP requests to
    POST <server>/2015-03-31/functions/<function>/invocations
where <function> is `g3_<name>` for the 33 account/world lambdas ($mb) and
plain names for the private-server lambdas.

Every Lambda function answers with an API-Gateway-style envelope:
    {"statusCode": 200, "body": "<JSON string>"}
The client parses `body` as JSON (`$jb.$Jb`). Application errors are reported
inside `body` as {"err_type": "...", "message": "..."} while statusCode stays
200; the client's `$Jb.Wj()` then returns the message.
"""
import json

import config
from handlers import account as HAccount
from handlers import bases as HBases
from handlers import inventory as HInv
from handlers import private_servers as HPS
from handlers import world as HWorld
from services import accounts as A

# g3_<name> -> handler(store, account, body) -> inner JSON value
LAMBDAS = {
    # $mb (33 names, in the client's field order)
    "fetchAccountDatas": HAccount.fetch_account_datas,
    "fetchBundle": HWorld.fetch_bundle,
    "fetchIsAlphaOpen": HWorld.fetch_is_alpha_open,
    "refreshGameSessionID": HWorld.refresh_game_session_id,
    "fetchGlobal": HWorld.fetch_global,
    "fetchAccountAchievementProgress": HAccount.fetch_achievement_progress,
    "progressAchievement": HAccount.progress_achievement,
    "redeemAchievement": HAccount.redeem_achievement,
    "convertCurrency": HAccount.convert_currency,
    "redeemFreeKit": HInv.redeem_free_kit,
    "fetchGlobalRotation": HWorld.fetch_global_rotation,
    "redeemGlobalRotationReward": HWorld.redeem_global_rotation_reward,
    "transferMultipleItems": HInv.transfer_multiple_items,
    "fetchContainer": HInv.fetch_container,
    "initializeClearOnLoadContainers": HInv.initialize_clear_on_load_containers,
    "transferEntireContainer": HInv.transfer_entire_container,
    "createDonation": HInv.create_donation,
    "acceptDonation": HInv.accept_donation,
    "useLootPool": HInv.use_loot_pool,
    "fetchAccountCollectedLootPools": HInv.fetch_collected_loot_pools,
    "fetchAccountBases": HBases.fetch_account_bases,
    "putBase": HBases.put_base,
    "putActiveCosmetics": HAccount.put_active_cosmetics,
    "questPurchaseCurrency": HAccount.quest_purchase_currency,
    "questPurchaseBundle": HAccount.quest_purchase_bundle,
    "fetchAccountBanStatus": HAccount.fetch_account_ban_status,
    "developerResetAccount": HAccount.developer_reset_account,
    "reportAccount": HAccount.report_account,
    "putPlayerStatus": HWorld.put_player_status,
    "fetchAccountPlayerStatuses": HWorld.fetch_account_player_statuses,
    "redeemGrindCurrency": HAccount.redeem_grind_currency,
    "purchaseResearchable": HWorld.purchase_researchable,
    "voicePatrolOnModerationAction": HWorld.voice_patrol_on_moderation_action,
    # private-server lambdas (plain names)
    "acceptPrivateServerInvite": HPS.accept_private_server_invite,
    "createPrivateServer": HPS.create_private_server,
    "deletePrivateServer": HPS.delete_private_server,
    "editPrivateServerProperties": HPS.edit_private_server_properties,
    "fetchAccountPrivateServerList": HPS.fetch_account_private_server_list,
    "fetchServerBases": HPS.fetch_server_bases,
    "inviteToPrivateServer": HPS.invite_to_private_server,
    "leavePrivateServer": HPS.leave_private_server,
    "removeFromPrivateServer": HPS.remove_from_private_server,
}

# These run before/without a valid current game session by design.
NO_SESSION_CHECK = {"refreshGameSessionID", "fetchGlobal", "fetchBundle", "fetchIsAlphaOpen"}


def _envelope(inner) -> dict:
    return {"statusCode": 200, "body": json.dumps(inner, separators=(",", ":"), ensure_ascii=False)}


def _err(code: str, message: str = "", **extra) -> dict:
    out = {"err_type": code, "message": message or code}
    out.update(extra)
    return _envelope(out)


def invoke(store, function_name: str, raw_body: bytes) -> dict:
    """Handles one Lambda invocation. Always returns an envelope dict."""
    name = function_name
    if name.startswith(config.GODEEP_LAMBDA_PREFIX):
        name = name[len(config.GODEEP_LAMBDA_PREFIX):]
    try:
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    handler = LAMBDAS.get(name)
    if handler is None:
        store.log("lambda", f"unknown lambda {function_name}", {"keys": sorted(body.keys())})
        return _envelope({})

    account_id = str(body.get("accountID") or "").strip()
    acc = A.get_account(store, account_id)
    if acc is None:
        if account_id:
            # A Lambda can arrive before questLogIntoAccount finished (or after
            # the DB was wiped). Create the account lazily so boot does not hang.
            acc, _ = A.ensure_account(store, account_id, str(body.get("oculusName") or ""))
        else:
            store.log("lambda", f"{name}: no accountID in request")
            return _err("NO_ACCOUNT_LOADED", "No account loaded")

    if name not in NO_SESSION_CHECK:
        stale = A.check_session(acc, body)
        if stale is not None:
            store.log("lambda", f"{name}: {stale.get('err_type')} for {account_id}")
            return _envelope(stale)

    try:
        inner = handler(store, acc, body)
    except Exception as e:  # keep the game alive: report a normal Lambda error
        store.log("lambda", f"{name}: EXCEPTION {type(e).__name__}: {e}", {"accountID": account_id})
        return _err("INTERNAL_ERROR", f"{type(e).__name__}: {e}")

    if name not in ("fetchGlobal", "fetchAccountDatas", "fetchBundle"):
        store.log("lambda", f"{name} ok ({account_id})")
    return _envelope(inner)
