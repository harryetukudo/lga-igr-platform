"""End-to-end tests of the controls that matter: money can't be edited, deleted, double-applied
or waived by one person; payments are authenticated and idempotent; receipts can't be forged."""
import io
from datetime import date, timedelta

import psycopg
import pytest

from app import db
from app.util import bill_ref_valid, lagos_date, lagos_time, make_bill_ref, mask_name
from conftest import TEST_URL, new_daily_bill, new_payer, pay, signed_get, signed_post, uid


# ------------------------------------------------------------------ units
def test_bill_ref_check_digit():
    ref = make_bill_ref("LG", 1234, date(2026, 5, 1))
    assert ref.startswith("LG26-00001234-") and bill_ref_valid(ref)
    typo = ref[:-3] + str((int(ref[-3]) + 1) % 10) + ref[-2:]
    assert not bill_ref_valid(typo)


def test_times_shown_in_nigerian_time():
    # 23:30 UTC is already the next morning in Nigeria: the date people see must follow Lagos.
    assert lagos_time("2026-12-31T23:30:00+00:00") == "1 Jan 2027, 12:30 am"
    assert lagos_date("2026-12-31T23:30:00+00:00") == "2027-01-01"
    assert lagos_time("2026-12-17T10:05:00+01:00") == "17 Dec 2026, 10:05 am"
    assert lagos_time("2026-12-17T14:00:00+00:00") == "17 Dec 2026, 3:00 pm"


def test_mask_name():
    assert mask_name("Adaeze Okonkwo") == "A****e O*****o"


# ------------------------------------------------------------------ auth & roles
def test_login_required_and_roles(client, as_):
    assert client.get("/api/v1/payers").status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "officer", "password": "wrong"}).status_code == 401
    # admin manages users but cannot touch money or payers
    assert client.get("/api/v1/payers", headers=as_("admin")).status_code == 403
    assert client.post("/api/v1/bills", json={}, headers=as_("auditor")).status_code in (403, 422)
    assert client.get("/api/v1/audit", headers=as_("officer")).status_code == 403
    assert client.get("/api/v1/audit", headers=as_("auditor")).status_code == 200
    # the council's name for the sign-in screen is public; nothing else is
    info = client.get("/api/v1/public/info").json()
    assert set(info) == {"lga_name", "state_name"} and info["lga_name"]


# ------------------------------------------------------------------ registry
def test_duplicate_detection(client, as_):
    h = as_("officer")
    r = client.post("/api/v1/payers", json={"payer_type": "individual", "name": "Chinedu Okafor",
                                            "phone": "+234 803 555 0101", "tin": "12345678-0001"}, headers=h)
    assert r.status_code == 201 and r.json()["phone"] == "08035550101"
    # same Tax ID: refused outright
    r = client.post("/api/v1/payers", json={"payer_type": "individual", "name": "Someone Else", "tin": "12345678-0001",
                                            "confirm_not_duplicate": True}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_tin"
    # same phone / similar name: candidates returned
    r = client.post("/api/v1/payers", json={"payer_type": "individual", "name": "Chinedu Okafur", "phone": "08035550101"}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "possible_duplicate"
    assert r.json()["detail"]["candidates"]
    r = client.post("/api/v1/payers", json={"payer_type": "individual", "name": "Chinedu Okafur", "phone": "08035550101",
                                            "confirm_not_duplicate": True}, headers=h)
    assert r.status_code == 201


def test_bad_tin_and_phone(client, as_):
    h = as_("officer")
    assert client.post("/api/v1/payers", json={"payer_type": "individual", "name": "X Y", "tin": "abc"}, headers=h).status_code == 422
    assert client.post("/api/v1/payers", json={"payer_type": "individual", "name": "X Y", "phone": "123"}, headers=h).status_code == 422


def test_payer_view_is_audited(client, as_):
    p = new_payer(client, as_("officer"))
    client.get(f"/api/v1/payers/{p['id']}", headers=as_("officer2"))
    rows = client.get(f"/api/v1/audit?entity=payer&entity_id={p['id']}", headers=as_("auditor")).json()
    assert any(r["action"] == "payer.view" and r["actor"] == "officer2" for r in rows)


# ------------------------------------------------------------------ billing
def test_property_bill_percent_of_value_and_min(client, as_):
    h = as_("officer")
    p = new_payer(client, h)
    big = client.post("/api/v1/assets", json={"payer_id": p["id"], "asset_type": "property", "identifier": f"P-{uid()[:6]}",
                                              "attributes": {"assessed_value_kobo": 2_000_000_000}}, headers=h).json()
    small = client.post("/api/v1/assets", json={"payer_id": p["id"], "asset_type": "property", "identifier": f"P-{uid()[:6]}",
                                                "attributes": {"assessed_value_kobo": 10_000_000}}, headers=h).json()
    b1 = client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "asset_id": big["id"],
                                            "period_start": "2026-03-15"}, headers=h).json()
    assert b1["amount_kobo"] == 10_000_000            # 0.5% of NGN 20m = NGN 100,000
    assert b1["period_start"] == "2026-01-01" and b1["period_end"] == "2026-12-31"
    b2 = client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "asset_id": small["id"],
                                            "period_start": "2026-03-15"}, headers=h).json()
    assert b2["amount_kobo"] == 500_000               # minimum applies
    how = client.get(f"/api/v1/bills/{b2['bill_ref']}", headers=h).json()["calc"]["how"]
    assert how == "0.50% of assessed value NGN 100,000.00 (minimum NGN 5,000.00)"
    # second bill for the same asset/period is refused
    r = client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "asset_id": big["id"],
                                           "period_start": "2026-06-01"}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_bill"


