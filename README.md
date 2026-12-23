# LGA IGR Platform

A platform for a Nigerian local government revenue authority to manage internally generated
revenue (IGR): register payers and their assets, bill them, collect **digitally only** (no cash),
issue verifiable receipts, reconcile against the bank, enforce fairly, and report.

This is a working pilot build, not a finished product. It covers the core modules end to end,
with the controls enforced in the database. It is meant for a pilot on one to three revenue
lines (for example market daily tickets and tenement rate) before scaling up.
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and
[docs/ROLLOUT.md](docs/ROLLOUT.md) for the pilot plan and the regulatory checks still to do.

**Try it in a browser, no install:** https://harryetukudo.github.io/lga-igr-platform/
(a [walkthrough](https://harryetukudo.github.io/lga-igr-platform/walkthrough/) is linked from it).
See [Browser demo](#browser-demo) for what it does and does not show.

## What's in it

| Module | What it does | Where |
|---|---|---|
| Payer registry | Tax ID capture and format check, duplicate detection (Tax ID, phone, fuzzy name), audited record views, NDPA data export | `app/modules/payers.py` |
| Asset records | Properties, shops, stalls, vehicles, signage, with GPS and a GeoJSON map feed | `app/modules/payers.py` |
| Revenue setup | The 9 harmonised heads as data; items; versioned, effective-dated rates with legal references; exemptions | `app/modules/revenue.py` |
| Assessment & billing | Flat, per-unit or %-of-value rates; daily/monthly/quarterly/annual periods; unique reference with a check digit; no double billing; batch runs | `app/modules/billing.py` |
| Payments | Signed, idempotent webhooks from banks, USSD, card and POS providers; reference validation for tellers; automatic allocation; suspense | `app/modules/payments.py` |
| Receipts | Ed25519-signed, verifiable by QR **offline**, on the web and by USSD; invalidated if the payment is reversed | `app/modules/receipts.py` |
| Field app API | Bootstrap and idempotent batch sync for an offline Android app; inspections | `app/modules/field.py` |
| Reconciliation | Bank statement upload; automatic matching; flags money reported paid but not in the bank, and money in the bank but unexplained | `app/modules/reconciliation.py` |
| Enforcement | Defaulter lists, SMS reminders, capped late penalties, ordered escalation, objections and appeals (which pause enforcement) | `app/modules/enforcement.py` |
| Citizen self-service | Bill lookup, objections, and a USSD menu | `app/modules/selfservice.py` |
| Dashboards | Billed vs collected, collection rate, by head, channel and location, suspense, unsettled, agent activity, baseline comparison | `app/modules/reports.py` |
| Controls | Roles, maker-checker approvals, append-only hash-chained ledger and audit log | `app/security.py`, `app/modules/approvals.py`, `db/001_schema.sql` |
| Staff web portal | Single-page app over the API, including field device management | `app/web/` |
| Android field app | Offline capture of traders, assets, tickets and inspections; offline QR receipt checks; background sync | `android/` |

## Run it

You need Python 3.11+ and PostgreSQL 14+.

```bash
pip install -r requirements-dev.txt
```

```bash
createdb igr
```

```bash
export IGR_DATABASE_URL=postgresql://postgres@localhost:5432/igr
```

```bash
python manage.py seed-demo
```

```bash
uvicorn app.main:app --port 8000
```

Then open http://localhost:8000/portal/. The demo users are `admin`, `officer`, `supervisor`,
`agent1`, `finance` and `auditor`, all with password `demo-password-1`. Each role sees different
menus. The API documentation is at http://localhost:8000/docs.

For a real install, run `python manage.py migrate` and then
`python manage.py create-user <username> admin "<Full Name>"` instead of `seed-demo`.

## Tests

```bash
python -m pytest -q
```

The tests need a PostgreSQL server. They drop and recreate a database called `igr_test`. Point
`IGR_TEST_ADMIN_URL` and `IGR_TEST_DATABASE_URL` at your server if it isn't local. The 33 tests
cover the full flow and the controls: tampering with the ledger by direct SQL is refused or
detected, a webhook replay never pays twice, a forged receipt fails, the same person can never
approve their own request, and so on.

## Browser demo

A copy of the staff portal that runs entirely in the browser, published on GitHub Pages so a client
can try it on a phone or laptop with nothing to install. It is a simulation for trying the screens
and the workflow:

- **What is real:** the portal code (`app/web`, the same files the platform serves) and the starting
  data, recorded from the real platform with demo data (`scripts/record_browser_demo.py`), including
  the platform's Ed25519 receipt signatures, which the receipt check page verifies in the browser.
- **What is simulated:** the server. `demo/web/demo.js` answers the portal's API requests in the
  browser, following the platform's rules: payer duplicate checks, billing from the recorded rates,
  an append-only ledger corrected by reversals, two-person approvals, and an audit trail of the
  visitor's actions. A "Simulate a payment" card lets the visitor play the bank.
- **What it cannot show:** the protections that live on the server: database triggers refusing
  edits, signed provider webhooks, hash chains computed by the database, real SMS and USSD.
  Receipts issued in the browser are marked unsigned. Bank statement upload, late penalties and
  onboarding a payment provider say "not available in the browser demo".
- Each visitor's changes stay in their own browser (localStorage) until they press "Reset demo".
  All sign-ins use the password `demo-password-1`, shown on the sign-in screen.

How it is built and published:

```bash
scripts/build_browser_demo.sh _site          # portal + demo/web + demo/walkthrough, with demo.js injected
```

`.github/workflows/pages.yml` runs that on every push to `main` that touches the portal or the demo,
and deploys `_site` to GitHub Pages. It needs Pages turned on once: repository **Settings > Pages >
Source: GitHub Actions**.

To refresh the recorded data after changing the platform (then commit `demo/web/data.json`):

```bash
createdb igr_demo_record
export IGR_DATABASE_URL=postgresql://postgres@localhost:5432/igr_demo_record
python manage.py seed-demo
python scripts/record_browser_demo.py
```

`demo/test_browser_demo.js` drives the whole story in Chromium (register, bill, pay, waive with two
people, check receipts, audit, reset); its header says how to run it.

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): design, data model and controls
- [docs/INTEGRATION.md](docs/INTEGRATION.md): API contract for banks, payment providers, USSD aggregators and the field app
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): production setup, security hardening, backups and disaster recovery, NDPA
- [android/README.md](android/README.md): the Android field app
- [docs/ROLLOUT.md](docs/ROLLOUT.md): pilot plan, risks, and the regulatory checks to do with the client
