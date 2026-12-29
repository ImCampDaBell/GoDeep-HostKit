"""Fake AWS Cognito Identity + STS endpoints.

The client's AWS SDK (CognitoAWSCredentials, used to sign Lambda InvokeAsync
calls) fetches temporary credentials before every Lambda call. Real AWS would
hand out scoped credentials from the Go Deep identity pool; here the host's
server just returns locally generated placeholder credentials. Nothing in the
Go Deep client verifies AWS signatures, so fake-but-well-formed values work.

Cognito Identity requests are POST / with header
    X-Amz-Target: AWSCognitoIdentityService.<Operation>
and a JSON body. STS requests are POST / with a form body Action=...
"""
import hashlib
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

import config


def _identity_id() -> str:
    # Stable guest identity for this server (not tied to a game account).
    digest = hashlib.sha256(("godeep-guest:" + config.GODEEP_COGNITO_POOL).encode()).hexdigest()
    return "us-west-1:" + str(uuid.UUID(digest[:32]))


def _creds():
    return {
        "AccessKeyId": "ASIA" + secrets.token_hex(8).upper(),
        "SecretKey": secrets.token_hex(20),
        "SessionToken": "FwoGZXIvYXdzE" + secrets.token_urlsafe(96),
        "Expiration": time.time() + 3600,
    }


def handle_cognito(target: str, body: dict) -> dict:
    op = target.split(".", 1)[1] if "." in target else target
    ident = str(body.get("IdentityId") or _identity_id())

    if op == "GetId":
        return {"IdentityId": _identity_id()}
    if op == "GetCredentialsForIdentity":
        return {"IdentityId": ident, "Credentials": _creds()}
    if op == "GetOpenIdToken":
        return {"IdentityId": ident, "Token": "eyJhbGciOiJub25lIn0." + secrets.token_urlsafe(48) + "."}
    if op == "GetOpenIdTokenForDeveloperIdentity":
        return {"IdentityId": ident, "Token": "eyJhbGciOiJub25lIn0." + secrets.token_urlsafe(48) + "."}
    if op == "DescribeIdentity":
        return {"IdentityId": ident, "Logins": [], "CreationDate": time.time() - 3600, "LastModifiedDate": time.time()}
    if op == "GetPrincipalTagAttributeMap":
        return {"IdentityPoolId": config.GODEEP_COGNITO_POOL, "IdentityProviderName": "cognito-identity.amazonaws.com",
                "UseDefaults": False, "PrincipalTags": {}}
    if op in ("ListIdentities",):
        return {"IdentityPoolId": config.GODEEP_COGNITO_POOL, "Identities": [{"IdentityId": _identity_id(), "Logins": [], "CreationDate": 0, "LastModifiedDate": 0}]}
    if op in ("LookupDeveloperIdentity",):
        return {"IdentityId": ident, "DeveloperUserIdentifierList": []}
    # Unknown operation: empty JSON object keeps the SDK happy.
    return {}


def _creds_xml(creds: dict) -> str:
    exp = datetime.fromtimestamp(creds["Expiration"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        "<Credentials>"
        f"<AccessKeyId>{escape(creds['AccessKeyId'])}</AccessKeyId>"
        f"<SecretAccessKey>{escape(creds['SecretKey'])}</SecretAccessKey>"
        f"<SessionToken>{escape(creds['SessionToken'])}</SessionToken>"
        f"<Expiration>{exp}</Expiration>"
        "</Credentials>"
    )


def handle_sts(form: dict) -> str:
    action = (form.get("Action") or "").strip()
    req_id = str(uuid.uuid4())
    creds = _creds()
    if action == "GetCallerIdentity":
        return (
            "<GetCallerIdentityResponse xmlns=\"https://sts.amazonaws.com/doc/2011-06-15/\">"
            "<GetCallerIdentityResult>"
            "<Arn>arn:aws:iam::123456789012:user/godeep-guest</Arn>"
            "<UserId>AIDAGODEEPSELFHOST01</UserId>"
            "<Account>123456789012</Account>"
            "</GetCallerIdentityResult>"
            f"<ResponseMetadata><RequestId>{req_id}</RequestId></ResponseMetadata>"
            "</GetCallerIdentityResponse>"
        )
    if action.startswith("AssumeRole"):
        subject = form.get("WebIdentityToken") or "godeep-guest"
        res_tag = "AssumeRoleWithWebIdentityResult" if "WebIdentity" in action else "AssumeRoleResult"
        resp_tag = "AssumeRoleWithWebIdentityResponse" if "WebIdentity" in action else "AssumeRoleResponse"
        extra = (
            "<Audience>cognito-identity.amazonaws.com</Audience>"
            "<Provider>cognito-identity.amazonaws.com</Provider>"
            f"<SubjectFromWebIdentityToken>{escape(str(subject))[:120]}</SubjectFromWebIdentityToken>"
            if "WebIdentity" in action else ""
        )
        return (
            f"<{resp_tag} xmlns=\"https://sts.amazonaws.com/doc/2011-06-15/\">"
            f"<{res_tag}>"
            f"{extra}"
            "<AssumedRoleUser>"
            "<Arn>arn:aws:sts::123456789012:assumed-role/godeep-guest/Guest</Arn>"
            "<AssumedRoleId>AROAGODEEPSELFHOST01:Guest</AssumedRoleId>"
            "</AssumedRoleUser>"
            f"{_creds_xml(creds)}"
            f"</{res_tag}>"
            f"<ResponseMetadata><RequestId>{req_id}</RequestId></ResponseMetadata>"
            f"</{resp_tag}>"
        )
    # GetSessionToken / GetFederationToken
    return (
        "<GetSessionTokenResponse xmlns=\"https://sts.amazonaws.com/doc/2011-06-15/\">"
        "<GetSessionTokenResult>"
        f"{_creds_xml(creds)}"
        "</GetSessionTokenResult>"
        f"<ResponseMetadata><RequestId>{req_id}</RequestId></ResponseMetadata>"
        "</GetSessionTokenResponse>"
    )