def test_asset_required_and_ownership(client, as_):
    h = as_("officer")
    p, q = new_payer(client, h), new_payer(client, h)
    a = client.post("/api/v1/assets", json={"payer_id": q["id"], "asset_type": "property", "identifier": f"P-{uid()[:6]}",
                                            "attributes": {"assessed_value_kobo": 1}}, headers=h).json()
    assert client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "period_start": "2026-01-01"},
                       headers=h).json()["detail"]["code"] == "asset_required"
    assert client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "asset_id": a["id"],
                                              "period_start": "2026-01-01"}, headers=h).json()["detail"]["code"] == "bad_asset"


def test_tin_required_setting(client, as_):
    h = as_("officer")
    p = new_payer(client, h)
    with db.transaction() as conn:
        conn.execute("UPDATE settings SET value='true' WHERE key='require_tin_for_billing'")
    try:
        r = client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "DAILY", "period_start": str(date.today())}, headers=h)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "tin_required"
    finally:
        with db.transaction() as conn:
            conn.execute("UPDATE settings SET value='false' WHERE key='require_tin_for_billing'")


# ------------------------------------------------------------------ payments
def test_payment_flow_receipt_and_idempotency(client, as_):
    h = as_("officer")
    p = new_payer(client, h, phone="08031112222")
    b = new_daily_bill(client, h, p["id"])
    v = signed_get(client, "bank", f"/api/v1/providers/bank/bills/{b['bill_ref']}")
    assert v.status_code == 200 and v.json()["amount_due_kobo"] == 20000 and "*" in v.json()["payer_name"]
    r = pay(client, b["bill_ref"], 20000, ref="TXN-IDEM-1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "applied" and len(body["allocations"]) == 1
    rn = body["allocations"][0]["receipt_no"]
    # replay of the same notification: nothing applied twice
    r2 = pay(client, b["bill_ref"], 20000, ref="TXN-IDEM-1")
    assert r2.json()["duplicate"] is True
    assert client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["status"] == "paid"
    # same provider_ref with different amount is a conflict
    assert pay(client, b["bill_ref"], 99999, ref="TXN-IDEM-1").status_code == 409
    # receipt verifies online
    page = client.get(f"/verify/{rn}")
    assert page.status_code == 200 and "GENUINE" in page.text
    assert "17 Dec 2026, 10:00 am (Nigerian time)" in page.text and "Bank transfer" in page.text
    # SMS queued for bill and receipt
    notes = client.get("/api/v1/notifications", headers=as_("auditor")).json()
    assert any(n["kind"] == "receipt" and n["recipient"] == "08031112222" for n in notes)


def test_webhook_signature_replay_and_channel(client, as_):
    b = new_daily_bill(client, as_("officer"), new_payer(client, as_("officer"))["id"])
    body = {"provider_ref": f"T-{uid()}", "channel": "transfer", "bill_ref": b["bill_ref"], "amount_kobo": 100,
            "paid_at": "2026-12-17T10:00:00Z"}
    assert signed_post(client, "bank", body, secret="wrong").status_code == 401
    assert signed_post(client, "bank", body, ts=1_000_000).status_code == 401        # stale timestamp
    assert signed_post(client, "bank", {**body, "channel": "pos"}).status_code == 422  # bank not licensed for POS
    assert signed_post(client, "bank", {**body, "channel": "cash"}).status_code == 422  # cash does not exist


def test_overpayment_goes_fifo_then_suspense(client, as_):
    h = as_("officer")
    p = new_payer(client, h)
    b1 = new_daily_bill(client, h, p["id"], date.today() - timedelta(days=2))
    b2 = new_daily_bill(client, h, p["id"], date.today() - timedelta(days=1))
    r = pay(client, b2["bill_ref"], 50000).json()           # quoted bill first, then oldest
    assert [a["bill_ref"] for a in r["allocations"]] == [b2["bill_ref"], b1["bill_ref"]]
    assert r["status"] == "part_applied" and r["unapplied_kobo"] == 10000


def test_pay_by_payer_number(client, as_):
    h = as_("officer")
    p = new_payer(client, h)
    new_daily_bill(client, h, p["id"])
    r = pay(client, p["payer_no"], 20000).json()
    assert r["status"] == "applied"


def test_unknown_reference_goes_to_suspense_then_two_person_allocation(client, as_):
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    r = pay(client, "LG26-99999999-0", 20000).json()
    assert r["status"] == "suspense"
    pid = r["payment_id"]
    susp = client.get("/api/v1/payments?unapplied=true", headers=as_("finance")).json()
    assert any(x["id"] == pid for x in susp)
    req = client.post("/api/v1/approvals", json={"kind": "allocation", "payload": {"payment_id": pid, "bill_ref": b["bill_ref"]},
                                                 "reason": "Payer brought bank teller showing typo in reference"},
                      headers=as_("finance")).json()
    # the requester cannot approve their own request
    r = client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "looks fine"}, headers=as_("finance"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "same_person"
    # allocating money is a finance decision: a supervisor may not decide it
    r = client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "looks fine"}, headers=as_("supervisor"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden"


def test_allocation_approved_by_second_finance_user(client, as_):
    with db.transaction() as conn:
        from app.security import hash_password
        conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES ('finance2','F2',%s,'finance') ON CONFLICT DO NOTHING",
                     (hash_password("test-password-123"),))
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    pid = pay(client, "WRONGREF", 20000).json()["payment_id"]
    req = client.post("/api/v1/approvals", json={"kind": "allocation", "payload": {"payment_id": pid, "bill_ref": b["bill_ref"]},
                                                 "reason": "Teller slip confirms this bill"}, headers=as_("finance")).json()
    ok = client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "checked slip"}, headers=as_("finance2"))
    assert ok.status_code == 200, ok.text
    assert client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["status"] == "paid"
    # cannot be approved twice
    assert client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "again"}, headers=as_("supervisor")).status_code == 409


