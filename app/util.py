"""Small shared helpers: money, references, errors."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder


def err(status: int, code: str, message: str, **extra):
    return HTTPException(status_code=status, detail=jsonable_encoder({"code": code, "message": message, **extra}))


def naira(kobo: int | None) -> str:
    kobo = int(kobo or 0)
    sign = "-" if kobo < 0 else ""
    kobo = abs(kobo)
    return f"{sign}NGN {kobo // 100:,}.{kobo % 100:02d}"


LAGOS = ZoneInfo("Africa/Lagos")


def lagos_time(when: "datetime | str | None") -> str:
    """For people: '19 Dec 2026, 3:00 pm', in Nigerian time whatever the stored offset."""
    if not when:
        return ""
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    t = when.astimezone(LAGOS)
    return f"{t.day} {t:%b %Y}, {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"


def lagos_date(when: "datetime | str | None") -> str:
    if not when:
        return ""
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    return when.astimezone(LAGOS).date().isoformat()


CHANNEL_LABELS = {"transfer": "Bank transfer", "bank_branch": "Bank branch", "ussd": "USSD", "card": "Card",
                  "pos": "POS", "direct_debit": "Direct debit"}


def mul_bp(amount_kobo: int, bp: int) -> int:
    """amount * bp / 10000, rounded half up, integer kobo only."""
    return (amount_kobo * bp + 5000) // 10000


def luhn_digit(digits: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def luhn_ok(digits: str) -> bool:
    return digits.isdigit() and len(digits) > 1 and luhn_digit(digits[:-1]) == digits[-1]


def make_bill_ref(prefix: str, seq: int, today: date | None = None) -> str:
    """e.g. LG26-00001234-7. The check digit catches most mistyped references at the bank."""
    yy = (today or date.today()).strftime("%y")
    body = f"{yy}{seq:08d}"
    return f"{prefix}{yy}-{seq:08d}-{luhn_digit(body)}"


def bill_ref_valid(ref: str) -> bool:
    parts = ref.split("-")
    if len(parts) != 3:
        return False
    head, seq, check = parts
    yy = head[-2:]
    return luhn_ok(yy + seq + check)


def mask_name(name: str) -> str:
    """For public lookups: 'Adaeze Okonkwo' -> 'A***e O*****o'."""
    out = []
    for w in name.split():
        out.append(w if len(w) <= 2 else w[0] + "*" * (len(w) - 2) + w[-1])
    return " ".join(out)


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    return phone[:4] + "*" * max(0, len(phone) - 7) + phone[-3:]
