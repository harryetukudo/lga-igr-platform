"""Enforcement: defaulter lists, reminders, penalties, demand notices, objections and appeals.
An open objection pauses penalties and escalation on that bill: the payer's right to dispute
is respected before enforcement."""
from datetime import date

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..db import all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import err, mul_bp, naira
from . import approvals, ledger, notify

router = APIRouter(prefix="/api/v1/enforcement", tags=["enforcement"])
obj_router = APIRouter(prefix="/api/v1/objections", tags=["objections & appeals"])


def defaulters_query(conn, as_of: date, location_id=None, item_code=None, min_days=0):
    return all_(conn, """SELECT b.id AS bill_id, b.bill_ref, b.due_date, (%s::date - b.due_date) AS days_overdue,
                         bb.balance_kobo, i.code AS item_code, i.name AS item_name,
                         p.id AS payer_id, p.payer_no, p.name AS payer_name, p.phone, p.location_id,
                         (SELECT action FROM enforcement_actions e WHERE e.bill_id=b.id ORDER BY e.id DESC LIMIT 1) AS last_action,
                         (SELECT count(*) FROM enforcement_actions e WHERE e.bill_id=b.id AND e.action='reminder') AS reminders
                         FROM bills b JOIN bill_balances bb ON bb.bill_id=b.id
                         JOIN payers p ON p.id=b.payer_id JOIN revenue_items i ON i.id=b.item_id
                         WHERE bb.balance_kobo > 0 AND b.due_date < %s::date - %s
                           AND NOT EXISTS (SELECT 1 FROM objections o WHERE o.bill_id=b.id AND o.status='open')
                           AND (%s::bigint IS NULL OR p.location_id=%s) AND (%s::text IS NULL OR i.code=%s)
                         ORDER BY bb.balance_kobo DESC""",
                (as_of, as_of, min_days, location_id, location_id, item_code, item_code))


@router.get("/defaulters")
def defaulters(location_id: int | None = None, item_code: str | None = None, min_days: int = 0,
               conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    rows = defaulters_query(conn, date.today(), location_id, item_code, min_days)
    return {"count": len(rows), "total_kobo": sum(r["balance_kobo"] for r in rows), "defaulters": rows}


class RunIn(BaseModel):
    as_of: date | None = None


@router.post("/reminders")
def send_reminders(body: RunIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("enforcement.run"))):
    """SMS bills due within N days and overdue bills; at most one reminder per bill per day."""
    as_of = body.as_of or date.today()
    ahead = int(setting(conn, "reminder_days_before_due", 3))
    rows = all_(conn, """SELECT b.id, b.bill_ref, b.due_date, bb.balance_kobo, p.id AS payer_id, p.phone, i.name AS item
                         FROM bills b JOIN bill_balances bb ON bb.bill_id=b.id JOIN payers p ON p.id=b.payer_id
                         JOIN revenue_items i ON i.id=b.item_id
                         WHERE bb.balance_kobo>0 AND b.due_date <= %s::date + %s AND p.phone IS NOT NULL AND p.consent_sms
                           AND NOT EXISTS (SELECT 1 FROM objections o WHERE o.bill_id=b.id AND o.status='open')
                           AND NOT EXISTS (SELECT 1 FROM enforcement_actions e WHERE e.bill_id=b.id
                                           AND e.action='reminder' AND e.created_at::date = %s::date)""",
                (as_of, ahead, as_of))
    lga = setting(conn, "lga_name")
    for r in rows:
        when = "is overdue since" if r["due_date"] < as_of else "is due"
        notify.queue_sms(conn, r["phone"], kind="reminder", payer_id=r["payer_id"], bill_id=r["id"],
                         body=f"{lga}: {r['item']} {naira(r['balance_kobo'])} ref {r['bill_ref']} {when} "
                              f"{r['due_date']:%d %b}. Pay at bank/USSD/POS with the ref. To dispute, reply or visit the office.")
        conn.execute("INSERT INTO enforcement_actions (bill_id, action, created_by, created_at) VALUES (%s,'reminder',%s,%s)",
                     (r["id"], user.id, as_of))
    audit(conn, user, "enforcement.reminders", details={"count": len(rows), "as_of": str(as_of)}, ip=client_ip(request))
    return {"reminders_queued": len(rows)}


