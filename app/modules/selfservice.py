"""Citizen self-service over the web and USSD. No login: a payer proves ownership of a bill by
the phone number registered on it. Responses mask personal data. Put rate limiting in front of
these endpoints at the reverse proxy (see docs/DEPLOYMENT.md)."""
import hmac

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import config
from ..db import get_conn, one, setting
from ..util import err, lagos_date, mask_name, naira
from . import enforcement, receipts
from .billing import bill_view
from .payers import norm_phone

router = APIRouter(tags=["self-service"])


def public_bill(conn, ref: str) -> dict:
    b = bill_view(conn, ref.strip().upper())
    return {"bill_ref": b["bill_ref"], "payer": mask_name(b["payer_name"]), "item": b["item_name"],
            "period": f"{b['period_start']} to {b['period_end']}", "amount_kobo": b["amount_kobo"],
            "balance_kobo": max(0, b["balance_kobo"]), "due_date": b["due_date"], "status": b["status"],
            "how_to_pay": "Quote this reference at any bank, by bank USSD or transfer, card, or a licensed POS. "
                          "Do not pay cash to anyone."}


@router.get("/public/bills/{bill_ref}")
def get_public_bill(bill_ref: str, conn=Depends(get_conn)):
    return public_bill(conn, bill_ref)


class PublicObjection(BaseModel):
    bill_ref: str
    phone: str
    grounds: str = Field(min_length=10, max_length=4000)


@router.post("/public/objections", status_code=201)
def public_objection(body: PublicObjection, request: Request, conn=Depends(get_conn)):
    b = one(conn, "SELECT p.phone FROM bills b JOIN payers p ON p.id=b.payer_id WHERE b.bill_ref=%s",
            (body.bill_ref.strip().upper(),))
    if not b or not b["phone"] or b["phone"] != norm_phone(body.phone):
        raise err(403, "not_owner", "Phone number does not match the one registered on this bill")
    o = enforcement.file_objection(conn, body.bill_ref.strip().upper(), body.grounds, "self_service", "public",
                                   request.client.host if request.client else None)
    return {"objection_id": o["id"], "status": o["status"],
            "message": "Objection received. Penalties and enforcement are paused until it is decided."}


# ------------------------------------------------------------------ USSD
# Aggregator callback in the common sessionId/serviceCode/phoneNumber/text form.
# Replies start with CON (menu continues) or END (session ends).
MENU = "CON {lga} Revenue\n1. Check a bill\n2. Verify a receipt\n3. My unpaid bills\n4. How to pay"


@router.post("/ussd/{token}", response_class=PlainTextResponse)
def ussd(token: str, sessionId: str = Form(""), phoneNumber: str = Form(""), text: str = Form(""),
         conn=Depends(get_conn)):
    if not hmac.compare_digest(token, config.USSD_TOKEN):
        raise err(403, "forbidden", "bad token")
    lga = setting(conn, "lga_name")
    parts = [p for p in text.split("*")] if text else []
    if not parts:
        return MENU.format(lga=lga)
    choice = parts[0]
    if choice == "1":
        if len(parts) == 1:
            return "CON Enter bill reference (e.g. LG26-00001234-7):"
        try:
            b = public_bill(conn, parts[1])
        except Exception:  # noqa: BLE001
            return "END Reference not found. Check and try again."
        return (f"END {b['item']}\n{b['payer']}\nDue: {naira(b['balance_kobo'])}\nStatus: {b['status']}\n"
                f"Pay with ref {b['bill_ref']} via your bank USSD.")
    if choice == "2":
        if len(parts) == 1:
            return "CON Enter receipt number:"
        res = receipts.check_receipt(conn, parts[1].strip().upper())
        if res["valid"]:
            p = res["payload"]
            return f"END GENUINE\n{p['rn']}\n{p['item']}\n{naira(p['amt'])}\n{lagos_date(p['paid'])}"
        return f"END NOT VALID. {res['reason']}"
    if choice == "3":
        try:
            phone = norm_phone(phoneNumber)
        except Exception:  # noqa: BLE001
            return "END Phone number not recognised."
        rows = conn.execute("""SELECT bb.bill_ref, bb.balance_kobo FROM bill_balances bb JOIN payers p ON p.id=bb.payer_id
                               WHERE p.phone=%s AND bb.balance_kobo>0 ORDER BY bb.due_date LIMIT 4""", (phone,)).fetchall()
        if not rows:
            return "END No unpaid bills for this number."
        return "END Unpaid:\n" + "\n".join(f"{r['bill_ref']} {naira(r['balance_kobo'])}" for r in rows)
    if choice == "4":
        return ("END Pay with your bill reference at any bank, bank USSD, transfer, card or POS. "
                "Never pay cash. Always collect a receipt and verify it on this line.")
    return MENU.format(lga=lga)
