"""Sync API for the offline-capable Android field app.

The app works with no network: it caches items, rates, locations and the receipt public key
(GET /bootstrap), captures events locally with a client-generated UUID, and uploads them in
batches when it finds signal. Each event is applied exactly once, however many times it is sent.
The app never records cash: traders pay by USSD/POS/transfer using the reference the app shows.

Event kinds:
  register_payer  {payer fields..., client_uuid}
  register_asset  {asset fields..., payer_client_uuid | payer_id}
  issue_bill      {item_code, period_start, days, payer_client_uuid | payer_id, asset_client_uuid | asset_id}
  inspection      {qr, result: valid|invalid|no_receipt, location_id, note}   compliance check of a trader
"""
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..db import Jsonb, all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import err
from . import receipts
from .billing import BillIn, issue_bill
from .payers import AssetIn, PayerIn, create_asset, create_payer

router = APIRouter(prefix="/api/v1/field", tags=["field app"])


class DeviceIn(BaseModel):
    device_code: str = Field(min_length=4, max_length=64, pattern=r"^[A-Z0-9-]+$")
    user_id: int


@router.post("/devices", status_code=201)
def register_device(body: DeviceIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("device.admin"))):
    u = one(conn, "SELECT role FROM users WHERE id=%s AND active", (body.user_id,))
    if not u or u["role"] != "field_agent":
        raise err(422, "not_agent", "Devices are issued to active field agents")
    row = one(conn, "INSERT INTO devices (device_code, user_id) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING *",
              (body.device_code, body.user_id))
    if not row:
        raise err(409, "duplicate", "Device already registered")
    audit(conn, user, "device.register", "device", row["id"], body.model_dump(), client_ip(request))
    return row


@router.get("/devices")
def list_devices(conn=Depends(get_conn), _: User = Depends(require("device.admin"))):
    """Phones issued to agents, when each last synced, and the agents a phone can be issued to."""
    devices = all_(conn, """SELECT d.id, d.device_code, d.active, d.registered_at, u.id AS user_id, u.username,
                            u.full_name, (SELECT max(received_at) FROM sync_events e WHERE e.device_id=d.id) AS last_sync,
                            (SELECT count(*) FROM sync_events e WHERE e.device_id=d.id) AS events_synced
                            FROM devices d JOIN users u ON u.id=d.user_id ORDER BY d.active DESC, d.id DESC""")
    agents = all_(conn, "SELECT id, username, full_name FROM users WHERE role='field_agent' AND active ORDER BY full_name")
    return {"devices": devices, "agents": agents}


@router.post("/devices/{device_id}/deactivate")
def deactivate_device(device_id: int, request: Request, conn=Depends(get_conn), user: User = Depends(require("device.admin"))):
    """For a lost, stolen or replaced phone: refuse its uploads and sign its agent out everywhere.
    Events it captured but never uploaded are lost with the phone, so ask the agent to sync first
    when the phone is simply being replaced."""
    d = one(conn, "UPDATE devices SET active=false WHERE id=%s AND active RETURNING *", (device_id,))
    if not d:
        raise err(404, "not_found", "No active device with that id")
    conn.execute("DELETE FROM sessions WHERE user_id=%s", (d["user_id"],))
    audit(conn, user, "device.deactivate", "device", device_id, {"device_code": d["device_code"]}, client_ip(request))
    return {"ok": True}


@router.get("/bootstrap")
def bootstrap(conn=Depends(get_conn), user: User = Depends(require("field.sync"))):
    today = date.today()
    return {
        "server_time": datetime.now().astimezone().isoformat(),
        "lga": setting(conn, "lga_name"),
        "receipt_public_key": receipts.public_key_b64(),
        "items": all_(conn, """SELECT i.code, i.name, i.head_code, i.basis, i.frequency, i.asset_type,
                               r.amount_kobo, r.rate_bp, r.min_kobo FROM revenue_items i
                               JOIN rates r ON r.item_id=i.id AND r.valid @> %s::date WHERE i.active""", (today,)),
        "locations": all_(conn, "SELECT id, name, kind, parent_id FROM locations"),
        "my_location_id": user["location_id"],
    }


class Event(BaseModel):
    client_uuid: uuid.UUID
    kind: str = Field(pattern="^(register_payer|register_asset|issue_bill|inspection)$")
    captured_at: datetime
    payload: dict