def run_penalties(conn, as_of: date, user_id=None) -> dict:
    """Bring each overdue bill's penalty up to what the rate rules say is due as of `as_of`.
    Idempotent: re-running on the same day posts nothing new."""
    rows = all_(conn, """SELECT b.*, r.penalty_bp_per_month, r.penalty_grace_days, r.penalty_cap_bp, bb.balance_kobo
                         FROM bills b JOIN rates r ON r.id=b.rate_id JOIN bill_balances bb ON bb.bill_id=b.id
                         WHERE bb.balance_kobo > 0 AND r.penalty_bp_per_month > 0
                           AND b.due_date + r.penalty_grace_days < %s
                           AND NOT EXISTS (SELECT 1 FROM objections o WHERE o.bill_id=b.id AND o.status='open')""",
                (as_of,))
    ledger.lock_bills(conn, [b["id"] for b in rows])
    posted, total = 0, 0
    for b in rows:
        if ledger.bill_balance(conn, b["id"])["balance_kobo"] <= 0:
            continue                                  # paid while we waited for the lock
        late_days = (as_of - b["due_date"]).days - b["penalty_grace_days"]
        months = -(-late_days // 30)                      # started months, rounded up
        target = min(mul_bp(b["amount_kobo"], b["penalty_bp_per_month"] * months),
                     mul_bp(b["amount_kobo"], b["penalty_cap_bp"]))
        so_far = one(conn, """SELECT coalesce(sum(l.amount_kobo),0) AS s FROM ledger_entries l
                              LEFT JOIN ledger_entries o ON o.id=l.reverses_entry_id
                              WHERE l.bill_id=%s AND (l.entry_type='PENALTY' OR o.entry_type='PENALTY')""",
                     (b["id"],))["s"]
        so_far = int(so_far)
        if target > so_far:
            ledger.post(conn, "PENALTY", b["payer_id"], target - so_far, bill_id=b["id"], user_id=user_id,
                        memo=f"Late penalty, {months} month(s) as of {as_of}")
            conn.execute("INSERT INTO enforcement_actions (bill_id, action, note, created_by) VALUES (%s,'penalty_applied',%s,%s)",
                         (b["id"], f"{target - so_far} kobo", user_id))
            posted += 1
            total += target - so_far
    return {"bills_penalised": posted, "penalty_total_kobo": total}


@router.post("/penalties")
def penalties(body: RunIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("enforcement.run"))):
    res = run_penalties(conn, body.as_of or date.today(), user.id)
    audit(conn, user, "enforcement.penalties", details=res, ip=client_ip(request))
    return res


class NoticeIn(BaseModel):
    bill_ref: str
    action: str = Field(pattern="^(demand_notice|final_notice|referred_to_legal)$")
    note: str | None = None


ESCALATION = ["reminder", "demand_notice", "final_notice", "referred_to_legal"]


@router.post("/notices", status_code=201)
def notice(body: NoticeIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("enforcement.run"))):
    b = one(conn, "SELECT b.*, bb.balance_kobo FROM bills b JOIN bill_balances bb ON bb.bill_id=b.id WHERE b.bill_ref=%s",
            (body.bill_ref,))
    if not b:
        raise err(404, "not_found", "Bill not found")
    if b["balance_kobo"] <= 0:
        raise err(409, "nothing_due", "Bill is settled")
    if one(conn, "SELECT 1 FROM objections WHERE bill_id=%s AND status='open'", (b["id"],)):
        raise err(409, "under_objection", "Enforcement is paused while an objection is open")
    done = {r["action"] for r in all_(conn, "SELECT action FROM enforcement_actions WHERE bill_id=%s", (b["id"],))}
    prev = ESCALATION[ESCALATION.index(body.action) - 1]
    if prev not in done:
        raise err(409, "skip_step", f"Issue a {prev.replace('_', ' ')} first")
    row = one(conn, "INSERT INTO enforcement_actions (bill_id, action, note, created_by) VALUES (%s,%s,%s,%s) RETURNING *",
              (b["id"], body.action, body.note, user.id))
    audit(conn, user, f"enforcement.{body.action}", "bill", b["id"], {"bill_ref": body.bill_ref}, client_ip(request))
    return row