# ------------------------------------------------------------------ ledger integrity
def test_ledger_is_append_only_even_for_direct_sql():
    with psycopg.connect(TEST_URL) as conn:
        for sql in ("UPDATE ledger_entries SET amount_kobo = 1", "DELETE FROM ledger_entries",
                    "UPDATE payments SET amount_kobo = 1", "DELETE FROM bills", "UPDATE audit_log SET actor='x'",
                    "TRUNCATE audit_log CASCADE", "UPDATE receipts SET amount_kobo=1"):
            with pytest.raises(psycopg.errors.RaiseException):
                conn.execute(sql)
            conn.rollback()


def test_reversal_with_approval_invalidates_receipt(client, as_):
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    rn = pay(client, b["bill_ref"], 20000).json()["allocations"][0]["receipt_no"]
    entry = [e for e in client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["ledger"] if e["entry_type"] == "PAYMENT"][0]
    req = client.post("/api/v1/approvals", json={"kind": "reversal", "payload": {"ledger_entry_id": entry["id"]},
                                                 "reason": "Bank recalled the transfer (chargeback)"}, headers=h).json()
    summary = next(r for r in client.get("/api/v1/approvals", headers=h).json() if r["id"] == req["id"])["summary"]
    assert summary == f"Reverse ledger entry #{entry['id']}: payment of NGN 200.00 on bill {b['bill_ref']}"
    assert client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "bank letter on file"},
                       headers=as_("supervisor")).status_code == 200
    bill = client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()
    assert bill["balance_kobo"] == 20000 and bill["status"] == "unpaid"
    assert "NOT VALID" in client.get(f"/verify/{rn}").text
    # a second reversal of the same entry is impossible
    r = client.post("/api/v1/approvals", json={"kind": "reversal", "payload": {"ledger_entry_id": entry["id"]},
                                               "reason": "trying to reverse twice"}, headers=h).json()
    assert client.post(f"/api/v1/approvals/{r['id']}/approve", json={"note": "second try"}, headers=as_("supervisor")).status_code == 409


