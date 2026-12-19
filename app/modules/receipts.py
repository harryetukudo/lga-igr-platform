"""Digitally signed receipts, verifiable online (web/USSD/SMS link) and OFFLINE.

Each receipt payload is signed with an Ed25519 key. The field app ships with the public key
(GET /api/v1/receipts/public-key) so an inspector in a market with no network can scan a
trader's QR code and know at once whether the receipt is genuine.
"""
import base64
import html as htmlmod
import io
import json

import qrcode
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, Response

from .. import config
from ..db import Jsonb, get_conn, one, setting
from ..security import audit
from ..util import CHANNEL_LABELS, err, lagos_time, naira

router = APIRouter()
_key: Ed25519PrivateKey | None = None


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def private_key() -> Ed25519PrivateKey:
    global _key
    if _key is None:
        p = config.RECEIPT_KEY_PATH
        if p.exists():
            _key = serialization.load_pem_private_key(p.read_bytes(), password=None)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            _key = Ed25519PrivateKey.generate()
            p.write_bytes(_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
            p.chmod(0o600)
    return _key


def public_key_b64() -> str:
    return b64u(private_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def verify_signature(payload: dict, signature: str, public_key: str | None = None) -> bool:
    pk = Ed25519PublicKey.from_public_bytes(b64u_dec(public_key or public_key_b64()))
    try:
        pk.verify(b64u_dec(signature), canonical(payload))
        return True
    except (InvalidSignature, ValueError):
        return False


def issue(conn, entry: dict, payment: dict, bill: dict | None) -> dict:
    seq = one(conn, "SELECT nextval('receipt_no_seq') AS n")["n"]
    receipt_no = f"RC{payment['paid_at']:%y}{seq:09d}"
    payer = one(conn, "SELECT name, payer_no FROM payers WHERE id=%s", (entry["payer_id"],))
    item = one(conn, "SELECT name FROM revenue_items WHERE id=%s", (bill["item_id"],)) if bill else None
    payload = {
        "v": 1, "rn": receipt_no, "lga": setting(conn, "lga_name"),
        "ref": bill["bill_ref"] if bill else None, "item": item["name"] if item else "Payment on account",
        "payer": payer["name"], "pno": payer["payer_no"], "amt": -entry["amount_kobo"],
        "ch": payment["channel"], "txn": payment["provider_ref"],
        "paid": payment["paid_at"].isoformat(timespec="seconds"),
    }
    sig = b64u(private_key().sign(canonical(payload)))
    return one(conn, """INSERT INTO receipts (receipt_no, payment_id, bill_id, ledger_entry_id, amount_kobo, payload, signature)
                        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (receipt_no, payment["id"], bill["id"] if bill else None, entry["id"], -entry["amount_kobo"],
                Jsonb(payload), sig))


def verify_url(conn, receipt) -> str:
    return f"{setting(conn, 'receipt_verify_base_url')}/{receipt['receipt_no']}?s={receipt['signature'][:16]}"


def qr_content(receipt) -> str:
    """Self-contained: payload + signature, so it verifies with no network."""
    return "IGR1." + b64u(canonical(receipt["payload"])) + "." + receipt["signature"]


def parse_qr(content: str) -> tuple[dict, str]:
    tag, body, sig = content.split(".")
    if tag != "IGR1":
        raise ValueError("unknown QR format")
    return json.loads(b64u_dec(body)), sig


def check_receipt(conn, receipt_no: str) -> dict:
    """Online check: exists, signature valid, and not reversed since issue."""
    r = one(conn, "SELECT * FROM receipts WHERE receipt_no=%s", (receipt_no,))
    if not r:
        return {"valid": False, "reason": "No such receipt. It may be forged."}
    if not verify_signature(r["payload"], r["signature"]):
        return {"valid": False, "reason": "Signature does not match."}
    reversed_ = one(conn, "SELECT id FROM ledger_entries WHERE reverses_entry_id=%s", (r["ledger_entry_id"],))
    if reversed_:
        return {"valid": False, "reason": "This payment was reversed after the receipt was issued.", "payload": r["payload"]}
    return {"valid": True, "payload": r["payload"]}


@router.get("/api/v1/receipts/public-key")
def get_public_key():
    return {"alg": "Ed25519", "public_key": public_key_b64(), "qr_format": "IGR1.<base64url(canonical json)>.<base64url(signature)>"}


@router.get("/api/v1/receipts/{receipt_no}/qr.png")
def receipt_qr(receipt_no: str, conn=Depends(get_conn)):
    r = one(conn, "SELECT * FROM receipts WHERE receipt_no=%s", (receipt_no,))
    if not r:
        raise err(404, "not_found", "Receipt not found")
    img = qrcode.make(qr_content(r), box_size=4, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")


@router.post("/api/v1/receipts/verify-qr")
def verify_qr(body: dict, conn=Depends(get_conn)):
    """What the field app does offline, exposed online too (and for testing)."""
    try:
        payload, sig = parse_qr(body["qr"])
    except (KeyError, ValueError):
        raise err(400, "bad_qr", "Unreadable QR content")
    if not verify_signature(payload, sig):
        return {"valid": False, "reason": "Forged or altered receipt"}
    return check_receipt(conn, payload["rn"])


@router.get("/verify/{receipt_no}", response_class=HTMLResponse)
def verify_page(receipt_no: str, conn=Depends(get_conn)):
    res = check_receipt(conn, receipt_no)
    audit(conn, "public", "receipt.verify", "receipt", receipt_no, {"valid": res["valid"]})
    p = res.get("payload") or {}
    colour, title = ("#0a7d38", "GENUINE RECEIPT") if res["valid"] else ("#b00020", "NOT VALID")
    rows = "".join(f"<tr><th>{k}</th><td>{htmlmod.escape(str(v))}</td></tr>" for k, v in [
        ("Receipt", p.get("rn", receipt_no)), ("Payer", p.get("payer", "")), ("For", p.get("item", "")),
        ("Bill ref", p.get("ref", "")), ("Amount", naira(p.get("amt")) if p else ""),
        ("Paid by", CHANNEL_LABELS.get(p.get("ch", ""), p.get("ch", ""))),
        ("Paid on", f"{lagos_time(p['paid'])} (Nigerian time)" if p.get("paid") else "")])
    reason = "" if res["valid"] else f"<p>{htmlmod.escape(res['reason'])}</p>"
    html = f"""<!doctype html><html><head><meta name=viewport content="width=device-width,initial-scale=1">
<title>Receipt check</title><style>body{{font-family:system-ui,sans-serif;max-width:28rem;margin:2rem auto;padding:0 1rem}}
h1{{color:{colour};font-size:1.5rem}}th{{text-align:left;padding:.3rem 1rem .3rem 0;color:#555}}</style></head>
<body><h1>{title}</h1>{reason}<table>{rows}</table></body></html>"""
    return HTMLResponse(html, status_code=200 if res["valid"] else 404)
