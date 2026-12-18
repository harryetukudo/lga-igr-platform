"""Authentication, role-based access control and the audit trail."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import Jsonb, get_conn, one, setting
from .util import err

# ------------------------------------------------------------------ roles
# Separation of duties: whoever issues or requests something cannot approve it, and the
# system administrator manages accounts and settings but cannot touch money.
PERMISSIONS: dict[str, set[str]] = {
    "admin": {"user.admin", "settings.write", "revenue.read", "report.read", "device.admin"},
    "revenue_officer": {"payer.read", "payer.write", "asset.write", "bill.create", "revenue.read",
                        "revenue.request", "payment.read", "approval.request", "enforcement.run",
                        "objection.file", "report.read"},
    "supervisor": {"payer.read", "payer.write", "asset.write", "bill.create", "revenue.read",
                   "revenue.request", "revenue.write", "payment.read", "approval.request",
                   "approval.decide", "enforcement.run", "objection.file", "objection.decide",
                   "report.read", "device.admin"},
    "field_agent": {"payer.read", "payer.write", "asset.write", "bill.create", "revenue.read", "field.sync"},
    "finance": {"payment.read", "recon.run", "approval.request", "approval.decide", "report.read",
                "revenue.read", "payer.read"},
    "auditor": {"audit.read", "report.read", "payer.read", "payment.read", "revenue.read"},
}

# Which approvals each role may decide (on top of approval.decide).
APPROVAL_KINDS: dict[str, set[str]] = {
    "supervisor": {"waiver", "exemption", "rate", "reversal", "payer_merge"},
    "finance": {"allocation", "reversal"},
}

PBKDF2_ITER = 260_000


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, it, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), dk)
    except ValueError:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    hours = int(setting(conn, "session_hours", 10))
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s,%s,%s)",
                 (_token_hash(token), user_id, datetime.now(timezone.utc) + timedelta(hours=hours)))
    return token


def end_session(conn, token: str):
    conn.execute("DELETE FROM sessions WHERE token_hash=%s", (_token_hash(token),))


bearer = HTTPBearer(auto_error=False)


class User(dict):
    @property
    def id(self) -> int:
        return self["id"]

    def can(self, perm: str) -> bool:
        return perm in PERMISSIONS.get(self["role"], set())


def current_user(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer),
                 conn=Depends(get_conn)) -> User:
    if not cred:
        raise err(401, "unauthenticated", "Log in first")
    row = one(conn, """SELECT u.id, u.username, u.full_name, u.role, u.location_id
                       FROM sessions s JOIN users u ON u.id = s.user_id
                       WHERE s.token_hash=%s AND s.expires_at > now() AND u.active""",
              (_token_hash(cred.credentials),))
    if not row:
        raise err(401, "unauthenticated", "Session expired or invalid")
    user = User(row)
    request.state.user = user
    return user


def require(perm: str):
    def dep(user: User = Depends(current_user)) -> User:
        if not user.can(perm):
            raise err(403, "forbidden", f"Your role ({user['role']}) cannot do this ({perm})")
        return user
    return dep


# ------------------------------------------------------------------ audit
def audit(conn, actor, action: str, entity: str | None = None, entity_id=None,
          details: dict | None = None, ip: str | None = None):
    """Append to the hash-chained audit log. `actor` is a User, an api client code or a string."""
    if isinstance(actor, dict):
        actor_id, actor_name = actor.get("id"), actor.get("username") or actor.get("code")
        if "code" in actor:
            actor_id, actor_name = None, f"api:{actor['code']}"
    else:
        actor_id, actor_name = None, str(actor)
    conn.execute("""INSERT INTO audit_log (actor_id, actor, action, entity, entity_id, details, ip)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                 (actor_id, actor_name, action, entity, None if entity_id is None else str(entity_id),
                  Jsonb(details or {}), ip))


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
