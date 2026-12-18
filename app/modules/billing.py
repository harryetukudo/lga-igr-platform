"""Assessment and billing. Every bill gets a unique payment reference with a check digit.
Bills are immutable; corrections are reversals plus a new bill, and the old one stays visible."""
import calendar
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..db import Jsonb, all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import err, make_bill_ref, naira
from . import ledger, notify, revenue

router = APIRouter(prefix="/api/v1/bills", tags=["assessment & billing"])


class BillIn(BaseModel):
    payer_id: int
    item_code: str
    asset_id: int | None = None
    period_start: date
    days: int = Field(1, ge=1, le=31)        # daily items only: number of days covered
    units: float = Field(1, gt=0)
    client_uuid: uuid.UUID | None = None
    notify: bool = True


def period_for(freq: str, start: date, days: int) -> tuple[date, date]:
    if freq == "daily":
        return start, start + timedelta(days=days - 1)
    if freq == "monthly":
        return start.replace(day=1), start.replace(day=calendar.monthrange(start.year, start.month)[1])
    if freq == "quarterly":
        q0 = (start.month - 1) // 3 * 3 + 1
        s = date(start.year, q0, 1)
        e_month = q0 + 2
        return s, date(start.year, e_month, calendar.monthrange(start.year, e_month)[1])
    if freq == "annual":
        return date(start.year, 1, 1), date(start.year, 12, 31)
    return start, start


