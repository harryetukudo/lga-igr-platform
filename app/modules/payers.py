"""Payer registry and asset records.

Duplicate control: an exact Tax ID match is refused outright. A matching phone number, or a
similar name in the same location, returns the candidates. The officer then links to an
existing payer or confirms that this is a new one (the confirmation is audited).
Every view of a payer's full record is logged, as the NDPA requires accountability for access
to personal data."""
import re
import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..db import Jsonb, all_, get_conn, one, setting
from ..security import User, audit, client_ip, require
from ..util import err

router = APIRouter(prefix="/api/v1", tags=["payers & assets"])


def norm_phone(p: str | None) -> str | None:
    if not p:
        return None
    d = re.sub(r"\D", "", p)
    if d.startswith("234"):
        d = "0" + d[3:]
    if len(d) != 11 or not d.startswith("0"):
        raise err(422, "bad_phone", "Phone must be a Nigerian number, e.g. 08031234567")
    return d


class PayerIn(BaseModel):
    payer_type: str = Field(pattern="^(individual|business|government|ngo)$")
    name: str = Field(min_length=2, max_length=200)
    tin: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    location_id: int | None = None
    consent_sms: bool = True
    confirm_not_duplicate: bool = False
    client_uuid: uuid.UUID | None = None


class PayerPatch(BaseModel):
    tin: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    location_id: int | None = None
    consent_sms: bool | None = None


def find_duplicates(conn, name: str, phone: str | None, location_id: int | None):
    return all_(conn, """SELECT id, payer_no, name, phone, tin, location_id,
                         round(similarity(lower(name), lower(%s))::numeric, 2) AS name_similarity
                         FROM payers WHERE status='active' AND (
                           (%s::text IS NOT NULL AND phone = %s)
                           OR (similarity(lower(name), lower(%s)) > 0.55
                               AND (%s::bigint IS NULL OR location_id IS NOT DISTINCT FROM %s)))
                         ORDER BY name_similarity DESC LIMIT 10""",
                (name, phone, phone, name, location_id, location_id))


