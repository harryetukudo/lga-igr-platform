"""Users, sessions, settings and the audit trail."""
from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from ..db import Jsonb, all_, get_conn, one
from ..security import (PERMISSIONS, User, audit, bearer, check_password, client_ip, create_session,
                        current_user, end_session, hash_password, require)
from ..util import err

router = APIRouter(prefix="/api/v1", tags=["admin & audit"])

EDITABLE_SETTINGS = {"lga_name", "state_name", "require_tin_for_billing", "tin_pattern", "receipt_verify_base_url",
                     "reminder_days_before_due", "defaulter_days_after_due", "session_hours", "allowed_channels",
                     "unsettled_alert_days"}


@router.get("/public/info")
def public_info(conn=Depends(get_conn)):
    """Names shown on the sign-in screen and in the portal's header. No sign-in needed."""
    rows = {r["key"]: r["value"] for r in all_(conn, "SELECT key, value FROM settings WHERE key IN ('lga_name','state_name')")}
    return {"lga_name": rows.get("lga_name"), "state_name": rows.get("state_name")}


class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request, conn=Depends(get_conn)):
    u = one(conn, "SELECT * FROM users WHERE username=%s AND active", (body.username,))
    if not u or not check_password(body.password, u["password_hash"]):
        audit(conn, f"login:{body.username}", "auth.failed", ip=client_ip(request))
        raise err(401, "bad_credentials", "Wrong username or password")
    token = create_session(conn, u["id"])
    audit(conn, u, "auth.login", ip=client_ip(request))
    return {"token": token, "user": {k: u[k] for k in ("id", "username", "full_name", "role", "location_id")},
            "permissions": sorted(PERMISSIONS[u["role"]])}


@router.post("/auth/logout")
def logout(cred: HTTPAuthorizationCredentials = Depends(bearer), conn=Depends(get_conn), user: User = Depends(current_user)):
    end_session(conn, cred.credentials)
    audit(conn, user, "auth.logout")
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return {**user, "permissions": sorted(PERMISSIONS[user["role"]])}


class UserIn(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9_.]{3,40}$")
    full_name: str
    password: str = Field(min_length=10)
    role: str = Field(pattern="^(admin|revenue_officer|supervisor|field_agent|finance|auditor)$")
    location_id: int | None = None


@router.post("/users", status_code=201)
def create_user(body: UserIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("user.admin"))):
    row = one(conn, """INSERT INTO users (username, full_name, password_hash, role, location_id)
                       VALUES (%s,%s,%s,%s,%s) ON CONFLICT (username) DO NOTHING
                       RETURNING id, username, full_name, role, location_id, active""",
              (body.username, body.full_name, hash_password(body.password), body.role, body.location_id))
    if not row:
        raise err(409, "duplicate", "Username taken")
    audit(conn, user, "user.create", "user", row["id"], {"username": body.username, "role": body.role}, client_ip(request))
    return row


@router.get("/users")
def list_users(conn=Depends(get_conn), _: User = Depends(require("user.admin"))):
    return all_(conn, "SELECT id, username, full_name, role, location_id, active, created_at FROM users ORDER BY id")


@router.post("/users/{user_id}/deactivate")
def deactivate(user_id: int, request: Request, conn=Depends(get_conn), user: User = Depends(require("user.admin"))):
    if user_id == user.id:
        raise err(409, "self", "You cannot deactivate yourself")
    conn.execute("UPDATE users SET active=false WHERE id=%s", (user_id,))
    conn.execute("DELETE FROM sessions WHERE user_id=%s", (user_id,))
    audit(conn, user, "user.deactivate", "user", user_id, ip=client_ip(request))
    return {"ok": True}


@router.get("/settings")
def get_settings(conn=Depends(get_conn), _: User = Depends(current_user)):
    return {r["key"]: r["value"] for r in all_(conn, "SELECT key, value FROM settings ORDER BY key")}


@router.put("/settings/{key}")
def put_setting(key: str, value: dict, request: Request, conn=Depends(get_conn), user: User = Depends(require("settings.write"))):
    """Body: {"value": <json>}"""
    if key not in EDITABLE_SETTINGS or "value" not in value:
        raise err(422, "bad_setting", "Unknown setting or missing value")
    old = one(conn, "SELECT value FROM settings WHERE key=%s", (key,))
    conn.execute("""INSERT INTO settings (key, value) VALUES (%s,%s)
                    ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""", (key, Jsonb(value["value"])))
    audit(conn, user, "settings.update", "setting", key, {"from": old and old["value"], "to": value["value"]}, client_ip(request))
    return {"key": key, "value": value["value"]}


@router.get("/audit")
def audit_trail(entity: str | None = None, entity_id: str | None = None, actor: str | None = None, limit: int = 200,
                conn=Depends(get_conn), _: User = Depends(require("audit.read"))):
    return all_(conn, """SELECT * FROM audit_log WHERE (%s::text IS NULL OR entity=%s)
                         AND (%s::text IS NULL OR entity_id=%s) AND (%s::text IS NULL OR actor=%s)
                         ORDER BY id DESC LIMIT %s""", (entity, entity, entity_id, entity_id, actor, actor, min(limit, 1000)))


@router.get("/audit/verify")
def verify(conn=Depends(get_conn), user: User = Depends(require("audit.read"))):
    """Recompute both hash chains. Publish or countersign the head hashes daily (e.g. in the
    auditor's minutes): anyone holding an old head hash can later prove nothing before it changed."""
    out = {}
    for t in ("ledger_entries", "audit_log"):
        r = one(conn, "SELECT * FROM verify_chain(%s)", (t,))
        out[t] = {"rows_checked": r["rows_checked"], "intact": r["first_bad_id"] is None,
                  "first_bad_id": r["first_bad_id"], "head_hash": r["head_hash"]}
    audit(conn, user, "audit.verify", details={t: v["intact"] for t, v in out.items()})
    return out


class ClientIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]{3,40}$")
    name: str
    channels: list[str]


@router.post("/api-clients", status_code=201)
def create_client(body: ClientIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("user.admin"))):
    """Onboard a bank/PSP/aggregator. The secret is shown once; send it to them out of band."""
    import secrets as _s
    bad = set(body.channels) - {"bank_branch", "transfer", "card", "ussd", "pos", "direct_debit"}
    if bad:
        raise err(422, "bad_channel", f"Not allowed: {sorted(bad)}")
    secret = _s.token_urlsafe(40)
    row = one(conn, """INSERT INTO api_clients (code, name, secret, channels) VALUES (%s,%s,%s,%s)
                       ON CONFLICT (code) DO NOTHING RETURNING id, code, name, channels""",
              (body.code, body.name, secret, body.channels))
    if not row:
        raise err(409, "duplicate", "Client code taken")
    audit(conn, user, "api_client.create", "api_client", row["id"], body.model_dump(), client_ip(request))
    return {**row, "secret": secret}
