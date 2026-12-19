# Integration contract

## Banks, payment service providers, POS and USSD aggregators

Each provider gets a `code` and a secret (`POST /api/v1/api-clients`, by an admin; the secret is
shown once) and a list of channels it may report: `bank_branch`, `transfer`, `card`, `ussd`,
`pos`, `direct_debit`. **There is no cash channel.**

### Signing

Every request carries:

```
X-IGR-Timestamp: <unix seconds>
X-IGR-Signature: hex( HMAC-SHA512( secret, timestamp + "." + message ) )
```

`message` is the raw request body for POST, and the URL path for GET. Requests more than
15 minutes off the server clock are refused.

### 1. Validate a reference before taking money

`GET /api/v1/providers/{code}/bills/{reference}`

The reference is a bill reference (`LG26-00001234-7`; the last digit is a Luhn check digit, and a
typo returns 422) or a payer number (`P0001234`). Response:

```json
{"valid": true, "type": "bill", "reference": "LG26-00001234-7", "payer_name": "A****e O*****o",
 "item": "Tenement rate", "amount_due_kobo": 1000000, "status": "unpaid", "due_date": "2027-01-30"}
```

### 2. Notify a completed payment

`POST /api/v1/providers/{code}/payments`

```json
{"provider_ref": "unique id in your system", "channel": "transfer",
 "bill_ref": "LG26-00001234-7", "amount_kobo": 1000000,
 "paid_at": "2026-12-17T10:15:00+01:00", "payer_phone": "08031234567",
 "collecting_account": "0123456789"}
```

The call is idempotent on `provider_ref`: retry as often as you like. A retry with the same
details returns the original result with `"duplicate": true`. The same `provider_ref` with a
different amount or reference returns 409 and is flagged in the audit log. The response shows how
the money was applied:

```json
{"duplicate": false, "payment_id": 812, "status": "applied",
 "allocations": [{"bill_ref": "LG26-00001234-7", "amount_kobo": 1000000, "receipt_no": "RC26000000913"}],
 "unapplied_kobo": 0}
```

`status` is `applied`, `part_applied` (overpayment: the rest goes to the payer's other bills,
oldest first, then into suspense) or `suspense` (unknown reference). Money is never rejected once
it has been paid. It is held and allocated later, with two-person approval.

### 3. Settlement statements

Finance uploads the collection account's statement as CSV
(`value_date, amount, bank_ref, provider_ref, narration`). Matching is by `provider_ref`, then by
a bill reference in the narration with the same amount within 3 days. Please put your
`provider_ref` on the statement line.

## USSD aggregator

`POST /ussd/{token}` with form fields `sessionId`, `serviceCode`, `phoneNumber`, `text`. Replies
start with `CON` (menu continues) or `END`. The menu: check a bill, verify a receipt, my unpaid
bills, how to pay. Payment itself goes through the payer's bank USSD with the bill reference.
Restrict the source IPs at the proxy as well as using the token.

## Receipts

* Public key: `GET /api/v1/receipts/public-key` (Ed25519, base64url raw key).
* QR content: `IGR1.<base64url(canonical JSON payload)>.<base64url(signature)>`. Canonical JSON
  has sorted keys, no spaces and UTF-8. Verify the signature over the decoded payload bytes.
* QR image: `GET /api/v1/receipts/{receipt_no}/qr.png`
* Human check: `GET /verify/{receipt_no}`

## Field app

1. An admin or supervisor registers the device to an agent: `POST /api/v1/field/devices` (or the
   portal's **Field devices** page). `GET /api/v1/field/devices` lists phones with their last sync;
   `POST /api/v1/field/devices/{id}/deactivate` blocks a lost phone and signs its agent out.
2. The app logs in (`POST /api/v1/auth/login`) and caches `GET /api/v1/field/bootstrap`.
3. Offline events are uploaded with `POST /api/v1/field/sync`:

```json
{"device_code": "DEV-AG1-0001", "events": [
  {"client_uuid": "…", "kind": "register_payer", "captured_at": "…", "payload": {"payer_type": "individual", "name": "…", "phone": "…"}},
  {"client_uuid": "…", "kind": "issue_bill", "captured_at": "…", "payload": {"item_code": "MKT_DAILY", "payer_client_uuid": "…"}},
  {"client_uuid": "…", "kind": "inspection", "captured_at": "…", "payload": {"qr": "IGR1.…", "result": "valid"}}]}
```

Each event returns `applied`, `already_applied` (safe to drop locally) or `rejected` with an
error the agent can act on. Possible duplicate payers found during sync are accepted and
reported back, so the office can review them later. An `unresolved` error means the event refers
to something not yet synced: send it again later. A 403 with code `device` means the phone is not
registered or was deactivated.

The reference client is the Android app in [`android/`](../android/README.md).
