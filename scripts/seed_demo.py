"""Demo data for training and demonstrations. ALL RATES HERE ARE ILLUSTRATIVE, not legal rates:
load the client's real rates, with their legal references, through the approval workflow."""
import random
from datetime import date, datetime, timedelta, timezone

from app import db
from app.db import Jsonb
from app.modules import payments
from app.modules.billing import BillIn, issue_bill
from app.modules.payers import AssetIn, PayerIn, create_asset, create_payer
from app.security import hash_password

DEMO_PASSWORD = "demo-password-1"
FIRST = ["Adaeze", "Chinedu", "Bola", "Ibrahim", "Ngozi", "Tunde", "Fatima", "Emeka", "Halima", "Segun", "Aisha",
         "Kelechi", "Yetunde", "Musa", "Ifeoma", "Usman", "Funmilayo", "Obinna", "Zainab", "Kunle"]
LAST = ["Okonkwo", "Adeyemi", "Bello", "Eze", "Abubakar", "Ogunleye", "Nwosu", "Danjuma", "Okafor", "Lawal"]


def seed():
    db.migrate()
    rnd = random.Random(42)
    with db.transaction() as conn:
        if db.one(conn, "SELECT 1 FROM users WHERE username='officer'"):
            print("demo data already present")
            return
        # A fictional area council in the Federal Capital Territory, with Abuja place names and coordinates.
        conn.execute("""UPDATE settings SET value = CASE key WHEN 'lga_name' THEN '"Demo Area Council"'::jsonb
                                                         ELSE '"Federal Capital Territory"'::jsonb END
                        WHERE key IN ('lga_name', 'state_name')""")
        lga = db.one(conn, "INSERT INTO locations (name, kind) VALUES ('Demo Area Council','lga') RETURNING id")["id"]
        wards = [db.one(conn, "INSERT INTO locations (name, kind, parent_id) VALUES (%s,'ward',%s) RETURNING id",
                        (f"{w} ward", lga))["id"] for w in ("Wuse", "Garki", "Karu")]
        market = db.one(conn, """INSERT INTO locations (name, kind, parent_id, lat, lng)
                                 VALUES ('Main Market, Wuse','market',%s,9.0735,7.4710) RETURNING id""", (wards[0],))["id"]
        park = db.one(conn, """INSERT INTO locations (name, kind, parent_id, lat, lng)
                               VALUES ('Motor Park, Karu','motor_park',%s,9.0190,7.5590) RETURNING id""", (wards[2],))["id"]
        users = {}
        for u, name, role, loc in [("system", "System jobs", "auditor", None), ("admin", "Ada Admin", "admin", None),
                                   ("officer", "Olu Officer", "revenue_officer", None),
                                   ("supervisor", "Sade Supervisor", "supervisor", None),
                                   ("agent1", "Aminu Agent", "field_agent", market), ("agent2", "Grace Agent", "field_agent", park),
                                   ("finance", "Femi Finance", "finance", None), ("auditor", "Amaka Auditor", "auditor", None)]:
            users[u] = db.one(conn, """INSERT INTO users (username, full_name, password_hash, role, location_id)
                                       VALUES (%s,%s,%s,%s,%s) RETURNING id, username""",
                              (u, name, hash_password(DEMO_PASSWORD), role, loc))
        conn.execute("INSERT INTO devices (device_code, user_id) VALUES ('DEV-AG1-0001',%s), ('DEV-AG2-0001',%s)",
                     (users["agent1"]["id"], users["agent2"]["id"]))
        for code, name, ch in [("demo_bank", "Demo Bank Plc", ["bank_branch", "transfer", "ussd", "card"]),
                               ("demo_pos", "Demo POS Aggregator", ["pos"])]:
            conn.execute("INSERT INTO api_clients (code, name, secret, channels) VALUES (%s,%s,%s,%s)",
                         (code, name, f"{code}-demo-secret", ch))
        items = [("MKT_DAILY", "DAILY_TICKET", "Market daily ticket", "flat", "daily", None, 0, 20000, None, 0, 0, 0),
                 ("TENEMENT", "PROPERTY_TAX", "Tenement rate", "percent_of_value", "annual", "property", 60, None, 50, 500000, 500, 30),
                 ("WASTE", "USER_CHARGE", "Waste collection (shops)", "flat", "monthly", "shop", 14, 150000, None, 0, 0, 0),
                 ("SIGNAGE", "HARMONISED", "Signage and advertisement", "per_unit", "annual", "signage", 30, 1000000, None, 0, 200, 30),
                 ("PARK_DAILY", "DAILY_TICKET", "Motor park daily ticket (per vehicle)", "flat", "daily", "vehicle", 0, 30000, None, 0, 0, 0)]
        for code, head, name, basis, freq, at, due, amt, bp, mn, pen, grace in items:
            iid = db.one(conn, """INSERT INTO revenue_items (code, head_code, name, basis, frequency, asset_type, due_days)
                                  VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (code, head, name, basis, freq, at, due))["id"]
            conn.execute("""INSERT INTO rates (item_id, amount_kobo, rate_bp, min_kobo, penalty_bp_per_month, penalty_grace_days,
                            penalty_cap_bp, valid, legal_reference, created_by, approved_by)
                            VALUES (%s,%s,%s,%s,%s,%s,2500,daterange('2026-01-01',NULL),'DEMO ONLY - not a legal rate',%s,%s)""",
                         (iid, amt, bp, mn, pen, grace, users["officer"]["id"], users["supervisor"]["id"]))
            for m in range(1, 7):   # pre-platform baseline from the old manual records
                conn.execute("INSERT INTO baselines VALUES (%s,%s,%s,'Legacy cash book (demo)')",
                             (iid, date(2026, m, 1), rnd.randint(50, 150) * 1_000_000))
        officer = dict(users["officer"])
        payers = []
        for i in range(30):
            name = f"{rnd.choice(FIRST)} {rnd.choice(LAST)}"
            biz = i % 4 == 0
            p = create_payer(conn, PayerIn(payer_type="business" if biz else "individual",
                                           name=(name + " Enterprises") if biz else name,
                                           phone=f"080{rnd.randint(10_000_000, 99_999_999)}",
                                           tin=f"{rnd.randint(10_000_000, 99_999_999)}-0001" if i % 3 == 0 else None,
                                           location_id=rnd.choice([market, park] + wards), confirm_not_duplicate=True),
                             officer)
            payers.append(p)
        bills = []
        today = date.today()
        for i, p in enumerate(payers):
            lat, lng = 9.02 + rnd.random() * 0.06, 7.46 + rnd.random() * 0.06
            if i % 2 == 0:
                a = create_asset(conn, AssetIn(payer_id=p["id"], asset_type="property", identifier=f"PRP-{1000 + i}",
                                               attributes={"assessed_value_kobo": rnd.randint(5, 60) * 100_000_000},
                                               lat=lat, lng=lng, location_id=p["location_id"]), officer)
                bills.append(issue_bill(conn, BillIn(payer_id=p["id"], item_code="TENEMENT", asset_id=a["id"],
                                                     period_start=date(today.year, 1, 1), notify=False), officer))
            if i % 3 == 0:
                s = create_asset(conn, AssetIn(payer_id=p["id"], asset_type="shop", identifier=f"MM-SHOP-{i:03d}",
                                               location_id=market, lat=9.0735, lng=7.4710), officer)
                bills.append(issue_bill(conn, BillIn(payer_id=p["id"], item_code="WASTE", asset_id=s["id"],
                                                     period_start=today.replace(day=1), notify=False), officer))
            if i % 2 == 1:
                for d in range(5):
                    bills.append(issue_bill(conn, BillIn(payer_id=p["id"], item_code="MKT_DAILY",
                                                         period_start=today - timedelta(days=d), notify=False),
                                            {"id": users["agent1"]["id"], "username": "agent1"}))
        bank = db.one(conn, "SELECT * FROM api_clients WHERE code='demo_bank'")
        pos = db.one(conn, "SELECT * FROM api_clients WHERE code='demo_pos'")
        n = 0
        for b in bills:
            if rnd.random() < 0.6:
                client = pos if b["amount_kobo"] < 100_000 else bank
                channel = "pos" if client is pos else rnd.choice(["bank_branch", "transfer", "ussd", "card"])
                amt = b["amount_kobo"] if rnd.random() < 0.85 else b["amount_kobo"] // 2
                n += 1
                pay = db.one(conn, """INSERT INTO payments (client_id, provider_ref, channel, bill_ref, amount_kobo, paid_at, raw)
                                      VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                             (client["id"], f"TXN{n:08d}", channel, b["bill_ref"], amt,
                              datetime.now(timezone.utc) - timedelta(hours=rnd.randint(1, 96)), Jsonb({"demo": True})))
                payments.auto_apply(conn, pay)
        # One payment with a mistyped reference lands in suspense, for the allocation workflow.
        db.one(conn, """INSERT INTO payments (client_id, provider_ref, channel, bill_ref, amount_kobo, paid_at, raw)
                        VALUES (%s,'TXN-BADREF-1','transfer','LG26-0000OOO1-0',2500000,now() - interval '3 days','{}') RETURNING id""",
               (bank["id"],))
        # A bank statement for the collection account: most payments settled, a few not (leakage
        # signals), plus one unexplained credit, so the reconciliation screen has realistic work.
        from app.modules.reconciliation import run_matching
        batch = db.one(conn, """INSERT INTO settlement_batches (bank, account_no, statement_date, file_sha256, uploaded_by)
                                VALUES ('Demo Bank Plc','0123456789',current_date - 1,'demo-statement',%s) RETURNING id""",
                       (users["finance"]["id"],))["id"]
        for pay_ in db.all_(conn, "SELECT * FROM payments WHERE provider_ref LIKE 'TXN0%%' ORDER BY id"):
            if rnd.random() < 0.9:
                conn.execute("""INSERT INTO settlement_lines (batch_id, value_date, amount_kobo, bank_ref, provider_ref, narration)
                                VALUES (%s,%s,%s,%s,%s,%s)""",
                             (batch, pay_["paid_at"].date() + timedelta(days=1), pay_["amount_kobo"], f"BNK{pay_['id']:06d}",
                              pay_["provider_ref"], f"COLLECTION {pay_['bill_ref']}"))
        conn.execute("""INSERT INTO settlement_lines (batch_id, value_date, amount_kobo, bank_ref, narration)
                        VALUES (%s,current_date - 2,1500000,'BNK999001','CASH DEP BY UNKNOWN')""", (batch,))
        run_matching(conn, users["finance"])
        print(f"demo seeded: {len(payers)} payers, {len(bills)} bills, {n} payments. "
              f"Logins: admin/officer/supervisor/agent1/finance/auditor, password '{DEMO_PASSWORD}'")
