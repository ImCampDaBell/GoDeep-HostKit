"""Go Deep 0.1.7 self-host server.

Run with:  python -m uvicorn main:app --host 0.0.0.0 --port 8000
(start.bat / start.sh do this for you.)

The stock game talks to three AWS services; the modded client rewrites all of
them to this server:

  POST /questLogIntoAccount                          API Gateway (login)
  POST /2015-03-31/functions/<name>/invocations      Lambda ($mb g3_* + private servers)
  POST /  (X-Amz-Target: AWSCognitoIdentityService.*)  Cognito Identity (fake credentials)
  POST /  (form Action=...)                            STS (fake credentials, fallback)

Plus the host's web editor at /editor and a /health probe.
"""
import json
import os
import threading
import urllib.request

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

import config
from routers import aws_router, editor_router, lambda_router
from services import accounts as A
from services import defaults as D
from services.store import Store, init_schema

START_TIME = D.now_iso()

app = FastAPI(title="GoDeep-HostKit", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(editor_router.router)

HERE = os.path.dirname(os.path.abspath(__file__))
EDITOR_HTML = os.path.join(HERE, "static", "editor_ui.html")


def _seed(store: Store) -> None:
    """Insert defaults for anything missing. Never overwrites host edits."""
    for key, value in D.default_globals().items():
        if not store.exists("globals", key):
            store.put("globals", key, value)
    if not store.exists("config", "main"):
        store.put("config", "main", D.default_config())
    else:
        cfg = store.get("config", "main") or {}
        base = D.default_config()
        changed = False
        for k, v in base.items():
            if k not in cfg:
                cfg[k] = v
                changed = True
        if changed:
            store.put("config", "main", cfg)
    if not store.exists("config", "meta_iaps"):
        store.put("config", "meta_iaps", [])
    if not store.exists("config", "pending_messages"):
        store.put("config", "pending_messages", [])


@app.on_event("startup")
def _startup() -> None:
    store = Store(config.DB_PATH)
    init_schema(store)
    if config.SEED_WORLD:
        _seed(store)
    app.state.store = store
    updated = A.backfill_all_accounts(store)
    store.log("server", f"GoDeep-HostKit started on port {config.PORT} (db: {config.DB_PATH})"
              + (f", backfilled {updated} account(s)" if updated else ""))


@app.on_event("shutdown")
def _shutdown() -> None:
    store = getattr(app.state, "store", None)
    if store is not None:
        store.close()


def _notify_admin(store, message: str) -> None:
    url = config.ADMIN_DISCORD_WEBHOOK
    if not url:
        return

    def _send():
        try:
            data = json.dumps({"content": message[:1900]}).encode()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()


# ---- health / root -----------------------------------------------------------------
@app.get("/health")
async def health(request: Request):
    store = request.app.state.store
    return {
        "ok": True,
        "service": "godeep-hostkit",
        "version": "0.1.7",
        "startedAt": START_TIME,
        "accounts": store.count("accounts"),
        "time": D.now_iso(),
    }


@app.get("/")
async def root_info():
    return {
        "service": "GoDeep-HostKit",
        "game": "Go Deep 0.1.7",
        "health": "/health",
        "editor": "/editor",
    }


# ---- editor page -------------------------------------------------------------------------
@app.get("/editor", response_class=HTMLResponse)
@app.get("/editor/", response_class=HTMLResponse)
async def editor_page():
    try:
        with open(EDITOR_HTML, encoding="utf-8") as f:
            return HTMLResponse(f.read())
    except OSError:
        return HTMLResponse("<h1>GoDeep editor is missing static/editor_ui.html</h1>", status_code=500)


# ---- API Gateway: questLogIntoAccount -------------------------------------------------------
@app.post("/questLogIntoAccount")
async def quest_log_into_account(request: Request):
    store = request.app.state.store
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    result = A.do_login(store, body)
    if "account" in result:
        _notify_admin(store, f"[GoDeep] {result['account'].get('displayName')} ({result.get('accountID')}) logged in")
        # The 0.1.7 client reads login replies through $jb.$Jb: every field lookup goes
        # through $Jb.$Tj() = parsed["data"], so a successful API Gateway reply has to
        # be wrapped in {"data": ...}. Error replies ({"err_type": ...}) stay raw:
        # $Jb.$Uj reads err_type directly from the top-level node.
        return JSONResponse({"data": result})
    return JSONResponse(result)


# ---- AWS Lambda invoke --------------------------------------------------------------------------
def _lambda_name(function_name: str) -> str:
    """Accepts `g3_fetchGlobal`, full ARNs or `.../functions/<name>` paths."""
    name = function_name.strip("/")
    if ":" in name and name.startswith("arn:"):
        parts = name.split(":")
        name = parts[-1] if parts[-1] else (parts[-2] if len(parts) > 1 else name)
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return name


@app.post("/2015-03-31/functions/{function_name:path}/invocations")
async def lambda_invoke(request: Request, function_name: str):
    store = request.app.state.store
    raw = await request.body()
    name = _lambda_name(function_name)
    try:
        return JSONResponse(lambda_router.invoke(store, name, raw))
    except Exception as e:  # never bubble a 500 to the AWS SDK
        store.log("lambda", f"invoke {name}: {type(e).__name__}: {e}")
        return JSONResponse({"statusCode": 200, "body": json.dumps({"err_type": "INTERNAL_ERROR", "message": str(e)})})


# ---- root: Cognito Identity / STS / DynamoDB-less AWS JSON endpoints ------------------------------
@app.post("/")
async def aws_root(request: Request):
    store = request.app.state.store
    target = request.headers.get("x-amz-target", "")
    ctype = request.headers.get("content-type", "")
    raw = await request.body()
    if target.startswith("AWSCognitoIdentityService.") or target.startswith("AWSCognitoIdentity."):
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        reply = aws_router.handle_cognito(target, body if isinstance(body, dict) else {})
        return JSONResponse(reply, headers={"x-amzn-requestid": D.new_id(8)})
    if "x-www-form-urlencoded" in ctype or raw[:8] == b"Action=" or b"&Action=" in raw[:200]:
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items() if v}
        if not form and b"Action=" in raw:
            form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items() if v}
        xml = aws_router.handle_sts(form)
        return PlainTextResponse(xml, media_type="text/xml", headers={"x-amzn-requestid": D.new_id(8)})
    store.log("aws", f"unhandled root POST target={target!r} ctype={ctype!r} bytes={len(raw)}")
    return JSONResponse({})


# ---- catch-all: other API Gateway style direct calls ----------------------------------------------
@app.post("/{full_path:path}")
async def api_gateway_catch_all(request: Request, full_path: str):
    store = request.app.state.store
    raw = await request.body()
    # Some API Gateway style calls may directly hit a lambda name; support that.
    name = _lambda_name(full_path)
    if name in lambda_router.LAMBDAS:
        return JSONResponse(lambda_router.invoke(store, name, raw))
    store.log("api", f"unhandled POST /{full_path} ({len(raw)} bytes)", {"preview": raw[:300].decode("utf-8", "replace")})
    return JSONResponse({})