# ------------------------------------------------------------------ objections & appeals
class ObjectionIn(BaseModel):
    bill_ref: str
    grounds: str = Field(min_length=10, max_length=4000)


def file_objection(conn, bill_ref: str, grounds: str, via: str, actor, ip=None, parent_id=None):
    b = one(conn, "SELECT * FROM bills WHERE bill_ref=%s", (bill_ref,))
    if not b:
        raise err(404, "not_found", "Bill not found")
    if one(conn, "SELECT 1 FROM objections WHERE bill_id=%s AND status='open'", (b["id"],)):
        raise err(409, "already_open", "An objection on this bill is already open")
    row = one(conn, """INSERT INTO objections (bill_id, payer_id, grounds, stage, filed_via, parent_id)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
              (b["id"], b["payer_id"], grounds, "appeal" if parent_id else "objection", via, parent_id))
    audit(conn, actor, "objection.file", "objection", row["id"], {"bill_ref": bill_ref, "via": via}, ip)
    return row


@obj_router.post("", status_code=201)
def post_objection(body: ObjectionIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("objection.file"))):
    return file_objection(conn, body.bill_ref, body.grounds, "office", user, client_ip(request))


@obj_router.get("")
def list_objections(status: str = "open", conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    return all_(conn, """SELECT o.*, b.bill_ref, bb.balance_kobo, p.name AS payer_name FROM objections o
                         JOIN bills b ON b.id=o.bill_id JOIN bill_balances bb ON bb.bill_id=b.id
                         JOIN payers p ON p.id=o.payer_id WHERE (%s='all' OR o.status=%s) ORDER BY o.id""",
                (status, status))


class ObjectionDecision(BaseModel):
    status: str = Field(pattern="^(upheld|partly_upheld|dismissed|withdrawn)$")
    decision: str = Field(min_length=10)
    relief_kobo: int = Field(0, ge=0)


@obj_router.post("/{objection_id}/decide")
def decide(objection_id: int, body: ObjectionDecision, request: Request, conn=Depends(get_conn),
           user: User = Depends(require("objection.decide"))):
    o = one(conn, "SELECT o.*, b.bill_ref FROM objections o JOIN bills b ON b.id=o.bill_id WHERE o.id=%s FOR UPDATE OF o",
            (objection_id,))
    if not o or o["status"] != "open":
        raise err(409, "not_open", "Objection not found or already decided")
    if body.status in ("upheld", "partly_upheld") and body.relief_kobo <= 0:
        raise err(422, "relief_needed", "State the relief (amount to waive) for an upheld objection")
    approval = None
    if body.relief_kobo > 0:
        # The decision grants relief; the money effect still needs a second person (checker).
        approval = approvals.request_approval(conn, user, "waiver",
                                              {"bill_ref": o["bill_ref"], "amount_kobo": body.relief_kobo,
                                               "objection_id": objection_id},
                                              f"Objection #{objection_id} {body.status}: {body.decision}")
    row = one(conn, """UPDATE objections SET status=%s, decision=%s, decided_by=%s, decided_at=now()
                       WHERE id=%s RETURNING *""", (body.status, body.decision, user.id, objection_id))
    audit(conn, user, "objection.decide", "objection", objection_id,
          {"status": body.status, "relief_kobo": body.relief_kobo}, client_ip(request))
    return {**row, "waiver_approval_id": approval["id"] if approval else None}


class AppealIn(BaseModel):
    grounds: str = Field(min_length=10)


@obj_router.post("/{objection_id}/appeal", status_code=201)
def appeal(objection_id: int, body: AppealIn, request: Request, conn=Depends(get_conn),
           user: User = Depends(require("objection.file"))):
    o = one(conn, "SELECT o.*, b.bill_ref FROM objections o JOIN bills b ON b.id=o.bill_id WHERE o.id=%s", (objection_id,))
    if not o or o["status"] not in ("dismissed", "partly_upheld"):
        raise err(409, "not_appealable", "Only dismissed or partly upheld objections can be appealed")
    return file_objection(conn, o["bill_ref"], body.grounds, "office", user, client_ip(request), parent_id=objection_id)
