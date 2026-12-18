"""Reconciliation: prove that every payment reported to us actually reached the government
account, and that every credit in the account is explained.

Two kinds of gap matter most:
  * unsettled payments: a provider said it was paid, but the money is not in the bank. This is
    a leakage signal (a fake or diverted transaction, or a provider holding funds too long).
  * unidentified credits: money in the bank with no matching payment record (a missed webhook,
    or payment made without a reference).
"""
import csv
import hashlib
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel

from ..db import all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import err

router = APIRouter(prefix="/api/v1/recon", tags=["reconciliation"])
REF_RE = re.compile(r"[A-Z]{1,4}\d{2}-\d{8}-\d")


def to_kobo(s: str) -> int:
    try:
        return int((Decimal(s.replace(",", "").strip()) * 100).quantize(Decimal(1)))
    except InvalidOperation:
        raise err(422, "bad_amount", f"Bad amount '{s}'")


@router.post("/statements", status_code=201)
async def upload_statement(request: Request, bank: str = Form(...), account_no: str = Form(...),
                           statement_date: date = Form(...), file: UploadFile = File(...),
                           conn=Depends(get_conn), user: User = Depends(require("recon.run"))):
    """CSV columns: value_date, amount (naira), bank_ref, provider_ref, narration. Credits only."""
    data = await file.read()
    digest = hashlib.sha256(data).hexdigest()
    if one(conn, "SELECT id FROM settlement_batches WHERE file_sha256=%s", (digest,)):
        raise err(409, "duplicate_statement", "This exact statement file was already loaded")
    batch = one(conn, """INSERT INTO settlement_batches (bank, account_no, statement_date, file_sha256, uploaded_by)
                         VALUES (%s,%s,%s,%s,%s) RETURNING *""", (bank, account_no, statement_date, digest, user.id))
    n = 0
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        amt = to_kobo(row["amount"])
        if amt <= 0:
            continue
        conn.execute("""INSERT INTO settlement_lines (batch_id, value_date, amount_kobo, bank_ref, provider_ref, narration)
                        VALUES (%s,%s,%s,%s,%s,%s)""",
                     (batch["id"], row["value_date"], amt, row.get("bank_ref") or None,
                      (row.get("provider_ref") or "").strip() or None, row.get("narration")))
        n += 1
    audit(conn, user, "recon.statement_upload", "settlement_batch", batch["id"],
          {"bank": bank, "account": account_no, "lines": n, "sha256": digest}, client_ip(request))
    return {"batch_id": batch["id"], "lines": n, "auto_match": run_matching(conn, user)}


def run_matching(conn, user) -> dict:
    by_ref = conn.execute("""
        INSERT INTO recon_matches (line_id, payment_id, method, matched_by)
        SELECT DISTINCT ON (l.id) l.id, p.id, 'provider_ref', %s
        FROM settlement_lines l JOIN payments p ON p.provider_ref = l.provider_ref AND p.amount_kobo = l.amount_kobo
        WHERE NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.line_id = l.id)
          AND NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.payment_id = p.id)
        ORDER BY l.id, p.id
        ON CONFLICT DO NOTHING""", (user["id"],)).rowcount
    # Second pass: bill reference in the narration, same amount, within 3 days, and unambiguous.
    lines = all_(conn, """SELECT l.* FROM settlement_lines l
                          WHERE NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.line_id=l.id)
                            AND l.narration IS NOT NULL""")
    by_narr = 0
    for l in lines:
        refs = REF_RE.findall((l["narration"] or "").upper())
        if not refs:
            continue
        cands = all_(conn, """SELECT p.id FROM payments p
                              WHERE upper(p.bill_ref) = ANY(%s) AND p.amount_kobo=%s
                                AND abs(p.paid_at::date - %s::date) <= 3
                                AND NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.payment_id=p.id)""",
                     (refs, l["amount_kobo"], l["value_date"]))
        if len(cands) == 1:
            conn.execute("""INSERT INTO recon_matches (line_id, payment_id, method, matched_by)
                            VALUES (%s,%s,'bill_ref_amount',%s) ON CONFLICT DO NOTHING""",
                         (l["id"], cands[0]["id"], user["id"]))
            by_narr += 1
    return {"matched_by_provider_ref": by_ref, "matched_by_narration": by_narr}


@router.post("/run")
def run(request: Request, conn=Depends(get_conn), user: User = Depends(require("recon.run"))):
    res = run_matching(conn, user)
    audit(conn, user, "recon.run", details=res, ip=client_ip(request))
    return res


@router.get("/exceptions")
def exceptions(conn=Depends(get_conn), _: User = Depends(require("payment.read"))):
    days = int(setting(conn, "unsettled_alert_days", 2))
    unsettled = all_(conn, """SELECT p.id, c.code AS provider, p.provider_ref, p.channel, p.bill_ref, p.amount_kobo,
                              p.paid_at, (now()::date - p.paid_at::date) AS days_outstanding
                              FROM payments p JOIN api_clients c ON c.id=p.client_id
                              WHERE NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.payment_id=p.id)
                                AND p.paid_at < now() - make_interval(days => %s)
                              ORDER BY p.paid_at""", (days,))
    unidentified = all_(conn, """SELECT l.*, b.bank, b.account_no FROM settlement_lines l
                                 JOIN settlement_batches b ON b.id=l.batch_id
                                 WHERE NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.line_id=l.id)
                                 ORDER BY l.value_date""")
    mismatched = all_(conn, """SELECT l.id AS line_id, p.id AS payment_id, l.provider_ref,
                               l.amount_kobo AS bank_amount_kobo, p.amount_kobo AS reported_amount_kobo
                               FROM settlement_lines l JOIN payments p ON p.provider_ref=l.provider_ref
                               WHERE l.amount_kobo <> p.amount_kobo
                                 AND NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.line_id=l.id OR m.payment_id=p.id)""")
    return {
        "unsettled_payments": unsettled, "unsettled_total_kobo": sum(r["amount_kobo"] for r in unsettled),
        "unidentified_credits": unidentified, "unidentified_total_kobo": sum(r["amount_kobo"] for r in unidentified),
        "amount_mismatches": mismatched,
    }


class ManualMatch(BaseModel):
    line_id: int
    payment_id: int
    note: str


@router.post("/match")
def manual_match(body: ManualMatch, request: Request, conn=Depends(get_conn), user: User = Depends(require("recon.run"))):
    l = one(conn, "SELECT * FROM settlement_lines WHERE id=%s", (body.line_id,))
    p = one(conn, "SELECT * FROM payments WHERE id=%s", (body.payment_id,))
    if not l or not p:
        raise err(404, "not_found", "Line or payment not found")
    if l["amount_kobo"] != p["amount_kobo"]:
        raise err(422, "amount_mismatch", "Amounts differ; escalate to the provider instead of forcing a match")
    try:
        with conn.transaction():
            row = one(conn, """INSERT INTO recon_matches (line_id, payment_id, method, matched_by)
                               VALUES (%s,%s,'manual',%s) RETURNING *""", (body.line_id, body.payment_id, user.id))
    except Exception:
        raise err(409, "already_matched", "Line or payment is already matched")
    audit(conn, user, "recon.manual_match", "recon_match", row["id"], body.model_dump(), client_ip(request))
    return row
