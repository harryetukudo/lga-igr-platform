"""Digital payments only: bank branch, transfer, card, USSD, POS, direct debit, all straight into
government accounts. There is deliberately no 'cash' channel and no way for staff to record one.

Integration contract for banks, PSPs and aggregators (see docs/INTEGRATION.md):
  GET  /api/v1/providers/{code}/bills/{ref}   validate a reference before taking money
  POST /api/v1/providers/{code}/payments      notify a completed payment (idempotent)
Both are signed: X-IGR-Timestamp (unix seconds) and
X-IGR-Signature = hex(HMAC-SHA512(secret, timestamp + "." + (body or path))).
"""
import hashlib
import hmac
import time
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field

from .. import config
from ..db import Jsonb, all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import bill_ref_valid, err, mask_name, naira
from . import ledger, notify, receipts

router = APIRouter(tags=["payments"])


def sign(secret: str, ts: str, message: bytes) -> str:
    return hmac.new(secret.encode(), ts.encode() + b"." + message, hashlib.sha512).hexdigest()


def authenticate_client(conn, code: str, ts: str | None, sig: str | None, message: bytes) -> dict:
    client = one(conn, "SELECT * FROM api_clients WHERE code=%s AND active", (code,))
    if not client or not ts or not sig:
        raise err(401, "bad_client", "Unknown client or missing signature")
    try:
        skew = abs(time.time() - int(ts))
    except ValueError:
        raise err(401, "bad_timestamp", "Bad timestamp")
    if skew > config.WEBHOOK_MAX_SKEW_SECONDS:
        raise err(401, "stale", "Timestamp outside allowed window (replay protection)")
    if not hmac.compare_digest(sign(client["secret"], ts, message), sig):
        raise err(401, "bad_signature", "Signature mismatch")
    return client


class PaymentNotice(BaseModel):
    provider_ref: str = Field(min_length=3, max_length=100)
    channel: str
    bill_ref: str | None = None
    amount_kobo: int = Field(gt=0)
    paid_at: datetime
    payer_phone: str | None = None
    collecting_account: str | None = None


def _outstanding(conn, payer_id: int, first_bill_id: int | None = None):
    sql = """SELECT b.*, bb.balance_kobo FROM bills b JOIN bill_balances bb ON bb.bill_id=b.id
             WHERE b.payer_id=%s AND bb.balance_kobo > 0 ORDER BY (b.id = %s) DESC, b.due_date, b.id"""
    ledger.lock_bills(conn, [r["id"] for r in all_(conn, sql, (payer_id, first_bill_id or 0))])
    return all_(conn, sql, (payer_id, first_bill_id or 0))   # re-read now that we hold the locks


def allocate(conn, payment: dict, bills: list[dict], max_kobo: int | None = None, *, entry_type="PAYMENT",
             approval_id=None, user_id=None) -> list[dict]:
    """Apply a payment across bills in order, issuing a signed receipt per bill."""
    current = one(conn, "SELECT unapplied_kobo FROM payment_allocation WHERE id=%s", (payment["id"],))["unapplied_kobo"]
    remaining = current if max_kobo is None else min(current, max_kobo)
    out = []
    for b in bills:
        if remaining <= 0:
            break
        bal = ledger.bill_balance(conn, b["id"])["balance_kobo"]
        amt = min(remaining, bal)
        if amt <= 0:
            continue
        e = ledger.post(conn, entry_type, b["payer_id"], amt, bill_id=b["id"], payment_id=payment["id"],
                        approval_id=approval_id, user_id=user_id, memo=f"{payment['channel']} {payment['provider_ref']}")
        r = receipts.issue(conn, e, payment, b)
        out.append({"bill_ref": b["bill_ref"], "amount_kobo": amt, "receipt_no": r["receipt_no"]})
        remaining -= amt
        payer = one(conn, "SELECT phone, consent_sms FROM payers WHERE id=%s", (b["payer_id"],))
        phone = payer["phone"] or payment.get("payer_phone")
        if phone:
            notify.queue_sms(conn, phone, kind="receipt", payer_id=b["payer_id"], bill_id=b["id"],
                             body=f"Received {naira(amt)} for {b['bill_ref']}. Receipt {r['receipt_no']}. "
                                  f"Verify: {receipts.verify_url(conn, r)}")
    return out


def auto_apply(conn, payment: dict) -> dict:
    ref = (payment["bill_ref"] or "").strip().upper()
    bill = one(conn, "SELECT * FROM bills WHERE bill_ref=%s", (ref,)) if ref else None
    payer = None
    if bill:
        payer = bill["payer_id"]
    elif ref:
        p = one(conn, "SELECT id FROM payers WHERE payer_no=%s AND status='active'", (ref,))
        payer = p["id"] if p else None
    if payer is None:
        return {"status": "suspense", "reason": "reference not found", "allocations": []}
    allocs = allocate(conn, payment, _outstanding(conn, payer, bill["id"] if bill else None))
    left = one(conn, "SELECT unapplied_kobo FROM payment_allocation WHERE id=%s", (payment["id"],))["unapplied_kobo"]
    return {"status": "applied" if left == 0 else ("part_applied" if allocs else "suspense"),
            "reason": None if left == 0 else "overpayment or nothing outstanding",
            "allocations": allocs, "unapplied_kobo": left}


