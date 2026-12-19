"""Maker-checker controls. Anything that reduces what a payer owes, moves money between bills,
or changes a rate is a *request* until a second, authorised person approves it. The database
itself rejects an approval decided by the same user who asked for it."""
from datetime import date

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..db import Jsonb, all_, get_conn, one
from ..security import APPROVAL_KINDS, User, audit, client_ip, require
from ..util import err, naira
from . import ledger, revenue

router = APIRouter(prefix="/api/v1/approvals", tags=["controls: approvals"])

KIND_REQUEST_PERM = {"waiver": "approval.request", "exemption": "approval.request", "rate": "revenue.request",
                     "reversal": "approval.request", "allocation": "approval.request",
                     "payer_merge": "payer.write"}


class ApprovalIn(BaseModel):
    kind: str = Field(pattern="^(waiver|exemption|rate|reversal|allocation|payer_merge)$")
    payload: dict
    reason: str = Field(min_length=10, max_length=2000)


class Decision(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


def _validate(conn, kind: str, p: dict):
    """Fail early, at request time, on anything that could never be executed."""
    if kind == "waiver":
        b = one(conn, "SELECT bill_id, balance_kobo FROM bill_balances WHERE bill_ref=%s", (p.get("bill_ref"),))
        if not b:
            raise err(404, "not_found", "Bill not found")
        if not 0 < int(p.get("amount_kobo", 0)) <= b["balance_kobo"]:
            raise err(422, "bad_amount", "Waiver must be positive and not exceed the balance")
    elif kind == "reversal":
        e = one(conn, "SELECT * FROM ledger_entries WHERE id=%s", (p.get("ledger_entry_id"),))
        if not e or e["entry_type"] == "REVERSAL":
            raise err(422, "bad_entry", "Entry not found or not reversible")
    elif kind == "allocation":
        pa = one(conn, "SELECT unapplied_kobo FROM payment_allocation WHERE id=%s", (p.get("payment_id"),))
        if not pa or pa["unapplied_kobo"] <= 0:
            raise err(422, "nothing_unapplied", "Payment has no unapplied amount")
        if not one(conn, "SELECT 1 FROM bills WHERE bill_ref=%s", (p.get("bill_ref"),)):
            raise err(404, "not_found", "Bill not found")
    elif kind == "rate":
        for k in ("item_code", "valid_from", "legal_reference"):
            if not p.get(k):
                raise err(422, "missing", f"Rate change needs {k}")
        if date.fromisoformat(p["valid_from"]) < date.today():
            raise err(422, "backdated", "Rates cannot be backdated")
        if p.get("amount_kobo") is None and p.get("rate_bp") is None:
            raise err(422, "missing", "Give amount_kobo or rate_bp")
    elif kind == "exemption":
        for k in ("item_code", "percent_bp", "valid_from"):
            if p.get(k) is None:
                raise err(422, "missing", f"Exemption needs {k}")
    elif kind == "payer_merge":
        if p.get("from_payer_id") == p.get("into_payer_id"):
            raise err(422, "bad_merge", "Cannot merge a payer into itself")


def request_approval(conn, user: dict, kind: str, payload: dict, reason: str, ip=None) -> dict:
    _validate(conn, kind, payload)
    row = one(conn, """INSERT INTO approval_requests (kind, payload, reason, requested_by)
                       VALUES (%s,%s,%s,%s) RETURNING *""", (kind, Jsonb(payload), reason, user["id"]))
    audit(conn, user, "approval.request", "approval", row["id"], {"kind": kind, "payload": payload}, ip)
    return row


def _execute(conn, req: dict, approver: User) -> dict:
    p, k = req["payload"], req["kind"]
    if k == "waiver":
        b = one(conn, "SELECT * FROM bills WHERE bill_ref=%s", (p["bill_ref"],))
        ledger.lock_bills(conn, [b["id"]])
        bal = ledger.bill_balance(conn, b["id"])["balance_kobo"]
        amt = int(p["amount_kobo"])
        if amt > bal:
            raise err(409, "balance_changed", "Balance is now lower than the waiver; request again")
        e = ledger.post(conn, "WAIVER", b["payer_id"], amt, bill_id=b["id"], approval_id=req["id"],
                        user_id=approver.id, memo=req["reason"][:200])
        return {"ledger_entry_id": e["id"]}
    if k == "reversal":
        e = ledger.reverse(conn, int(p["ledger_entry_id"]), memo=req["reason"][:200], approval_id=req["id"],
                           user_id=approver.id)
        return {"ledger_entry_id": e["id"]}
    if k == "allocation":
        from .payments import allocate
        pay = one(conn, "SELECT * FROM payments WHERE id=%s", (p["payment_id"],))
        bill = one(conn, "SELECT * FROM bills WHERE bill_ref=%s", (p["bill_ref"],))
        ledger.lock_bills(conn, [bill["id"]])
        allocs = allocate(conn, pay, [bill], p.get("amount_kobo"), entry_type="ALLOCATION",
                          approval_id=req["id"], user_id=approver.id)
        if not allocs:
            raise err(409, "nothing_allocated", "Bill has no balance or payment has nothing unapplied")
        return {"allocations": allocs}
    if k == "rate":
        r = revenue.apply_rate(conn, p, req["requested_by"], approver.id)
        return {"rate_id": r["id"]}
    if k == "exemption":
        r = revenue.apply_exemption(conn, p, req["requested_by"], approver.id)
        return {"exemption_id": r["id"]}
    if k == "payer_merge":
        conn.execute("UPDATE payers SET status='merged', merged_into=%s WHERE id=%s AND status='active'",
                     (p["into_payer_id"], p["from_payer_id"]))
        return {"merged": p["from_payer_id"], "into": p["into_payer_id"]}
    raise err(400, "bad_kind", k)


@router.post("", status_code=201)
def create(body: ApprovalIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("payer.read"))):
    perm = KIND_REQUEST_PERM[body.kind]
    if not user.can(perm):
        raise err(403, "forbidden", f"Your role cannot request a {body.kind}")
    return request_approval(conn, user, body.kind, body.payload, body.reason, client_ip(request))


