"""The append-only ledger. The only way money facts enter the system.

Sign convention (payer's view): CHARGE/PENALTY are positive (they owe more);
PAYMENT/ALLOCATION/WAIVER are negative (they owe less). REVERSAL negates one entry.
The database enforces append-only, exact reversals, single reversal per entry,
no over-allocation of a payment, and a SHA-256 hash chain across all entries.
"""
from ..db import one, all_
from ..util import err

NEGATIVE = {"PAYMENT", "ALLOCATION", "WAIVER"}
POSITIVE = {"CHARGE", "PENALTY"}


def post(conn, entry_type: str, payer_id: int, amount_kobo: int, *, bill_id=None, payment_id=None,
         approval_id=None, memo=None, user_id=None):
    if amount_kobo <= 0:
        raise ValueError("pass a positive amount; the sign is derived from the entry type")
    if entry_type in NEGATIVE:
        signed = -amount_kobo
    elif entry_type in POSITIVE:
        signed = amount_kobo
    else:
        raise ValueError(f"use reverse() for {entry_type}")
    return one(conn, """INSERT INTO ledger_entries
        (entry_type, bill_id, payer_id, payment_id, amount_kobo, approval_id, memo, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (entry_type, bill_id, payer_id, payment_id, signed, approval_id, memo, user_id))


def reverse(conn, entry_id: int, *, memo: str, approval_id=None, user_id=None):
    orig = one(conn, "SELECT * FROM ledger_entries WHERE id=%s", (entry_id,))
    if not orig:
        raise err(404, "not_found", "Ledger entry not found")
    if orig["entry_type"] == "REVERSAL":
        raise err(409, "invalid", "A reversal cannot itself be reversed; post a new entry")
    if one(conn, "SELECT 1 FROM ledger_entries WHERE reverses_entry_id=%s", (entry_id,)):
        raise err(409, "already_reversed", "This entry has already been reversed")
    return one(conn, """INSERT INTO ledger_entries
        (entry_type, bill_id, payer_id, payment_id, amount_kobo, reverses_entry_id, approval_id, memo, created_by)
        VALUES ('REVERSAL',%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (orig["bill_id"], orig["payer_id"], orig["payment_id"], -orig["amount_kobo"],
                entry_id, approval_id, memo, user_id))


def lock_bills(conn, bill_ids):
    """Serialise money movements per bill for the rest of the transaction. Advisory locks
    (key space 2) rather than SELECT ... FOR UPDATE, because the application's database role
    deliberately has no UPDATE privilege on bills. Sorted, so two transactions never deadlock."""
    ids = sorted({int(i) for i in bill_ids})
    if ids:
        conn.execute("SELECT pg_advisory_xact_lock(2, x::int) FROM unnest(%s::bigint[]) AS x ORDER BY x", (ids,))


def bill_balance(conn, bill_id: int) -> dict:
    return one(conn, "SELECT * FROM bill_balances WHERE bill_id=%s", (bill_id,))


def bill_status(bal: dict, has_open_objection=False) -> str:
    if bal["charged_kobo"] == 0 and bal["paid_kobo"] == 0:
        return "cancelled" if bal["amount_kobo"] > 0 else "exempt"
    if bal["balance_kobo"] <= 0:
        return "paid" if bal["paid_kobo"] > 0 else "settled"
    if has_open_objection:
        return "under_objection"
    return "part_paid" if bal["paid_kobo"] > 0 else "unpaid"


def entries_for_bill(conn, bill_id: int):
    return all_(conn, "SELECT * FROM ledger_entries WHERE bill_id=%s ORDER BY id", (bill_id,))