@router.post("/api/v1/providers/{code}/payments")
async def payment_notice(code: str, request: Request, x_igr_timestamp: str | None = Header(None),
                         x_igr_signature: str | None = Header(None), conn=Depends(get_conn)):
    raw = await request.body()
    client = authenticate_client(conn, code, x_igr_timestamp, x_igr_signature, raw)
    notice = PaymentNotice.model_validate_json(raw)
    allowed = set(setting(conn, "allowed_channels", []))
    if notice.channel not in allowed or notice.channel not in client["channels"]:
        raise err(422, "channel_not_allowed", f"Channel '{notice.channel}' not permitted for this client")
    row = one(conn, """INSERT INTO payments (client_id, provider_ref, channel, bill_ref, amount_kobo, paid_at,
                       payer_phone, collecting_account, raw)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (client_id, provider_ref) DO NOTHING RETURNING *""",
              (client["id"], notice.provider_ref, notice.channel, notice.bill_ref, notice.amount_kobo,
               notice.paid_at, notice.payer_phone, notice.collecting_account, Jsonb(notice.model_dump(mode="json"))))
    if not row:
        # Replay or retry: same answer as the first time, nothing applied twice.
        p = one(conn, "SELECT * FROM payments WHERE client_id=%s AND provider_ref=%s", (client["id"], notice.provider_ref))
        if p["amount_kobo"] != notice.amount_kobo or (p["bill_ref"] or "") != (notice.bill_ref or ""):
            audit(conn, client, "payment.conflicting_replay", "payment", p["id"], notice.model_dump(mode="json"))
            raise err(409, "conflicting_duplicate", "provider_ref already used with different details")
        recs = all_(conn, "SELECT receipt_no, amount_kobo FROM receipts WHERE payment_id=%s", (p["id"],))
        return {"duplicate": True, "payment_id": p["id"], "receipts": recs}
    result = auto_apply(conn, row)
    audit(conn, client, "payment.received", "payment", row["id"],
          {"amount_kobo": row["amount_kobo"], "bill_ref": row["bill_ref"], "status": result["status"]})
    return {"duplicate": False, "payment_id": row["id"], **result}


@router.get("/api/v1/providers/{code}/bills/{bill_ref}")
def validate_reference(code: str, bill_ref: str, request: Request, x_igr_timestamp: str | None = Header(None),
                       x_igr_signature: str | None = Header(None), conn=Depends(get_conn)):
    authenticate_client(conn, code, x_igr_timestamp, x_igr_signature, request.url.path.encode())
    ref = bill_ref.strip().upper()
    if ref.startswith("P"):
        p = one(conn, "SELECT id, name FROM payers WHERE payer_no=%s AND status='active'", (ref,))
        if not p:
            raise err(404, "not_found", "Unknown payer number")
        due = one(conn, "SELECT coalesce(sum(balance_kobo) FILTER (WHERE balance_kobo>0),0) AS d FROM bill_balances WHERE payer_id=%s", (p["id"],))["d"]
        return {"valid": True, "type": "payer", "reference": ref, "payer_name": mask_name(p["name"]), "amount_due_kobo": due}
    if not bill_ref_valid(ref):
        raise err(422, "bad_check_digit", "Reference is mistyped (check digit fails)")
    from .billing import bill_view
    b = bill_view(conn, ref)
    return {"valid": True, "type": "bill", "reference": ref, "payer_name": mask_name(b["payer_name"]),
            "item": b["item_name"], "amount_due_kobo": max(0, b["balance_kobo"]), "status": b["status"],
            "due_date": b["due_date"]}


@router.get("/api/v1/payments")
def list_payments(unapplied: bool = False, channel: str | None = None, limit: int = 100,
                  conn=Depends(get_conn), _: User = Depends(require("payment.read"))):
    return all_(conn, """SELECT pa.id, c.code AS provider, pa.provider_ref, pa.channel, pa.bill_ref, pa.amount_kobo,
                         pa.applied_kobo, pa.unapplied_kobo, pa.paid_at, pa.received_at,
                         EXISTS (SELECT 1 FROM recon_matches m WHERE m.payment_id=pa.id) AS settled
                         FROM payment_allocation pa JOIN api_clients c ON c.id=pa.client_id
                         WHERE (NOT %s OR pa.unapplied_kobo > 0) AND (%s::text IS NULL OR pa.channel=%s)
                         ORDER BY pa.id DESC LIMIT %s""", (unapplied, channel, channel, min(limit, 500)))


@router.get("/api/v1/payments/{payment_id}")
def get_payment(payment_id: int, conn=Depends(get_conn), _: User = Depends(require("payment.read"))):
    p = one(conn, "SELECT * FROM payment_allocation WHERE id=%s", (payment_id,))
    if not p:
        raise err(404, "not_found", "Payment not found")
    p["ledger"] = all_(conn, "SELECT * FROM ledger_entries WHERE payment_id=%s ORDER BY id", (payment_id,))
    p["receipts"] = all_(conn, "SELECT receipt_no, bill_id, amount_kobo FROM receipts WHERE payment_id=%s", (payment_id,))
    p["settlement"] = one(conn, """SELECT m.*, l.value_date, l.bank_ref FROM recon_matches m
                                   JOIN settlement_lines l ON l.id=m.line_id WHERE m.payment_id=%s""", (payment_id,))
    return p
