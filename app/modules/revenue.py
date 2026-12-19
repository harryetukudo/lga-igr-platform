"""Revenue setup: heads, items, versioned rates, exemptions. Nothing is hard-coded:
the nine harmonised heads are reference data and every rate has an effective-date range
and a legal reference. New rates and exemptions take effect only through two-person approval."""
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..db import all_, get_conn, one
from ..security import User, audit, require
from ..util import err, mul_bp, naira

router = APIRouter(prefix="/api/v1/revenue", tags=["revenue setup"])


class ItemIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9_]{2,40}$")
    head_code: str
    name: str
    basis: str = Field(pattern="^(flat|percent_of_value|per_unit)$")
    frequency: str = Field(pattern="^(one_off|daily|monthly|quarterly|annual)$")
    asset_type: str | None = None
    due_days: int = Field(30, ge=0, le=365)


@router.get("/heads")
def heads(conn=Depends(get_conn), _: User = Depends(require("revenue.read"))):
    return all_(conn, "SELECT * FROM revenue_heads ORDER BY code")


@router.get("/items")
def items(on: date | None = None, conn=Depends(get_conn), _: User = Depends(require("revenue.read"))):
    on = on or date.today()
    return all_(conn, """SELECT i.*, r.id AS rate_id, r.amount_kobo, r.rate_bp, r.min_kobo,
                         r.penalty_bp_per_month, r.penalty_grace_days, r.penalty_cap_bp,
                         lower(r.valid) AS rate_from, upper(r.valid) AS rate_to, r.legal_reference
                         FROM revenue_items i LEFT JOIN rates r ON r.item_id=i.id AND r.valid @> %s::date
                         ORDER BY i.head_code, i.code""", (on,))


@router.post("/items", status_code=201)
def create_item(body: ItemIn, conn=Depends(get_conn), user: User = Depends(require("revenue.write"))):
    if not one(conn, "SELECT 1 FROM revenue_heads WHERE code=%s", (body.head_code,)):
        raise err(400, "bad_head", "Unknown revenue head")
    row = one(conn, """INSERT INTO revenue_items (code, head_code, name, basis, frequency, asset_type, due_days)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (code) DO NOTHING RETURNING *""",
              (body.code, body.head_code, body.name, body.basis, body.frequency, body.asset_type, body.due_days))
    if not row:
        raise err(409, "duplicate", "Item code already exists")
    audit(conn, user, "revenue_item.create", "revenue_item", row["id"], body.model_dump())
    return row


@router.get("/items/{code}/rates")
def rate_history(code: str, conn=Depends(get_conn), _: User = Depends(require("revenue.read"))):
    return all_(conn, """SELECT r.*, lower(r.valid) AS valid_from, upper(r.valid) AS valid_to
                         FROM rates r JOIN revenue_items i ON i.id=r.item_id WHERE i.code=%s
                         ORDER BY lower(r.valid)""", (code,))


# ------------------------------------------------------------------ used by approvals
def apply_rate(conn, payload: dict, requested_by: int, approved_by: int) -> dict:
    """Insert a new rate from `valid_from`; close the currently open-ended rate the day before."""
    item = one(conn, "SELECT * FROM revenue_items WHERE code=%s", (payload["item_code"],))
    if not item:
        raise err(400, "bad_item", "Unknown item")
    vf = date.fromisoformat(payload["valid_from"])
    vt = payload.get("valid_to")
    if one(conn, "SELECT 1 FROM rates WHERE item_id=%s AND lower(valid) >= %s", (item["id"], vf)):
        raise err(409, "rate_conflict", "A rate already starts on or after that date; rates cannot be rewritten")
    conn.execute("""UPDATE rates SET valid = daterange(lower(valid), %s) WHERE item_id=%s
                    AND upper_inf(valid) AND lower(valid) < %s""", (vf, item["id"], vf))
    return one(conn, """INSERT INTO rates (item_id, amount_kobo, rate_bp, min_kobo, penalty_bp_per_month,
                        penalty_grace_days, penalty_cap_bp, valid, legal_reference, created_by, approved_by)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,daterange(%s,%s),%s,%s,%s) RETURNING *""",
               (item["id"], payload.get("amount_kobo"), payload.get("rate_bp"), payload.get("min_kobo", 0),
                payload.get("penalty_bp_per_month", 0), payload.get("penalty_grace_days", 0),
                payload.get("penalty_cap_bp", 10000), vf, vt, payload.get("legal_reference"),
                requested_by, approved_by))


def apply_exemption(conn, payload: dict, requested_by: int, approved_by: int) -> dict:
    item = one(conn, "SELECT id FROM revenue_items WHERE code=%s", (payload["item_code"],))
    if not item:
        raise err(400, "bad_item", "Unknown item")
    return one(conn, """INSERT INTO exemptions (item_id, payer_id, asset_id, percent_bp, valid, reason,
                        legal_reference, requested_by, approved_by)
                        VALUES (%s,%s,%s,%s,daterange(%s,%s),%s,%s,%s,%s) RETURNING id""",
               (item["id"], payload.get("payer_id"), payload.get("asset_id"), payload["percent_bp"],
                payload["valid_from"], payload.get("valid_to"), payload["reason"],
                payload.get("legal_reference"), requested_by, approved_by))


# ------------------------------------------------------------------ calculation
def compute(conn, item: dict, on: date, *, payer_id: int, asset: dict | None, units: float, days: int) -> dict:
    rate = one(conn, "SELECT * FROM rates WHERE item_id=%s AND valid @> %s::date", (item["id"], on))
    if not rate:
        raise err(422, "no_rate", f"No approved rate for {item['code']} on {on}")
    if item["basis"] == "percent_of_value":
        value = (asset or {}).get("attributes", {}).get("assessed_value_kobo")
        if not value:
            raise err(422, "no_value", "Asset has no assessed_value_kobo")
        gross = max(rate["min_kobo"], mul_bp(int(value), rate["rate_bp"]))
        how = f"{rate['rate_bp']/100:.2f}% of assessed value {naira(value)} (minimum {naira(rate['min_kobo'])})"
    elif item["basis"] == "per_unit":
        gross = int(round(rate["amount_kobo"] * units))
        how = f"{naira(rate['amount_kobo'])} per unit x {units:g} units"
    else:
        gross = rate["amount_kobo"]
        how = f"flat rate {naira(rate['amount_kobo'])}"
    if item["frequency"] == "daily" and days > 1:
        gross *= days
        how += f" x {days} days"
    ex = one(conn, """SELECT id, percent_bp FROM exemptions WHERE item_id=%s AND valid @> %s::date
                      AND (payer_id=%s OR asset_id=%s) ORDER BY percent_bp DESC LIMIT 1""",
             (item["id"], on, payer_id, asset["id"] if asset else None))
    exempt = mul_bp(gross, ex["percent_bp"]) if ex else 0
    return {"rate": rate, "gross": gross, "exempt": exempt, "amount": gross - exempt,
            "calc": {"how": how, "rate_id": rate["id"], "legal_reference": rate["legal_reference"],
                     "exemption_id": ex["id"] if ex else None,
                     "exemption_bp": ex["percent_bp"] if ex else 0}}
