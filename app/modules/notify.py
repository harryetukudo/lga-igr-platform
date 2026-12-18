"""Outbound SMS/email via an outbox table. A worker (scripts/send_notifications.py) delivers
them through whichever SMS gateway the LGA contracts. Messages survive network outages."""
from fastapi import APIRouter, Depends

from ..db import all_, get_conn, one
from ..security import User, require

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def queue_sms(conn, phone: str, body: str, kind: str, payer_id=None, bill_id=None):
    return one(conn, """INSERT INTO notifications (channel, recipient, body, kind, payer_id, bill_id)
                        VALUES ('sms',%s,%s,%s,%s,%s) RETURNING id""", (phone, body[:459], kind, payer_id, bill_id))


@router.get("")
def list_notifications(status: str | None = None, limit: int = 100, conn=Depends(get_conn),
                       _: User = Depends(require("report.read"))):
    return all_(conn, """SELECT * FROM notifications WHERE (%s::text IS NULL OR status=%s)
                         ORDER BY id DESC LIMIT %s""", (status, status, min(limit, 500)))