def test_over_allocation_blocked_in_database(client, as_):
    h = as_("officer")
    p = new_payer(client, h)
    b = new_daily_bill(client, h, p["id"])
    pid = pay(client, "NOPE", 100).json()["payment_id"]
    with psycopg.connect(TEST_URL) as conn:
        bid = conn.execute("SELECT id FROM bills WHERE bill_ref=%s", (b["bill_ref"],)).fetchone()[0]
        with pytest.raises(psycopg.errors.RaiseException, match="over-allocated"):
            conn.execute("INSERT INTO ledger_entries (entry_type, bill_id, payer_id, payment_id, amount_kobo) VALUES ('PAYMENT',%s,%s,%s,-200)",
                         (bid, p["id"], pid))


def test_hash_chain_detects_tampering(client, as_):
    r = client.get("/api/v1/audit/verify", headers=as_("auditor")).json()
    assert r["ledger_entries"]["intact"] and r["audit_log"]["intact"]
    # simulate a DBA bypassing the triggers to alter history
    with psycopg.connect(TEST_URL) as conn:
        conn.execute("ALTER TABLE ledger_entries DISABLE TRIGGER ledger_append_only")
        target = conn.execute("SELECT id FROM ledger_entries ORDER BY id LIMIT 1 OFFSET 2").fetchone()[0]
        conn.execute("UPDATE ledger_entries SET amount_kobo = amount_kobo - 1 WHERE id=%s", (target,))
        conn.execute("ALTER TABLE ledger_entries ENABLE TRIGGER ledger_append_only")
        conn.commit()
    r = client.get("/api/v1/audit/verify", headers=as_("auditor")).json()
    assert not r["ledger_entries"]["intact"] and r["ledger_entries"]["first_bad_id"] == target
    with psycopg.connect(TEST_URL) as conn:   # restore so later tests see a clean chain
        conn.execute("ALTER TABLE ledger_entries DISABLE TRIGGER ledger_append_only")
        conn.execute("UPDATE ledger_entries SET amount_kobo = amount_kobo + 1 WHERE id=%s", (target,))
        conn.execute("ALTER TABLE ledger_entries ENABLE TRIGGER ledger_append_only")
        conn.commit()
    assert client.get("/api/v1/audit/verify", headers=as_("auditor")).json()["ledger_entries"]["intact"]


