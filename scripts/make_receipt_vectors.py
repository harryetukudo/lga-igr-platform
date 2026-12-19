"""Generate receipt QR test vectors from the server's own signing code, for the Android app's
offline verifier tests (android/core/src/test/resources/receipt_vectors.json).
Uses a fixed test key so the output is stable. Never use this key anywhere real."""
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.modules.receipts import b64u, canonical  # noqa: E402

key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
pub = b64u(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
other = Ed25519PrivateKey.from_private_bytes(bytes(range(1, 33)))


def qr(payload, signer=key):
    return "IGR1." + b64u(canonical(payload)) + "." + b64u(signer.sign(canonical(payload)))


base = {"v": 1, "rn": "RC26000000913", "lga": "Demo Local Government", "ref": "LG26-00000042-7",
        "item": "Market daily ticket", "payer": "Ọlá Adébáyọ̀ & Sons", "pno": "P0000042", "amt": 20000,
        "ch": "pos", "txn": "TXN00000042", "paid": "2026-12-17T10:15:00+01:00"}
good = qr(base)
tag, body, sig = good.split(".")
tampered_body = b64u(canonical({**base, "amt": 200000}))
vectors = {
    "public_key": pub,
    "cases": [
        {"name": "genuine", "qr": good, "expect": "genuine", "payload": base},
        {"name": "genuine_no_bill_ref", "qr": qr({**base, "ref": None, "item": "Payment on account", "rn": "RC26000000914"}),
         "expect": "genuine"},
        {"name": "amount_changed", "qr": f"{tag}.{tampered_body}.{sig}", "expect": "forged"},
        {"name": "signed_by_other_key", "qr": qr(base, other), "expect": "forged"},
        {"name": "signature_truncated", "qr": f"{tag}.{body}.{sig[:-4]}", "expect": "forged"},
        {"name": "wrong_tag", "qr": f"IGR2.{body}.{sig}", "expect": "unreadable"},
        {"name": "not_ours", "qr": "https://example.com/some-other-qr", "expect": "unreadable"},
        {"name": "bad_base64", "qr": "IGR1.!!!.???", "expect": "unreadable"},
    ],
}
out = Path(__file__).resolve().parent.parent / "android/core/src/test/resources/receipt_vectors.json"
out.write_text(json.dumps(vectors, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {out}")