def describe(conn, kind: str, p: dict) -> str:
    """One line a supervisor can read before deciding, e.g. 'Waive NGN 500.00 on bill LG26-...'."""
    if kind == "waiver":
        return f"Waive {naira(p.get('amount_kobo'))} on bill {p.get('bill_ref')}"
    if kind == "reversal":
        e = one(conn, """SELECT e.entry_type, e.amount_kobo, b.bill_ref FROM ledger_entries e
                         LEFT JOIN bills b ON b.id=e.bill_id WHERE e.id=%s""", (p.get("ledger_entry_id"),))
        if not e:
            return f"Reverse ledger entry #{p.get('ledger_entry_id')}"
        on = f" on bill {e['bill_ref']}" if e["bill_ref"] else ""
        return f"Reverse ledger entry #{p.get('ledger_entry_id')}: {e['entry_type'].lower()} of {naira(abs(e['amount_kobo']))}{on}"
    if kind == "allocation":
        pa = one(conn, """SELECT p.provider_ref, a.unapplied_kobo FROM payments p
                          JOIN payment_allocation a ON a.id=p.id WHERE p.id=%s""", (p.get("payment_id"),))
        what = f"{naira(pa['unapplied_kobo'])} from payment {pa['provider_ref']}" if pa else f"payment #{p.get('payment_id')}"
        return f"Allocate {what} to bill {p.get('bill_ref')}"
    if kind == "rate":
        amount = (f"{p['rate_bp'] / 100:.2f}% of value" if p.get("rate_bp") is not None
                  else naira(p.get("amount_kobo")))
        return f"New rate for {p.get('item_code')}: {amount}, from {p.get('valid_from')} ({p.get('legal_reference')})"
    if kind == "exemption":
        whom = f"payer #{p['payer_id']}" if p.get("payer_id") else f"asset #{p.get('asset_id')}"
        return f"Exempt {whom} from {int(p.get('percent_bp', 0)) / 100:g}% of {p.get('item_code')}, from {p.get('valid_from')}"
    if kind == "payer_merge":
        return f"Merge payer #{p.get('from_payer_id')} into payer #{p.get('into_payer_id')}"
    return kind


@router.get("")
def list_requests(status: str = "pending", conn=Depends(get_conn), _: User = Depends(require("report.read"))):
    rows = all_(conn, """SELECT a.*, ru.full_name AS requested_by_name, du.full_name AS decided_by_name
                         FROM approval_requests a JOIN users ru ON ru.id=a.requested_by
                         LEFT JOIN users du ON du.id=a.decided_by
                         WHERE (%s='all' OR a.status=%s) ORDER BY a.id DESC LIMIT 200""", (status, status))
    for r in rows:
        r["summary"] = describe(conn, r["kind"], r["payload"])
    return rows


def _load_for_decision(conn, approval_id: int, user: User) -> dict:
    req = one(conn, "SELECT * FROM approval_requests WHERE id=%s FOR UPDATE", (approval_id,))
    if not req:
        raise err(404, "not_found", "Approval request not found")
    if req["status"] != "pending":
        raise err(409, "already_decided", f"Already {req['status']}")
    if req["requested_by"] == user.id:
        raise err(403, "same_person", "You cannot decide your own request (two-person rule)")
    if req["kind"] not in APPROVAL_KINDS.get(user["role"], set()):
        raise err(403, "forbidden", f"Your role cannot decide {req['kind']} requests")
    return req


@router.post("/{approval_id}/approve")
def approve(approval_id: int, body: Decision, request: Request, conn=Depends(get_conn),
            user: User = Depends(require("approval.decide"))):
    req = _load_for_decision(conn, approval_id, user)
    result = _execute(conn, req, user)
    row = one(conn, """UPDATE approval_requests SET status='approved', decided_by=%s, decided_at=now(),
                       decision_note=%s, result=%s WHERE id=%s RETURNING *""",
              (user.id, body.note, Jsonb(result), approval_id))
    audit(conn, user, "approval.approve", "approval", approval_id, {"kind": req["kind"], "result": result},
          client_ip(request))
    return row


@router.post("/{approval_id}/reject")
def reject(approval_id: int, body: Decision, request: Request, conn=Depends(get_conn),
           user: User = Depends(require("approval.decide"))):
    req = _load_for_decision(conn, approval_id, user)
    row = one(conn, """UPDATE approval_requests SET status='rejected', decided_by=%s, decided_at=now(),
                       decision_note=%s WHERE id=%s RETURNING *""", (user.id, body.note, approval_id))
    audit(conn, user, "approval.reject", "approval", approval_id, {"kind": req["kind"]}, client_ip(request))
    return row