class SyncIn(BaseModel):
    device_code: str
    events: list[Event] = Field(max_length=500)


def _resolve(conn, table: str, payload: dict, id_key: str, uuid_key: str):
    if payload.get(id_key):
        return payload[id_key]
    if payload.get(uuid_key):
        r = one(conn, f"SELECT id FROM {table} WHERE client_uuid=%s", (payload[uuid_key],))
        if r:
            return r["id"]
    raise err(422, "unresolved", f"Cannot find {table[:-1]} for this event (sync its registration first)")


def _apply(conn, ev: Event, user: User) -> dict:
    p = dict(ev.payload)
    if ev.kind == "register_payer":
        p["client_uuid"] = str(ev.client_uuid)
        # In the field, an agent cannot resolve duplicates interactively; we accept and flag them.
        dups = None
        try:
            with conn.transaction():
                row = create_payer(conn, PayerIn(**p), user, source="field")
        except Exception as e:  # noqa: BLE001
            if getattr(e, "detail", {}).get("code") != "possible_duplicate":
                raise
            dups = e.detail["candidates"]
            row = create_payer(conn, PayerIn(**{**p, "confirm_not_duplicate": True}), user, source="field")
        return {"payer_id": row["id"], "payer_no": row["payer_no"], "possible_duplicates": dups}
    if ev.kind == "register_asset":
        p["payer_id"] = _resolve(conn, "payers", p, "payer_id", "payer_client_uuid")
        p["client_uuid"] = str(ev.client_uuid)
        row = create_asset(conn, AssetIn(**{k: v for k, v in p.items() if k != "payer_client_uuid"}), user)
        return {"asset_id": row["id"]}
    if ev.kind == "issue_bill":
        payer_id = _resolve(conn, "payers", p, "payer_id", "payer_client_uuid")
        asset_id = _resolve(conn, "assets", p, "asset_id", "asset_client_uuid") if (p.get("asset_id") or p.get("asset_client_uuid")) else None
        b = issue_bill(conn, BillIn(payer_id=payer_id, asset_id=asset_id, item_code=p["item_code"],
                                    period_start=p.get("period_start") or ev.captured_at.date(),
                                    days=p.get("days", 1), client_uuid=ev.client_uuid), user)
        return {"bill_ref": b["bill_ref"], "amount_kobo": b["amount_kobo"]}
    if ev.kind == "inspection":
        res = {"result": p.get("result")}
        if p.get("qr"):
            try:
                payload, sig = receipts.parse_qr(p["qr"])
                res["server_check"] = receipts.check_receipt(conn, payload["rn"]) if receipts.verify_signature(payload, sig) \
                    else {"valid": False, "reason": "forged"}
            except ValueError:
                res["server_check"] = {"valid": False, "reason": "unreadable"}
        return res
    raise err(400, "bad_kind", ev.kind)


@router.post("/sync")
def sync(body: SyncIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("field.sync"))):
    dev = one(conn, "SELECT * FROM devices WHERE device_code=%s AND active", (body.device_code,))
    if not dev or dev["user_id"] != user.id:
        raise err(403, "device", "This device is not registered to you")
    results = []
    for ev in sorted(body.events, key=lambda e: e.captured_at):   # registrations before the bills that use them
        seen = one(conn, "SELECT result FROM sync_events WHERE client_uuid=%s", (ev.client_uuid,))
        if seen:
            results.append({"client_uuid": str(ev.client_uuid), "status": "already_applied", "result": seen["result"]})
            continue
        try:
            with conn.transaction():
                res = _apply(conn, ev, user)
                conn.execute("""INSERT INTO sync_events (client_uuid, device_id, kind, captured_at, payload, result)
                                VALUES (%s,%s,%s,%s,%s,%s)""",
                             (ev.client_uuid, dev["id"], ev.kind, ev.captured_at, Jsonb(ev.payload), Jsonb(res)))
            results.append({"client_uuid": str(ev.client_uuid), "status": "applied", "result": res})
        except Exception as e:  # noqa: BLE001 - per-event errors go back to the device for the agent to fix
            detail = getattr(e, "detail", None) or {"code": "error", "message": str(e)}
            results.append({"client_uuid": str(ev.client_uuid), "status": "rejected", "error": detail})
    audit(conn, user, "field.sync", "device", dev["id"],
          {"events": len(body.events), "applied": sum(r["status"] == "applied" for r in results)}, client_ip(request))
    return {"results": results}