# ------------------------------------------------------------------ receipts
def test_qr_offline_verification_and_forgery(client, as_):
    from app.modules import receipts
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    rn = pay(client, b["bill_ref"], 20000).json()["allocations"][0]["receipt_no"]
    with db.transaction() as conn:
        rec = db.one(conn, "SELECT * FROM receipts WHERE receipt_no=%s", (rn,))
    qr = receipts.qr_content(rec)
    pk = client.get("/api/v1/receipts/public-key").json()["public_key"]
    payload, sig = receipts.parse_qr(qr)
    assert receipts.verify_signature(payload, sig, pk)                         # what the app does offline
    forged = dict(payload, amt=payload["amt"] * 10)
    assert not receipts.verify_signature(forged, sig, pk)
    assert client.post("/api/v1/receipts/verify-qr", json={"qr": qr}).json()["valid"]
    assert client.get(f"/api/v1/receipts/{rn}/qr.png").headers["content-type"] == "image/png"
    assert client.get("/verify/RC26000000000X").status_code == 404


# ------------------------------------------------------------------ waivers, rates
def test_waiver_needs_second_person(client, as_):
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    assert client.post("/api/v1/approvals", json={"kind": "waiver", "payload": {"bill_ref": b["bill_ref"], "amount_kobo": 999999},
                                                  "reason": "more than the balance"}, headers=h).status_code == 422
    req = client.post("/api/v1/approvals", json={"kind": "waiver", "payload": {"bill_ref": b["bill_ref"], "amount_kobo": 5000},
                                                 "reason": "Trader stall closed for flood damage"}, headers=as_("supervisor")).json()
    pending = client.get("/api/v1/approvals?status=pending", headers=as_("supervisor2")).json()
    assert next(r for r in pending if r["id"] == req["id"])["summary"] == f"Waive NGN 50.00 on bill {b['bill_ref']}"
    assert client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "self approval"}, headers=as_("supervisor")).status_code == 403
    assert client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "seen photos"},
                       headers=as_("supervisor2")).status_code == 200
    bill = client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()
    assert bill["waived_kobo"] == 5000 and bill["balance_kobo"] == 15000


def test_db_rejects_same_maker_and_checker():
    with psycopg.connect(TEST_URL) as conn:
        uid_ = conn.execute("SELECT id FROM users WHERE username='officer'").fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO approval_requests (kind, payload, reason, requested_by, decided_by, status) "
                         "VALUES ('waiver','{}','x',%s,%s,'approved')", (uid_, uid_))


def test_rate_change_effective_dating(client, as_):
    h = as_("officer")
    start = date.today() + timedelta(days=10)
    req = client.post("/api/v1/approvals", json={"kind": "rate", "payload": {"item_code": "WASTE", "amount_kobo": 200000,
                                                                             "valid_from": str(start), "legal_reference": "Bye-law 2027 s.4"},
                                                 "reason": "New waste charge approved by council"}, headers=h).json()
    assert client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "council minutes seen"},
                       headers=as_("supervisor")).status_code == 200
    hist = client.get("/api/v1/revenue/items/WASTE/rates", headers=h).json()
    assert hist[-2]["valid_to"] == str(start) and hist[-1]["valid_from"] == str(start) and hist[-1]["valid_to"] is None
    # backdating refused
    r = client.post("/api/v1/approvals", json={"kind": "rate", "payload": {"item_code": "WASTE", "amount_kobo": 1,
                                                                           "valid_from": "2020-01-01", "legal_reference": "x"},
                                               "reason": "attempt to backdate a rate"}, headers=h)
    assert r.status_code == 422
    # rates are immutable in the database
    with psycopg.connect(TEST_URL) as conn:
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("UPDATE rates SET amount_kobo = 1")


def test_exemption_reduces_bill(client, as_):
    h = as_("officer")
    p = new_payer(client, h, payer_type="ngo")
    req = client.post("/api/v1/approvals", json={"kind": "exemption", "payload": {"item_code": "DAILY", "payer_id": p["id"],
                                                                                  "percent_bp": 5000, "valid_from": "2026-01-01",
                                                                                  "reason": "Registered charity"},
                                                 "reason": "Charity exemption under bye-law"}, headers=h).json()
    client.post(f"/api/v1/approvals/{req['id']}/approve", json={"note": "certificate seen"}, headers=as_("supervisor"))
    b = new_daily_bill(client, h, p["id"])
    assert b["gross_kobo"] == 20000 and b["exempt_kobo"] == 10000 and b["amount_kobo"] == 10000


