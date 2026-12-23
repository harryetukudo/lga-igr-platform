"""Export the starting data for the browser demo (demo/web/data.json) from a freshly seeded database.

The browser demo replays the real platform: raw tables so it can work out balances, statuses and
statements itself after the visitor issues bills or pays them, plus the real API's answers for
screens it shows as recorded (dashboard, reconciliation, audit, users...).

    createdb igr_demo_record
    IGR_DATABASE_URL=postgresql://postgres@localhost:5432/igr_demo_record python manage.py seed-demo
    IGR_DATABASE_URL=postgresql://postgres@localhost:5432/igr_demo_record python scripts/record_browser_demo.py
"""
import json
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.modules import receipts  # noqa: E402

PASSWORD = "demo-password-1"
ROLES = ["admin", "officer", "supervisor", "finance", "auditor", "agent1"]
OUT = Path(__file__).resolve().parent.parent / "demo" / "web" / "data.json"

TABLES = {
    "payers": "SELECT id, payer_no, tin, payer_type, name, phone, email, address, location_id, consent_sms, status, "
              "source, created_at FROM payers ORDER BY id",
    "assets": "SELECT id, payer_id, asset_type, identifier, description, attributes, location_id, lat, lng, active, "
              "created_at FROM assets ORDER BY id",
    "bills": "SELECT b.id, b.bill_ref, b.payer_id, b.asset_id, b.period_start, b.period_end, b.units, b.gross_kobo, "
             "b.exempt_kobo, b.amount_kobo, b.due_date, b.calc, b.created_at, i.code AS item_code, "
             "i.name AS item_name, i.head_code FROM bills b JOIN revenue_items i ON i.id=b.item_id ORDER BY b.id",
    "ledger": "SELECT id, entry_type, bill_id, payer_id, payment_id, amount_kobo, reverses_entry_id, memo, created_at "
              "FROM ledger_entries ORDER BY id",
    "receipts": "SELECT receipt_no, payment_id, bill_id, ledger_entry_id, amount_kobo, payload, signature, issued_at "
                "FROM receipts ORDER BY id",
    "enforcement": "SELECT id, bill_id, action, note, created_at FROM enforcement_actions ORDER BY id",
    "objections": "SELECT o.id, o.bill_id, o.payer_id, o.grounds, o.stage, o.status, o.filed_via, o.filed_at, "
                  "o.decision, b.bill_ref, p.name AS payer_name FROM objections o JOIN bills b ON b.id=o.bill_id "
                  "JOIN payers p ON p.id=o.payer_id ORDER BY o.id",
    "items_due_days": "SELECT code, due_days, basis, frequency, asset_type FROM revenue_items ORDER BY id",
}

# Screens the browser demo shows as recorded, fetched through the real API.
VIEWS = {
    "summary": ("finance", "/api/v1/reports/summary"),
    "daily": ("finance", "/api/v1/reports/daily?days=30"),
    "recon": ("finance", "/api/v1/recon/exceptions"),
    "defaulters": ("officer", "/api/v1/enforcement/defaulters"),
    "heads": ("admin", "/api/v1/revenue/heads"),
    "items": ("admin", "/api/v1/revenue/items"),
    "devices": ("admin", "/api/v1/field/devices"),
    "users": ("admin", "/api/v1/users"),
    "payments": ("finance", "/api/v1/payments?unapplied=false&limit=500"),
    "approvals": ("supervisor", "/api/v1/approvals?status=all"),
    "audit_verify": ("auditor", "/api/v1/audit/verify"),
}


def main():
    with db.transaction() as conn:
        tables = {k: db.all_(conn, sql) for k, sql in TABLES.items()}
        audit_upto = db.one(conn, "SELECT coalesce(max(id), 0) AS n FROM audit_log")["n"]
        seqs = db.one(conn, "SELECT (SELECT last_value FROM bill_ref_seq) AS bill, "
                            "(SELECT last_value FROM payer_no_seq) AS payer")
        settings = {r["key"]: r["value"] for r in db.all_(conn, "SELECT key, value FROM settings")}

    with TestClient(app) as client:
        logins = {}
        for u in ROLES:
            r = client.post("/api/v1/auth/login", json={"username": u, "password": PASSWORD})
            r.raise_for_status()
            logins[u] = r.json()
        views = {}
        for key, (role, path) in VIEWS.items():
            r = client.get(path, headers={"Authorization": "Bearer " + logins[role]["token"]})
            r.raise_for_status()
            views[key] = r.json()
        r = client.get("/api/v1/audit?limit=300", headers={"Authorization": "Bearer " + logins["auditor"]["token"]})
        r.raise_for_status()
        # Leave out the logins this script itself just made.
        views["audit"] = [a for a in r.json() if a["id"] <= audit_upto]

    for u in logins.values():
        u.pop("token", None)
    data = {
        "recorded_on": date.today().isoformat(),
        "lga_name": settings["lga_name"],
        "state_name": settings["state_name"],
        "tin_pattern": settings["tin_pattern"],
        "receipt_public_key": receipts.public_key_b64(),
        "logins": logins,
        "seq": {"bill": seqs["bill"], "payer": seqs["payer"]},
        **tables,
        **views,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(jsonable_encoder(data), separators=(",", ":"), ensure_ascii=False))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB): {len(tables['payers'])} payers, "
          f"{len(tables['bills'])} bills, {len(tables['ledger'])} ledger entries")


if __name__ == "__main__":
    main()