def issue_bill(conn, body: BillIn, user: dict, ip=None) -> dict:
    if body.client_uuid:
        existing = one(conn, "SELECT * FROM bills WHERE client_uuid=%s", (body.client_uuid,))
        if existing:
            return existing
    item = one(conn, "SELECT * FROM revenue_items WHERE code=%s AND active", (body.item_code,))
    if not item:
        raise err(404, "bad_item", "Unknown or inactive revenue item")
    payer = one(conn, "SELECT * FROM payers WHERE id=%s AND status='active'", (body.payer_id,))
    if not payer:
        raise err(404, "not_found", "Payer not found or not active")
    if setting(conn, "require_tin_for_billing") and not payer["tin"]:
        raise err(422, "tin_required", "This payer has no Tax ID. Capture it before billing.")
    asset = None
    if item["asset_type"]:
        if not body.asset_id:
            raise err(422, "asset_required", f"{item['code']} must be billed against a {item['asset_type']}")
        asset = one(conn, "SELECT * FROM assets WHERE id=%s AND active", (body.asset_id,))
        if not asset or asset["payer_id"] != payer["id"] or asset["asset_type"] != item["asset_type"]:
            raise err(422, "bad_asset", "Asset does not belong to this payer or is the wrong type")
    p_start, p_end = period_for(item["frequency"], body.period_start, body.days)
    dup = one(conn, """SELECT bill_ref FROM bills WHERE payer_id=%s AND coalesce(asset_id,0)=coalesce(%s,0)
                       AND item_id=%s AND period_start=%s""", (payer["id"], body.asset_id, item["id"], p_start))
    if dup:
        raise err(409, "duplicate_bill", "Already billed for this period", bill_ref=dup["bill_ref"])
    c = revenue.compute(conn, item, p_start, payer_id=payer["id"], asset=asset, units=body.units,
                        days=(p_end - p_start).days + 1)
    seq = one(conn, "SELECT nextval('bill_ref_seq') AS n")["n"]
    ref = make_bill_ref(setting(conn, "bill_ref_prefix", "LG"), seq)
    due = max(date.today(), p_start) + timedelta(days=item["due_days"])
    bill = one(conn, """INSERT INTO bills (bill_ref, payer_id, asset_id, item_id, rate_id, period_start, period_end,
                        units, gross_kobo, exempt_kobo, amount_kobo, due_date, calc, client_uuid, created_by)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (ref, payer["id"], body.asset_id, item["id"], c["rate"]["id"], p_start, p_end, body.units,
                c["gross"], c["exempt"], c["amount"], due, Jsonb(c["calc"]), body.client_uuid, user.get("id")))
    if c["amount"] > 0:
        ledger.post(conn, "CHARGE", payer["id"], c["amount"], bill_id=bill["id"],
                    memo=f"{item['name']} {p_start}..{p_end}", user_id=user.get("id"))
        if body.notify and payer["phone"] and payer["consent_sms"]:
            notify.queue_sms(conn, payer["phone"], kind="bill", payer_id=payer["id"], bill_id=bill["id"],
                             body=f"{setting(conn, 'lga_name')}: {item['name']} {naira(c['amount'])} due {due:%d %b %Y}. "
                                  f"Pay with ref {ref} at any bank, USSD, card or POS. No cash.")
    audit(conn, user, "bill.issue", "bill", bill["id"], {"ref": ref, "amount_kobo": c["amount"]}, ip)
    return bill


def bill_view(conn, bill_ref: str) -> dict:
    b = one(conn, """SELECT b.*, i.code AS item_code, i.name AS item_name, i.head_code,
                     p.name AS payer_name, p.payer_no, p.tin
                     FROM bills b JOIN revenue_items i ON i.id=b.item_id JOIN payers p ON p.id=b.payer_id
                     WHERE b.bill_ref=%s""", (bill_ref,))
    if not b:
        raise err(404, "not_found", "No bill with that reference")
    bal = ledger.bill_balance(conn, b["id"])
    objection = one(conn, "SELECT id FROM objections WHERE bill_id=%s AND status='open'", (b["id"],))
    b.update(balance_kobo=bal["balance_kobo"], paid_kobo=bal["paid_kobo"], waived_kobo=bal["waived_kobo"],
             charged_kobo=bal["charged_kobo"], status=ledger.bill_status(bal, bool(objection)),
             overdue=bal["balance_kobo"] > 0 and b["due_date"] < date.today())
    return b


@router.post("", status_code=201)
def post_bill(body: BillIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("bill.create"))):
    return bill_view(conn, issue_bill(conn, body, user, client_ip(request))["bill_ref"])


class BatchIn(BaseModel):
    item_code: str
    period_start: date
    location_id: int | None = None
    dry_run: bool = True


@router.post("/batch")
def batch_bill(body: BatchIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("bill.create"))):
    """Bill every active asset of the item's asset type (e.g. annual property tax), skipping
    assets already billed for the period. Run with dry_run=true first to see totals."""
    item = one(conn, "SELECT * FROM revenue_items WHERE code=%s", (body.item_code,))
    if not item or not item["asset_type"]:
        raise err(422, "bad_item", "Batch billing needs an asset-based item")
    p_start, _ = period_for(item["frequency"], body.period_start, 1)
    assets = all_(conn, """SELECT a.* FROM assets a JOIN payers p ON p.id=a.payer_id
                           WHERE a.active AND p.status='active' AND a.asset_type=%s
                           AND (%s::bigint IS NULL OR a.location_id=%s)
                           AND NOT EXISTS (SELECT 1 FROM bills b WHERE b.asset_id=a.id AND b.item_id=%s AND b.period_start=%s)
                           ORDER BY a.id""",
                  (item["asset_type"], body.location_id, body.location_id, item["id"], p_start))
    issued, errors, total = [], [], 0
    for a in assets:
        try:
            with conn.transaction():          # savepoint: one bad asset does not stop the run
                if body.dry_run:
                    c = revenue.compute(conn, item, p_start, payer_id=a["payer_id"], asset=a, units=1, days=1)
                    total += c["amount"]
                    issued.append({"asset_id": a["id"], "amount_kobo": c["amount"]})
                else:
                    b = issue_bill(conn, BillIn(payer_id=a["payer_id"], item_code=item["code"], asset_id=a["id"],
                                                period_start=p_start), user)
                    total += b["amount_kobo"]
                    issued.append({"asset_id": a["id"], "bill_ref": b["bill_ref"], "amount_kobo": b["amount_kobo"]})
        except Exception as e:  # noqa: BLE001 - report and continue
            errors.append({"asset_id": a["id"], "error": getattr(e, "detail", str(e))})
    if not body.dry_run:
        audit(conn, user, "bill.batch", "revenue_item", item["code"],
              {"period_start": str(p_start), "count": len(issued), "total_kobo": total}, client_ip(request))
    return {"dry_run": body.dry_run, "count": len(issued), "total_kobo": total, "bills": issued, "errors": errors}


@router.get("")
def list_bills(payer_id: int | None = None, item_code: str | None = None, status: str | None = None,
               limit: int = 100, conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    rows = all_(conn, """SELECT bb.*, b.period_start, b.period_end, i.code AS item_code, i.name AS item_name,
                         p.name AS payer_name, p.payer_no
                         FROM bill_balances bb JOIN bills b ON b.id=bb.bill_id JOIN revenue_items i ON i.id=bb.item_id
                         JOIN payers p ON p.id=bb.payer_id
                         WHERE (%s::bigint IS NULL OR bb.payer_id=%s) AND (%s::text IS NULL OR i.code=%s)
                           AND (%s::text IS NULL
                                OR (%s='outstanding' AND bb.balance_kobo>0)
                                OR (%s='overdue' AND bb.balance_kobo>0 AND bb.due_date<current_date)
                                OR (%s='paid' AND bb.balance_kobo<=0 AND bb.paid_kobo>0))
                         ORDER BY bb.bill_id DESC LIMIT %s""",
                (payer_id, payer_id, item_code, item_code, status, status, status, status, min(limit, 500)))
    return rows


@router.get("/{bill_ref}")
def get_bill(bill_ref: str, conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    b = bill_view(conn, bill_ref)
    b["ledger"] = ledger.entries_for_bill(conn, b["id"])
    b["receipts"] = all_(conn, "SELECT receipt_no, amount_kobo, issued_at FROM receipts WHERE bill_id=%s", (b["id"],))
    b["enforcement"] = all_(conn, "SELECT * FROM enforcement_actions WHERE bill_id=%s ORDER BY id", (b["id"],))
    b["objections"] = all_(conn, "SELECT * FROM objections WHERE bill_id=%s ORDER BY id", (b["id"],))
    return b