def create_payer(conn, body: PayerIn, user: dict, source="office", ip=None):
    if body.client_uuid:
        existing = one(conn, "SELECT * FROM payers WHERE client_uuid=%s", (body.client_uuid,))
        if existing:
            return existing
    phone = norm_phone(body.phone)
    tin = body.tin.strip() if body.tin else None
    if tin:
        if not re.fullmatch(setting(conn, "tin_pattern"), tin):
            raise err(422, "bad_tin", "Tax ID format not recognised")
        hit = one(conn, "SELECT id, payer_no, name FROM payers WHERE tin=%s", (tin,))
        if hit:
            raise err(409, "duplicate_tin", "A payer with this Tax ID already exists", existing=hit)
    if not body.confirm_not_duplicate:
        cands = find_duplicates(conn, body.name, phone, body.location_id)
        if cands:
            raise err(409, "possible_duplicate", "Possible duplicate payers found. Link to one, "
                      "or resend with confirm_not_duplicate=true", candidates=cands)
    seq = one(conn, "SELECT nextval('payer_no_seq') AS n")["n"]
    row = one(conn, """INSERT INTO payers (payer_no, tin, payer_type, name, phone, email, address, location_id,
                       consent_sms, source, client_uuid, created_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
              (f"P{seq:07d}", tin, body.payer_type, body.name.strip(), phone, body.email, body.address,
               body.location_id, body.consent_sms, source, body.client_uuid, user.get("id")))
    audit(conn, user, "payer.create", "payer", row["id"],
          {"confirmed_not_duplicate": body.confirm_not_duplicate, "source": source}, ip)
    return row


@router.post("/payers", status_code=201)
def post_payer(body: PayerIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("payer.write"))):
    return create_payer(conn, body, user, ip=client_ip(request))


@router.get("/payers")
def search_payers(q: str = "", location_id: int | None = None, limit: int = 50,
                  conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    q = q.strip()
    return all_(conn, """SELECT id, payer_no, tin, payer_type, name, phone, location_id, status FROM payers
                         WHERE (%s = '' OR payer_no = upper(%s) OR tin = %s OR phone = %s
                                OR lower(name) LIKE '%%' || lower(%s) || '%%')
                           AND (%s::bigint IS NULL OR location_id = %s)
                         ORDER BY name LIMIT %s""",
                (q, q, q, q, q, location_id, location_id, min(limit, 200)))


@router.get("/payers/{payer_id}")
def get_payer(payer_id: int, request: Request, conn=Depends(get_conn), user: User = Depends(require("payer.read"))):
    p = one(conn, "SELECT * FROM payers WHERE id=%s", (payer_id,))
    if not p:
        raise err(404, "not_found", "Payer not found")
    audit(conn, user, "payer.view", "payer", payer_id, ip=client_ip(request))
    p["assets"] = all_(conn, "SELECT * FROM assets WHERE payer_id=%s ORDER BY id", (payer_id,))
    p["bills"] = all_(conn, """SELECT bb.*, i.code AS item_code, i.name AS item_name FROM bill_balances bb
                               JOIN revenue_items i ON i.id=bb.item_id WHERE bb.payer_id=%s ORDER BY bb.bill_id DESC""",
                      (payer_id,))
    p["outstanding_kobo"] = sum(max(0, b["balance_kobo"]) for b in p["bills"])
    return p


@router.patch("/payers/{payer_id}")
def patch_payer(payer_id: int, body: PayerPatch, request: Request, conn=Depends(get_conn),
                user: User = Depends(require("payer.write"))):
    old = one(conn, "SELECT * FROM payers WHERE id=%s FOR UPDATE", (payer_id,))
    if not old:
        raise err(404, "not_found", "Payer not found")
    changes = body.model_dump(exclude_unset=True)
    if "phone" in changes:
        changes["phone"] = norm_phone(changes["phone"])
    if changes.get("tin"):
        if not re.fullmatch(setting(conn, "tin_pattern"), changes["tin"]):
            raise err(422, "bad_tin", "Tax ID format not recognised")
        if one(conn, "SELECT 1 FROM payers WHERE tin=%s AND id<>%s", (changes["tin"], payer_id)):
            raise err(409, "duplicate_tin", "Another payer already has this Tax ID")
    if not changes:
        return old
    sets = ", ".join(f"{k}=%s" for k in changes)
    row = one(conn, f"UPDATE payers SET {sets} WHERE id=%s RETURNING *", (*changes.values(), payer_id))
    audit(conn, user, "payer.update", "payer", payer_id,
          {k: {"from": old[k], "to": v} for k, v in changes.items() if old[k] != v}, client_ip(request))
    return row


@router.get("/payers/{payer_id}/statement")
def statement(payer_id: int, conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    rows = all_(conn, """SELECT l.id, l.created_at, l.entry_type, l.amount_kobo, b.bill_ref, l.memo,
                         sum(l.amount_kobo) OVER (ORDER BY l.id) AS running_balance_kobo
                         FROM ledger_entries l LEFT JOIN bills b ON b.id=l.bill_id
                         WHERE l.payer_id=%s ORDER BY l.id""", (payer_id,))
    credit = one(conn, """SELECT coalesce(sum(unapplied_kobo),0) AS c FROM payment_allocation pa
                          WHERE pa.id IN (SELECT payment_id FROM ledger_entries WHERE payer_id=%s)""", (payer_id,))["c"]
    return {"entries": rows, "balance_kobo": rows[-1]["running_balance_kobo"] if rows else 0,
            "unapplied_credit_kobo": credit}


@router.get("/payers/{payer_id}/export")
def export_personal_data(payer_id: int, request: Request, conn=Depends(get_conn),
                         user: User = Depends(require("payer.write"))):
    """Data subject access request (NDPA 2023): everything held about this payer."""
    p = one(conn, "SELECT * FROM payers WHERE id=%s", (payer_id,))
    if not p:
        raise err(404, "not_found", "Payer not found")
    audit(conn, user, "payer.export", "payer", payer_id, ip=client_ip(request))
    return {"payer": p,
            "assets": all_(conn, "SELECT * FROM assets WHERE payer_id=%s", (payer_id,)),
            "bills": all_(conn, "SELECT * FROM bills WHERE payer_id=%s", (payer_id,)),
            "ledger": all_(conn, "SELECT * FROM ledger_entries WHERE payer_id=%s ORDER BY id", (payer_id,)),
            "receipts": all_(conn, "SELECT r.* FROM receipts r JOIN ledger_entries l ON l.id=r.ledger_entry_id WHERE l.payer_id=%s", (payer_id,)),
            "notifications": all_(conn, "SELECT * FROM notifications WHERE payer_id=%s", (payer_id,)),
            "objections": all_(conn, "SELECT * FROM objections WHERE payer_id=%s", (payer_id,))}


# ------------------------------------------------------------------ assets
class AssetIn(BaseModel):
    payer_id: int
    asset_type: str = Field(pattern="^(property|shop|stall|vehicle|signage|other)$")
    identifier: str = Field(min_length=1, max_length=80)
    description: str | None = None
    attributes: dict = {}
    location_id: int | None = None
    lat: float | None = Field(None, ge=4.0, le=14.0)     # Nigeria's bounding box
    lng: float | None = Field(None, ge=2.6, le=14.7)
    client_uuid: uuid.UUID | None = None


def create_asset(conn, body: AssetIn, user: dict, ip=None):
    if body.client_uuid:
        existing = one(conn, "SELECT * FROM assets WHERE client_uuid=%s", (body.client_uuid,))
        if existing:
            return existing
    if not one(conn, "SELECT 1 FROM payers WHERE id=%s AND status='active'", (body.payer_id,)):
        raise err(404, "not_found", "Payer not found")
    ident = body.identifier.strip().upper()
    hit = one(conn, "SELECT id, payer_id FROM assets WHERE asset_type=%s AND identifier=%s", (body.asset_type, ident))
    if hit:
        raise err(409, "duplicate_asset", "This asset is already registered", existing=hit)
    row = one(conn, """INSERT INTO assets (payer_id, asset_type, identifier, description, attributes, location_id,
                       lat, lng, client_uuid, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
              (body.payer_id, body.asset_type, ident, body.description, Jsonb(body.attributes),
               body.location_id, body.lat, body.lng, body.client_uuid, user.get("id")))
    audit(conn, user, "asset.create", "asset", row["id"], {"type": body.asset_type, "identifier": ident}, ip)
    return row


@router.post("/assets", status_code=201)
def post_asset(body: AssetIn, request: Request, conn=Depends(get_conn), user: User = Depends(require("asset.write"))):
    return create_asset(conn, body, user, client_ip(request))


@router.get("/assets/map")
def asset_map(asset_type: str | None = None, conn=Depends(get_conn), _: User = Depends(require("payer.read"))):
    """GeoJSON of mapped assets with their outstanding balance, for the enforcement map."""
    rows = all_(conn, """SELECT a.id, a.asset_type, a.identifier, a.lat, a.lng, p.name AS payer,
                         coalesce((SELECT sum(greatest(bb.balance_kobo,0)) FROM bills b
                                   JOIN bill_balances bb ON bb.bill_id=b.id WHERE b.asset_id=a.id),0) AS outstanding_kobo
                         FROM assets a JOIN payers p ON p.id=a.payer_id
                         WHERE a.lat IS NOT NULL AND a.active AND (%s::text IS NULL OR a.asset_type=%s)""",
                (asset_type, asset_type))
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(r["lng"]), float(r["lat"])]},
         "properties": {k: r[k] for k in ("id", "asset_type", "identifier", "payer", "outstanding_kobo")}}
        for r in rows]}


@router.get("/locations")
def locations(conn=Depends(get_conn), _: User = Depends(require("revenue.read"))):
    return all_(conn, "SELECT * FROM locations ORDER BY kind, name")
