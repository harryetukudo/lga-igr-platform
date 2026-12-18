# Pilot and rollout plan

## 1. Before any build changes: verify the law with the client

The regulatory picture in the brief came from earlier desk research. **None of it has been
checked against the client state's enacted text.** Confirm each point with the LGA's legal
adviser and the State Internal Revenue Service, and keep copies on file:

| Check | Why it matters for the system |
|---|---|
| Has the state enacted a harmonised taxes and levies law? Which version, and from what date? | It decides which revenue heads exist at all |
| Which of the nine heads (income tax, stamp duties, property tax, road tax, haulage levy, economic development levy, harmonised levy, user charge, daily ticket) the **LGA** may collect, and which belong to the state | `revenue_heads` and items: remove what the LGA may not collect |
| The rates, minimums, penalties and grace periods in the law, bye-laws and schedules, each with its section number | Every rate needs a `legal_reference`; the demo rates are placeholders |
| Rules on cash collection and roadside collection, and their commencement dates | Confirms the digital-only design; plan the cash transition date |
| Tax ID requirements under the 2025 reform acts (in force January 2026 per the brief) and how Tax IDs are issued | When to switch on `require_tin_for_billing`; the format pattern; whether a Tax ID lookup API exists |
| The objection and appeal process, deadlines and bodies in the law | Objection workflow and its deadlines (not enforced yet) |
| Which designated government accounts must receive collections | Provider onboarding and the reconciliation accounts |
| Procurement and contract rules for the LGA | Contract structure, data ownership, handover |

## 2. Discovery (2–4 weeks)

* Walk the current process in 2–3 markets, a motor park and the revenue office. Map every point
  where money or information changes hands, and where it leaks.
* Collect 6–12 months of baseline figures per revenue line (cash books, bank statements) and load
  them into `baselines`. Without a baseline, the pilot cannot prove anything.
* Agree in writing: the mandate, **who owns the data** (the LGA), access for the vendor, exit and
  handover terms (database dump, source code escrow or ownership, documentation).

## 3. Pilot (3–6 months)

* **Scope:** one market's daily tickets plus tenement rate in one ward. One bank and one POS
  aggregator onboarded first.
* **Enumeration:** field agents register traders, stalls and properties on the app. Expect
  incomplete data, so start billing as soon as a payer exists, and let Tax IDs follow.
* **Weekly scorecard:** collections against baseline (`/api/v1/reports/baseline`), collection
  rate, share paid digitally, suspense age, unsettled payments, receipts verified at
  inspections, objections raised and resolved, agent activity.
* **Success criteria, agreed before starting:** for example, collections up X% against
  baseline, 95% of collections settled into the government account within 2 days, and suspense
  under 1% of collections.

## 4. Expand

Add revenue lines one at a time (waste charges, signage, haulage, park tickets), then locations.
Each new line means: confirm its legal basis, add the item, approve its rate, train staff,
onboard any new channels, then run for a month before adding the next.

## Risks (mostly not technical)

| Risk | Mitigation |
|---|---|
| Resistance from people who benefit from cash leakage (collectors, touts, some officials) | Visible political sponsorship; redeploy collectors as enumerators and inspectors with performance pay; publish collections monthly |
| Patchy network in markets | Offline field app; payment by payer number; USSD works on basic phones; SMS outbox retries |
| Traders without bank accounts or smartphones | Agent-assisted POS (card or transfer); USSD; never cash |
| Incomplete or duplicated payer data | Duplicate checks; staged Tax ID requirement; merge workflow with approval |
| Change of administration | Contract and data ownership with the LGA, not individuals; handover documentation; training of permanent staff |
| Procurement delays and rules | Phase the contract (pilot, then expansion); fixed-scope pilot under the threshold where possible |
| Provider holds funds or under-remits | Daily reconciliation; unsettled-payment alerts; settlement terms in the provider agreement |
| Staff capacity | Budget for training, a help desk and refresher sessions; simple role-specific screens |