# ------------------------------------------------------------------ reconciliation
def test_reconciliation(client, as_):
    h = as_("officer")
    b1 = new_daily_bill(client, h, new_payer(client, h)["id"])
    b2 = new_daily_bill(client, h, new_payer(client, h)["id"])
    b3 = new_daily_bill(client, h, new_payer(client, h)["id"])
    old = (date.today() - timedelta(days=5)).isoformat() + "T09:00:00Z"
    pay(client, b1["bill_ref"], 20000, ref="REC-1", paid_at=old)
    pay(client, b2["bill_ref"], 20000, ref="REC-2", paid_at=old)
    pay(client, b3["bill_ref"], 20000, ref="REC-3", paid_at=old)           # never reaches the bank
    vd = (date.today() - timedelta(days=4)).isoformat()
    csv = ("value_date,amount,bank_ref,provider_ref,narration\n"
           f"{vd},200.00,B1,REC-1,TRF\n"
           f"{vd},200.00,B2,,PAYMENT {b2['bill_ref']}\n"
           f"{vd},5000.00,B3,,UNKNOWN DEPOSIT\n"
           f"{vd},-50.00,B4,,BANK CHARGES\n")
    files = {"file": ("stmt.csv", io.BytesIO(csv.encode()), "text/csv")}
    data = {"bank": "Demo Bank", "account_no": "0123456789", "statement_date": vd}
    r = client.post("/api/v1/recon/statements", data=data, files=files, headers=as_("finance"))
    assert r.status_code == 201, r.text
    assert r.json()["lines"] == 3
    assert r.json()["auto_match"] == {"matched_by_provider_ref": 1, "matched_by_narration": 1}
    files = {"file": ("stmt.csv", io.BytesIO(csv.encode()), "text/csv")}
    assert client.post("/api/v1/recon/statements", data=data, files=files, headers=as_("finance")).status_code == 409
    ex = client.get("/api/v1/recon/exceptions", headers=as_("finance")).json()
    assert any(p["provider_ref"] == "REC-3" for p in ex["unsettled_payments"])
    assert any(l["bank_ref"] == "B3" for l in ex["unidentified_credits"])


