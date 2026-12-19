# Architecture

## Shape: a modular monolith

One deployable application (FastAPI, Python) on one PostgreSQL database. Each module in
`app/modules/` owns its own routes and logic. Modules call each other through plain functions,
and every API request runs in **one database transaction**, so a bill, its ledger charge, its SMS
and its audit entry are saved together or not at all.

Why a monolith: an LGA revenue team needs something one small team can run, back up and audit.
The module boundaries are clean enough that payments or reporting could be split out later if
volumes demand it. At LGA scale they almost certainly won't: a few hundred thousand payers and a
few million transactions a year sit comfortably on one well-run PostgreSQL server.

```
            Staff portal (web)     Android field app       Citizens (web, USSD, SMS)
                    \                    |                         /
                     \                   |                        /
   Banks / PSPs ---> [ FastAPI app: payers | revenue | billing | payments | receipts |
   (signed APIs)       reconciliation | enforcement | approvals | field | reports | admin ]
                                         |
                              PostgreSQL (ledger, audit, everything)
                                         |
                        Outbox -> SMS gateway worker        Daily jobs (cron)
```

## Money rules

* **Integer kobo everywhere.** No floats. Percentages are basis points, rounded half up.
* **One append-only ledger** (`ledger_entries`) holds every money fact: CHARGE, PENALTY,
  PAYMENT, ALLOCATION, WAIVER and REVERSAL. A bill's balance and status are always *computed*
  from it (`bill_balances` view), never stored, so they cannot drift.
* **Corrections are reversals.** A reversal must exactly negate one entry, and each entry can be
  reversed only once. Triggers in the database enforce this, not just the application.
* **Payments are records of what providers told us** (`payments`), stored as received and never
  edited. Applying a payment to bills is a separate ledger step. A payment can never be applied
  beyond its amount: a trigger takes a lock and checks this.
* **Unapplied money is visible.** Wrong references, overpayments and reversed allocations show up
  as suspense (`payment_allocation` view) until someone allocates them, with a second person's
  approval.

## Tamper resistance

| Threat | Control |
|---|---|
| Staff edit or delete a payment, bill, ledger entry, receipt or audit row | `BEFORE UPDATE/DELETE` and `TRUNCATE` triggers raise errors on all of them. In production the app's database role also has no `UPDATE`/`DELETE` grants on these tables (see DEPLOYMENT.md). |
| A DBA disables the triggers and alters history | The ledger and the audit log are **SHA-256 hash chains**: each row's hash covers the previous row's hash. `verify_chain()` finds the first altered row. Record the head hash daily somewhere outside the DBA's control (auditor's minutes, an email to the Auditor-General's office) and any later rewrite becomes provable. |
| One person waives, reverses, re-allocates money or changes a rate | Maker-checker: these are only *requests* until a second user with the right role approves. The database rejects `decided_by = requested_by`. |
| Rates quietly changed, or backdated | Rates are immutable rows with effective-date ranges that cannot overlap (an exclusion constraint). The only change allowed is closing an open-ended rate when its successor is approved. Backdating is refused. |
| Fake receipts | Receipts are Ed25519-signed. Anyone can verify by QR (offline in the field app), web link or USSD. A reversed payment's receipt reports itself invalid. |
| Fake or replayed payment notifications | HMAC-SHA512 signatures with timestamps (15-minute window). Unique `(provider, provider_ref)`. The channel must be one the provider is licensed for. There is no cash channel at all. |
| Payments reported but never reaching the government account | Reconciliation against bank statements. Unsettled payments older than N days are flagged and shown on the dashboard. |
| Snooping on payer data | Every full view and export of a payer record is written to the audit log. Public endpoints mask names and phone numbers. |

## Roles

| Role | Can | Cannot |
|---|---|---|
| admin | Users, settings, API clients, devices | See payers or touch money |
| revenue_officer | Register payers and assets, bill, file objections, request waivers and reversals, propose rates | Approve anything |
| field_agent | Register, enumerate and bill from a bound device; sync | Anything financial |
| supervisor | Officer powers, plus approve waivers, exemptions, rates, reversals and merges; decide objections | Approve own requests; allocate suspense money |
| finance | Reconcile, request and approve allocations and reversals | Bill, or approve own requests |
| auditor | Read everything, verify the hash chains | Change anything |

## Data model (main tables)

`payers`, `assets`, `locations`, `revenue_heads`, `revenue_items`, `rates`, `exemptions`, `bills`,
`ledger_entries`*, `payments`*, `receipts`*, `settlement_batches`, `settlement_lines`*,
`recon_matches`, `approval_requests`, `objections`, `enforcement_actions`, `notifications`,
`devices`, `sync_events`, `audit_log`*, `baselines`, `users`, `sessions`, `api_clients`,
`settings`. Tables marked * are append-only.

## Offline field operations

The field app (`android/`) caches items, rates, locations and the receipt public
key. It captures registrations, bills and inspections offline, each with a UUID. Sync is
idempotent and applies events in capture order. A trader can pay before the bill syncs by
quoting their **payer number**: the payment goes to their oldest unpaid bills. Inspectors verify
receipts by scanning the QR code, with no network needed.

Agents are never handed cash, and the system has nowhere to record it.

## What is not built yet

* **Android app: device testing and extras.** The app in `android/` builds and its logic and local
  database are tested on the JVM, but it hasn't yet been tried on a phone (see `android/README.md`).
  It doesn't yet encrypt its local database, offer local-language translations, or print to
  Bluetooth printers.
* **Real gateway adapters.** SMS sending (`scripts/sms.py`) and each bank's or PSP's own format
  would be adapters in front of the generic signed API. Each provider onboarding is a small job.
* **Tax ID validation against the issuing authority** (JTB/NRS). Today the system checks format
  and uniqueness only. Add a lookup once API access is agreed.
* **Refunds** of unapplied money (needs the treasury's process).
* **A map UI.** `/api/v1/assets/map` provides GeoJSON for one.
* **Bulk import** of existing payer and property registers.
* **Multi-LGA tenancy.** The design is one LGA per deployment.
