#!/usr/bin/env python3
"""Operations CLI.

  python manage.py migrate
  python manage.py create-user <username> <role> "<Full Name>"   (prompts for password)
  python manage.py seed-demo                  demo LGA, users, items, rates, payers, bills, payments
  python manage.py daily [--as-of YYYY-MM-DD] penalties + reminders (run from cron each morning)
  python manage.py send-notifications         deliver queued SMS through the configured gateway
  python manage.py verify-chains              recompute ledger + audit hash chains (exit 1 if broken)
"""
import argparse
import getpass
import sys
from datetime import date

from app import db
from app.security import hash_password


def cmd_migrate(_):
    db.migrate()
    print("migrations applied")


def cmd_create_user(a):
    pw = a.password or getpass.getpass("Password (min 10 chars): ")
    if len(pw) < 10:
        sys.exit("password too short")
    with db.transaction() as conn:
        conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (%s,%s,%s,%s)",
                     (a.username, a.full_name, hash_password(pw), a.role))
        from app.security import audit
        audit(conn, "cli", "user.create", "user", a.username, {"role": a.role})
    print(f"created {a.username} ({a.role})")


def cmd_daily(a):
    from app.modules.enforcement import run_penalties
    as_of = date.fromisoformat(a.as_of) if a.as_of else date.today()
    with db.transaction() as conn:
        system = db.one(conn, "SELECT id, username FROM users WHERE username='system'")
        res = run_penalties(conn, as_of, system and system["id"])
        from app.security import audit
        audit(conn, "cli", "daily.penalties", details=res)
    print(res)


def cmd_send(_):
    from scripts.sms import send_pending
    print(send_pending())


def cmd_verify(_):
    with db.transaction() as conn:
        bad = False
        for t in ("ledger_entries", "audit_log"):
            r = db.one(conn, "SELECT * FROM verify_chain(%s)", (t,))
            print(f"{t}: {r['rows_checked']} rows, head {r['head_hash'][:16]}..., "
                  + ("INTACT" if r["first_bad_id"] is None else f"BROKEN at id {r['first_bad_id']}"))
            bad |= r["first_bad_id"] is not None
    sys.exit(1 if bad else 0)


def cmd_seed(_):
    from scripts.seed_demo import seed
    seed()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(required=True)
    sub.add_parser("migrate").set_defaults(f=cmd_migrate)
    c = sub.add_parser("create-user")
    c.add_argument("username"); c.add_argument("role"); c.add_argument("full_name")
    c.add_argument("--password")
    c.set_defaults(f=cmd_create_user)
    d = sub.add_parser("daily"); d.add_argument("--as-of"); d.set_defaults(f=cmd_daily)
    sub.add_parser("send-notifications").set_defaults(f=cmd_send)
    sub.add_parser("verify-chains").set_defaults(f=cmd_verify)
    sub.add_parser("seed-demo").set_defaults(f=cmd_seed)
    a = p.parse_args()
    a.f(a)
