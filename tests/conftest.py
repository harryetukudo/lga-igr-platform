import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import date

import psycopg
import pytest

ADMIN_URL = os.environ.get("IGR_TEST_ADMIN_URL", "postgresql://postgres@localhost:5432/postgres")
TEST_URL = os.environ.get("IGR_TEST_DATABASE_URL", "postgresql://postgres@localhost:5432/igr_test")
os.environ["IGR_DATABASE_URL"] = TEST_URL
os.environ.setdefault("IGR_RECEIPT_KEY", "/tmp/igr-test-receipt-key.pem")

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402

PW = "test-password-123"
BANK_SECRET = "bank-secret"


@pytest.fixture(scope="session", autouse=True)
def database():
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS igr_test WITH (FORCE)")
        c.execute("CREATE DATABASE igr_test")
    db.reset_pool(TEST_URL)
    db.migrate(TEST_URL)
    with db.transaction() as conn:
        loc = db.one(conn, "INSERT INTO locations (name, kind) VALUES ('Test Market','market') RETURNING id")["id"]
        for u, role in [("officer", "revenue_officer"), ("officer2", "revenue_officer"), ("supervisor", "supervisor"),
                        ("supervisor2", "supervisor"), ("agent", "field_agent"), ("finance", "finance"),
                        ("auditor", "auditor"), ("admin", "admin")]:
            conn.execute("INSERT INTO users (username, full_name, password_hash, role, location_id) VALUES (%s,%s,%s,%s,%s)",
                         (u, u.title(), hash_password(PW), role, loc))
        sup = db.one(conn, "SELECT id FROM users WHERE username='supervisor'")["id"]
        off = db.one(conn, "SELECT id FROM users WHERE username='officer'")["id"]
        conn.execute("INSERT INTO api_clients (code, name, secret, channels) VALUES ('bank','Bank',%s,%s), ('pos','POS','pos-secret',%s)",
                     (BANK_SECRET, ["bank_branch", "transfer", "ussd", "card"], ["pos"]))
        for code, head, basis, freq, at, due, amt, bp, mn, pen, grace in [
            ("DAILY", "DAILY_TICKET", "flat", "daily", None, 0, 20000, None, 0, 0, 0),
            ("TENEMENT", "PROPERTY_TAX", "percent_of_value", "annual", "property", 30, None, 50, 500000, 500, 0),
            ("WASTE", "USER_CHARGE", "flat", "monthly", "shop", 14, 150000, None, 0, 0, 0)]:
            iid = db.one(conn, """INSERT INTO revenue_items (code, head_code, name, basis, frequency, asset_type, due_days)
                                  VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (code, head, code.title(), basis, freq, at, due))["id"]
            conn.execute("""INSERT INTO rates (item_id, amount_kobo, rate_bp, min_kobo, penalty_bp_per_month, penalty_grace_days,
                            penalty_cap_bp, valid, legal_reference, created_by, approved_by)
                            VALUES (%s,%s,%s,%s,%s,%s,2000,daterange('2020-01-01',NULL),'test',%s,%s)""",
                         (iid, amt, bp, mn, pen, grace, off, sup))
        agent = db.one(conn, "SELECT id FROM users WHERE username='agent'")["id"]
        conn.execute("INSERT INTO devices (device_code, user_id) VALUES ('DEV-TEST-1', %s)", (agent,))
    yield
    db.reset_pool()


@pytest.fixture(scope="session")
def client():
    return TestClient(app)


_tokens = {}


def login(client, username):
    if username not in _tokens:
        r = client.post("/api/v1/auth/login", json={"username": username, "password": PW})
        assert r.status_code == 200, r.text
        _tokens[username] = r.json()["token"]
    return {"Authorization": f"Bearer {_tokens[username]}"}


@pytest.fixture
def as_(client):
    return lambda u: login(client, u)


def signed_post(client, code, body: dict, secret=BANK_SECRET, ts=None):
    raw = json.dumps(body).encode()
    ts = str(ts or int(time.time()))
    sig = hmac.new(secret.encode(), ts.encode() + b"." + raw, hashlib.sha512).hexdigest()
    return client.post(f"/api/v1/providers/{code}/payments", content=raw,
                       headers={"X-IGR-Timestamp": ts, "X-IGR-Signature": sig, "Content-Type": "application/json"})


def signed_get(client, code, path, secret=BANK_SECRET):
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), ts.encode() + b"." + path.encode(), hashlib.sha512).hexdigest()
    return client.get(path, headers={"X-IGR-Timestamp": ts, "X-IGR-Signature": sig})


def uid():
    return str(uuid.uuid4())


def new_payer(client, h, name=None, **kw):
    body = {"payer_type": "individual", "name": name or f"Payer {uid()[:8]}", "confirm_not_duplicate": True, **kw}
    r = client.post("/api/v1/payers", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def new_daily_bill(client, h, payer_id, day=None):
    r = client.post("/api/v1/bills", json={"payer_id": payer_id, "item_code": "DAILY",
                                           "period_start": str(day or date.today())}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def pay(client, bill_ref, amount, ref=None, channel="transfer", paid_at=None):
    return signed_post(client, "bank", {"provider_ref": ref or f"T-{uid()}", "channel": channel, "bill_ref": bill_ref,
                                        "amount_kobo": amount, "paid_at": paid_at or "2026-12-17T10:00:00+01:00"})
