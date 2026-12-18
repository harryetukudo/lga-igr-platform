"""Dashboards and pilot measurement."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends

from ..db import all_, get_conn, one
from ..security import User, require

router = APIRouter(prefix="/api/v1/reports", tags=["dashboards"])


@router.get("/summary")
def summary(date_from: date | None = None, date_to: date | None = None, conn=Depends(get_conn),
            _: User = Depends(require("report.read"))):
    date_to = date_to or date.today()
    date_from = date_from or date_to.replace(day=1)
    rng = (date_from, date_to)
    billed = one(conn, """SELECT coalesce(sum(amount_kobo),0) AS k, count(*) AS n FROM ledger_entries
                          WHERE entry_type='CHARGE' AND created_at::date BETWEEN %s AND %s""", rng)
    reversed_charges = one(conn, """SELECT coalesce(sum(l.amount_kobo),0) AS k FROM ledger_entries l
                                    JOIN ledger_entries o ON o.id=l.reverses_entry_id
                                    WHERE o.entry_type='CHARGE' AND l.created_at::date BETWEEN %s AND %s""", rng)["k"]
    received = one(conn, """SELECT coalesce(sum(amount_kobo),0) AS k, count(*) AS n FROM payments
                            WHERE paid_at::date BETWEEN %s AND %s""", rng)
    by_head = all_(conn, """SELECT h.code, h.name,
                            coalesce(sum(l.amount_kobo) FILTER (WHERE l.entry_type='CHARGE'),0) AS billed_kobo,
                            coalesce(-sum(l.amount_kobo) FILTER (WHERE l.entry_type IN ('PAYMENT','ALLOCATION')),0) AS collected_kobo
                            FROM revenue_heads h LEFT JOIN revenue_items i ON i.head_code=h.code
                            LEFT JOIN bills b ON b.item_id=i.id
                            LEFT JOIN ledger_entries l ON l.bill_id=b.id AND l.created_at::date BETWEEN %s AND %s
                            GROUP BY h.code, h.name ORDER BY collected_kobo DESC""", rng)
    by_channel = all_(conn, """SELECT channel, count(*) AS n, sum(amount_kobo) AS kobo FROM payments
                               WHERE paid_at::date BETWEEN %s AND %s GROUP BY channel ORDER BY kobo DESC""", rng)
    by_location = all_(conn, """SELECT coalesce(loc.name,'(unassigned)') AS location,
                                coalesce(-sum(l.amount_kobo),0) AS collected_kobo
                                FROM ledger_entries l JOIN payers p ON p.id=l.payer_id LEFT JOIN locations loc ON loc.id=p.location_id
                                WHERE l.entry_type IN ('PAYMENT','ALLOCATION') AND l.created_at::date BETWEEN %s AND %s
                                GROUP BY 1 ORDER BY 2 DESC""", rng)
    outstanding = one(conn, """SELECT coalesce(sum(balance_kobo) FILTER (WHERE balance_kobo>0),0) AS total,
                               coalesce(sum(balance_kobo) FILTER (WHERE balance_kobo>0 AND due_date<current_date),0) AS overdue
                               FROM bill_balances""")
    suspense = one(conn, "SELECT coalesce(sum(unapplied_kobo),0) AS k, count(*) FILTER (WHERE unapplied_kobo>0) AS n FROM payment_allocation")
    unsettled = one(conn, """SELECT coalesce(sum(amount_kobo),0) AS k, count(*) AS n FROM payments p
                             WHERE NOT EXISTS (SELECT 1 FROM recon_matches m WHERE m.payment_id=p.id)
                               AND p.paid_at < now() - interval '2 days'""")
    waived = one(conn, """SELECT coalesce(-sum(amount_kobo),0) AS k FROM ledger_entries
                          WHERE entry_type='WAIVER' AND created_at::date BETWEEN %s AND %s""", rng)["k"]
    net_billed = billed["k"] + reversed_charges
    collected = sum(r["collected_kobo"] for r in by_head)
    return {
        "period": {"from": date_from, "to": date_to},
        "billed_kobo": net_billed, "bills_issued": billed["n"],
        "payments_received_kobo": received["k"], "payments_count": received["n"],
        "collected_against_bills_kobo": collected,
        "collection_rate": round(collected / net_billed, 4) if net_billed else None,
        "waived_kobo": waived,
        "outstanding_kobo": outstanding["total"], "overdue_kobo": outstanding["overdue"],
        "suspense_kobo": suspense["k"], "suspense_count": suspense["n"],
        "unsettled_kobo": unsettled["k"], "unsettled_count": unsettled["n"],
        "by_head": by_head, "by_channel": by_channel, "by_location": by_location,
    }


@router.get("/daily")
def daily(days: int = 30, conn=Depends(get_conn), _: User = Depends(require("report.read"))):
    start = date.today() - timedelta(days=days - 1)
    return all_(conn, """SELECT d::date AS day,
                         coalesce((SELECT sum(amount_kobo) FROM payments WHERE paid_at::date=d::date),0) AS received_kobo,
                         coalesce((SELECT sum(amount_kobo) FROM ledger_entries WHERE entry_type='CHARGE' AND created_at::date=d::date),0) AS billed_kobo
                         FROM generate_series(%s::date, current_date, '1 day') d ORDER BY d""", (start,))


@router.get("/baseline")
def baseline(conn=Depends(get_conn), _: User = Depends(require("report.read"))):
    """Pilot scorecard: collections per item per month against the pre-platform baseline."""
    return all_(conn, """WITH actual AS (
                           SELECT b.item_id, date_trunc('month', l.created_at)::date AS month, -sum(l.amount_kobo) AS kobo
                           FROM ledger_entries l JOIN bills b ON b.id=l.bill_id
                           WHERE l.entry_type IN ('PAYMENT','ALLOCATION') GROUP BY 1,2)
                         SELECT i.code, i.name, coalesce(a.month, bl.month) AS month,
                                bl.amount_kobo AS baseline_kobo, coalesce(a.kobo,0) AS actual_kobo,
                                CASE WHEN bl.amount_kobo > 0 THEN round(coalesce(a.kobo,0)::numeric / bl.amount_kobo - 1, 4) END AS change
                         FROM baselines bl FULL JOIN actual a ON a.item_id=bl.item_id AND a.month=bl.month
                         JOIN revenue_items i ON i.id=coalesce(a.item_id, bl.item_id)
                         ORDER BY i.code, month""")


@router.get("/agents")
def agents(days: int = 7, conn=Depends(get_conn), _: User = Depends(require("report.read"))):
    """Field agent activity: enumeration, bills issued and how much of what they billed was paid."""
    return all_(conn, """SELECT u.id, u.full_name, loc.name AS location,
                         (SELECT count(*) FROM payers p WHERE p.created_by=u.id AND p.created_at > now() - make_interval(days => %s)) AS payers_registered,
                         count(b.id) AS bills_issued, coalesce(sum(bb.amount_kobo),0) AS billed_kobo,
                         coalesce(sum(bb.paid_kobo),0) AS paid_kobo
                         FROM users u LEFT JOIN locations loc ON loc.id=u.location_id
                         LEFT JOIN bills b ON b.created_by=u.id AND b.created_at > now() - make_interval(days => %s)
                         LEFT JOIN bill_balances bb ON bb.bill_id=b.id
                         WHERE u.role='field_agent' GROUP BY u.id, u.full_name, loc.name ORDER BY billed_kobo DESC""",
                (days, days))
