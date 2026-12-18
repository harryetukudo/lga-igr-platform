# Deployment and operations

## Minimum production setup

* **Two Linux VMs or a managed PostgreSQL service plus one app VM.** Host in Nigeria, or justify
  the cross-border transfer under the NDPA (see below).
* PostgreSQL 14+ with data-at-rest encryption (disk or volume level), TLS connections, and
  `timezone = 'UTC'`.
* The app behind nginx or Caddy with HTTPS, rate limiting on `/public/`, `/verify/`, `/ussd/` and
  `/api/v1/auth/login`, and an IP allow-list for `/ussd/` and `/api/v1/providers/`.
* Run `uvicorn app.main:app --workers 4` under systemd, or the equivalent container.

### Environment

| Variable | Meaning |
|---|---|
| `IGR_DATABASE_URL` | connection string for the restricted `igr_app` role |
| `IGR_RECEIPT_KEY` | path to the Ed25519 receipt signing key (PEM, mode 600). Generated on first start if absent. **Back it up**: losing it means old receipts can no longer be checked offline against a new key. |
| `IGR_USSD_TOKEN` | shared path token for the USSD aggregator |
| `IGR_WEBHOOK_MAX_SKEW` | seconds of clock skew allowed on signed provider calls (default 900) |

### First install

```bash
IGR_DATABASE_URL=postgresql://igr_owner@db/igr python manage.py migrate
```

```bash
psql "postgresql://igr_owner@db/igr" -f ops/production_roles.sql
```

```bash
IGR_DATABASE_URL=postgresql://igr_app@db/igr python manage.py create-user ada.admin admin "Ada Admin"
```

Then set the real LGA name, the verify URL and other settings (`PUT /api/v1/settings/{key}`).
Create staff accounts, onboard each bank or PSP, and load revenue items. Rates are entered
through the approval workflow, each with its legal reference.

### Scheduled jobs (cron)

```
* * * * *   python manage.py send-notifications      # SMS outbox
15 6 * * *  python manage.py daily                   # late penalties
30 6 * * *  python manage.py verify-chains || alert  # tamper check
```

Reminders run from the Enforcement screen, or call `POST /api/v1/enforcement/reminders` from a
job using a service account.

## Security hardening checklist

- [ ] The app connects as `igr_app` (`ops/production_roles.sql`): no UPDATE, DELETE or TRUNCATE on money or audit tables.
- [ ] The `igr_owner` and superuser passwords are held by two named people (DBA plus internal audit). Every use is logged.
- [ ] PostgreSQL `log_statement = 'ddl'`, with logs shipped off the database host. Disabling a trigger is DDL, so it shows up there.
- [ ] Each day's ledger and audit head hashes (`manage.py verify-chains`) are recorded where the DBA can't change them: the auditor's register, or an email to the Auditor-General's office.
- [ ] Provider secrets are rotated yearly and whenever staff leave. For production, store them encrypted or in a secrets manager: the code reads them from `api_clients.secret`.
- [ ] Two-factor login for supervisor, finance and admin accounts (add via the reverse proxy or an identity provider; not built in).
- [ ] Passwords use PBKDF2-SHA256 with 260k iterations. Lock accounts after repeated failures at the proxy.
- [ ] Penetration test before go-live, and a review of the provider-facing endpoints with each bank's security team.

## Backups and disaster recovery

| Item | Target |
|---|---|
| Continuous WAL archiving to off-site object storage (pgBackRest or WAL-G) | RPO of 5 minutes or less |
| Nightly full backup, kept 35 days; monthly kept 7 years (financial records) | |
| Warm standby replica in a second location | RTO of 4 hours or less |
| Receipt signing key and provider secrets in two separate secure locations | |
| **Quarterly restore drill**: restore to a scratch server, run `verify-chains`, and reconcile the totals against the bank | |

Nothing a provider sends is lost while the app is down: providers retry webhooks, and the
idempotency key makes retries safe. Bank statements remain the final backstop. Reloading them
after a restore shows any payment the restored database is missing, as an unidentified credit.

## Data protection (Nigeria Data Protection Act 2023)

What the platform does:

* **Minimal collection.** Name, phone, Tax ID, address and asset details: what billing and
  enforcement need. No biometrics, and no NIN unless the law requires it.
* **Purpose and lawful basis.** Statutory tax administration. Record this in the LGA's privacy notice.
* **Access control and accountability.** Role-based access, every record view and export is
  logged, and public responses are masked.
* **Data subject rights.** `GET /api/v1/payers/{id}/export` returns everything held about a payer.
  Corrections go through `PATCH`, and every change is audited.
* **SMS consent flag** per payer. Statutory notices may still be sent; confirm the policy with counsel.

What the LGA must do:

* Register with or file returns to the NDPC as its classification requires, and appoint a DPO.
* Run a DPIA before go-live. Payer data together with enforcement is high-risk processing.
* Sign data processing agreements with the vendor, the SMS gateway and the hosting provider.
  Address cross-border transfer if anything is hosted outside Nigeria.
* Set retention periods: ledger and receipts per financial regulations; personal data no longer
  than needed. Ledger rows are never deleted, so for any erasure request, minimise the payer
  record's personal fields instead.
* Keep a breach response plan with the 72-hour NDPC notification.