# ------------------------------------------------------------------ enforcement
def test_penalties_objection_pause_and_reminders(client, as_):
    h = as_("officer")
    p = new_payer(client, h, phone="08039998877")
    a = client.post("/api/v1/assets", json={"payer_id": p["id"], "asset_type": "property", "identifier": f"P-{uid()[:6]}",
                                            "attributes": {"assessed_value_kobo": 200_000_000}}, headers=h).json()
    b = client.post("/api/v1/bills", json={"payer_id": p["id"], "item_code": "TENEMENT", "asset_id": a["id"],
                                           "period_start": "2026-01-01"}, headers=h).json()
    assert b["amount_kobo"] == 1_000_000
    due = date.fromisoformat(b["due_date"])
    # 65 days late -> 3 started months x 5% = 15% of principal
    r = client.post("/api/v1/enforcement/penalties", json={"as_of": str(due + timedelta(days=65))}, headers=h).json()
    assert r["bills_penalised"] >= 1
    bill = client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()
    assert bill["balance_kobo"] == 1_150_000
    # idempotent
    client.post("/api/v1/enforcement/penalties", json={"as_of": str(due + timedelta(days=65))}, headers=h)
    assert client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["balance_kobo"] == 1_150_000
    # capped at 20% of principal
    client.post("/api/v1/enforcement/penalties", json={"as_of": str(due + timedelta(days=400))}, headers=h)
    assert client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["balance_kobo"] == 1_200_000
    # escalation must follow order
    assert client.post("/api/v1/enforcement/notices", json={"bill_ref": b["bill_ref"], "action": "final_notice"},
                       headers=h).status_code == 409
    # payer objects via self-service (phone must match), enforcement pauses
    assert client.post("/public/objections", json={"bill_ref": b["bill_ref"], "phone": "08000000000",
                                                   "grounds": "This is not my property"}).status_code == 403
    o = client.post("/public/objections", json={"bill_ref": b["bill_ref"], "phone": "0803 999 8877",
                                                "grounds": "Assessed value is far too high for a bungalow"})
    assert o.status_code == 201
    assert client.post("/api/v1/enforcement/notices", json={"bill_ref": b["bill_ref"], "action": "demand_notice"},
                       headers=h).json()["detail"]["code"] == "under_objection"
    d = client.get("/api/v1/enforcement/defaulters", headers=h).json()
    assert all(x["bill_ref"] != b["bill_ref"] for x in d["defaulters"])
    # partly upheld: relief becomes a waiver request that needs a second person
    dec = client.post(f"/api/v1/objections/{o.json()['objection_id']}/decide",
                      json={"status": "partly_upheld", "decision": "Value reassessed at 80 percent", "relief_kobo": 200_000},
                      headers=as_("supervisor")).json()
    assert dec["waiver_approval_id"]
    client.post(f"/api/v1/approvals/{dec['waiver_approval_id']}/approve", json={"note": "agree"}, headers=as_("supervisor2"))
    assert client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()["balance_kobo"] == 1_000_000
    # appeal of a partly upheld decision
    ap = client.post(f"/api/v1/objections/{o.json()['objection_id']}/appeal", json={"grounds": "Still too high, see valuer report"},
                     headers=h)
    assert ap.status_code == 201 and ap.json()["stage"] == "appeal"


def test_reminders_once_per_day(client, as_):
    h = as_("officer")
    p = new_payer(client, h, phone="08037776655")
    new_daily_bill(client, h, p["id"], date.today() - timedelta(days=3))
    n1 = client.post("/api/v1/enforcement/reminders", json={}, headers=h).json()["reminders_queued"]
    n2 = client.post("/api/v1/enforcement/reminders", json={}, headers=h).json()["reminders_queued"]
    assert n1 >= 1 and n2 == 0


# ------------------------------------------------------------------ field app
def test_field_sync_offline_batch_is_idempotent(client, as_):
    h = as_("agent")
    boot = client.get("/api/v1/field/bootstrap", headers=h).json()
    assert boot["receipt_public_key"] and any(i["code"] == "DAILY" for i in boot["items"])
    pu, bu = uid(), uid()
    events = [
        {"client_uuid": bu, "kind": "issue_bill", "captured_at": "2026-12-17T08:05:00+01:00",
         "payload": {"item_code": "DAILY", "payer_client_uuid": pu}},
        {"client_uuid": pu, "kind": "register_payer", "captured_at": "2026-12-17T08:00:00+01:00",
         "payload": {"payer_type": "individual", "name": "Mama Nkechi Pepper Seller", "location_id": boot["my_location_id"]}},
        {"client_uuid": uid(), "kind": "inspection", "captured_at": "2026-12-17T09:00:00+01:00",
         "payload": {"qr": "IGR1.e30.AAAA", "result": "invalid"}},
    ]
    r = client.post("/api/v1/field/sync", json={"device_code": "DEV-TEST-1", "events": events}, headers=h).json()
    st = {x["client_uuid"]: x for x in r["results"]}
    assert st[pu]["status"] == "applied" and st[bu]["status"] == "applied"
    assert st[bu]["result"]["bill_ref"]
    r2 = client.post("/api/v1/field/sync", json={"device_code": "DEV-TEST-1", "events": events}, headers=h).json()
    assert all(x["status"] == "already_applied" for x in r2["results"])
    # device bound to its agent
    assert client.post("/api/v1/field/sync", json={"device_code": "DEV-TEST-1", "events": []},
                       headers=as_("officer")).status_code == 403


