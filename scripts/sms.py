"""SMS delivery worker. Replace `deliver` with the contracted gateway's API call.
Runs from cron every minute; failed messages are retried up to 5 times."""
import logging

from app import db

log = logging.getLogger("sms")


def deliver(recipient: str, body: str) -> bool:
    log.info("SMS to %s: %s", recipient, body)   # gateway integration goes here
    return True


def send_pending(limit: int = 200) -> dict:
    sent = failed = 0
    with db.transaction() as conn:
        rows = conn.execute("""SELECT * FROM notifications WHERE status='queued' AND attempts < 5
                               ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""", (limit,)).fetchall()
        for n in rows:
            ok = False
            try:
                ok = deliver(n["recipient"], n["body"])
            except Exception:  # noqa: BLE001
                log.exception("send failed")
            if ok:
                conn.execute("UPDATE notifications SET status='sent', sent_at=now(), attempts=attempts+1 WHERE id=%s", (n["id"],))
                sent += 1
            else:
                conn.execute("""UPDATE notifications SET attempts=attempts+1,
                                status=CASE WHEN attempts+1>=5 THEN 'failed' ELSE 'queued' END WHERE id=%s""", (n["id"],))
                failed += 1
    return {"sent": sent, "failed": failed}