# ------------------------------------------------------------------ self service & reports
def test_ussd(client, as_):
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h, name="Ussd Tester", phone="08036665544")["id"])
    url = "/ussd/change-me-ussd"
    assert client.post(url, data={"sessionId": "1", "phoneNumber": "+2348036665544", "text": ""}).text.startswith("CON")
    r = client.post(url, data={"sessionId": "1", "phoneNumber": "+2348036665544", "text": f"1*{b['bill_ref']}"}).text
    assert r.startswith("END") and "200.00" in r and "U**d T****r" in r
    r = client.post(url, data={"sessionId": "1", "phoneNumber": "+2348036665544", "text": "3"}).text
    assert b["bill_ref"] in r
    assert client.post("/ussd/wrong", data={"text": ""}).status_code == 403


def test_reports(client, as_):
    s = client.get("/api/v1/reports/summary", headers=as_("auditor")).json()
    assert s["billed_kobo"] > 0 and s["payments_received_kobo"] > 0 and 0 < s["collection_rate"] <= 1.5
    assert {h["code"] for h in s["by_head"]} >= {"DAILY_TICKET", "PROPERTY_TAX"}
    assert client.get("/api/v1/reports/daily?days=7", headers=as_("auditor")).status_code == 200
    assert client.get("/api/v1/reports/agents", headers=as_("auditor")).status_code == 200
    assert client.get("/api/v1/reports/baseline", headers=as_("auditor")).status_code == 200


def test_data_subject_export(client, as_):
    p = new_payer(client, as_("officer"))
    r = client.get(f"/api/v1/payers/{p['id']}/export", headers=as_("officer")).json()
    assert r["payer"]["id"] == p["id"] and "ledger" in r


def test_concurrent_payments_never_overpay_a_bill(client, as_):
    """Two providers report full payment for the same bill at the same instant: one is applied,
    the other is held in suspense. The bill is never driven below zero."""
    import threading
    h = as_("officer")
    b = new_daily_bill(client, h, new_payer(client, h)["id"])
    results, barrier = [], threading.Barrier(2)

    def worker(n):
        barrier.wait()
        results.append(pay(client, b["bill_ref"], 20000, ref=f"RACE-{n}-{uid()}").json())

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r["status"] for r in results) == ["applied", "suspense"]
    bill = client.get(f"/api/v1/bills/{b['bill_ref']}", headers=h).json()
    assert bill["balance_kobo"] == 0 and bill["paid_kobo"] == 20000


def test_device_registration_and_lost_phone(client, as_):
    from conftest import uid
    lst = client.get("/api/v1/field/devices", headers=as_("supervisor")).json()
    agent = next(a for a in lst["agents"] if a["username"] == "agent")
    code = "DEV-" + uid()[:4].upper().replace("0", "A") + "-NEW1"
    assert client.post("/api/v1/field/devices", json={"device_code": code, "user_id": agent["id"]},
                       headers=as_("officer")).status_code == 403          # officers cannot issue phones
    assert client.post("/api/v1/field/devices", json={"device_code": "bad code!", "user_id": agent["id"]},
                       headers=as_("supervisor")).status_code == 422
    d = client.post("/api/v1/field/devices", json={"device_code": code, "user_id": agent["id"]}, headers=as_("supervisor")).json()
    h = as_("agent")
    assert client.post("/api/v1/field/sync", json={"device_code": code, "events": []}, headers=h).status_code == 200
    assert client.post(f"/api/v1/field/devices/{d['id']}/deactivate", json={}, headers=as_("supervisor")).status_code == 200
    # the agent is signed out everywhere, and the lost phone can no longer upload
    assert client.post("/api/v1/field/sync", json={"device_code": code, "events": []}, headers=h).status_code == 401
    import conftest
    conftest._tokens.pop("agent", None)
    r = client.post("/api/v1/field/sync", json={"device_code": code, "events": []}, headers=as_("agent"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "device"
    rows = client.get("/api/v1/field/devices", headers=as_("supervisor")).json()["devices"]
    assert next(x for x in rows if x["device_code"] == code)["active"] is False
