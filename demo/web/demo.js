/* Browser demo: stands in for the platform's server so the staff portal (app.js, unchanged apart from
   three small IGR_DEMO hooks) runs on a static host such as GitHub Pages.

   - data.json is recorded from the real platform (scripts/record_browser_demo.py).
   - Requests to /api/v1/... never leave the browser: this file answers them, following the server's
     rules (two-person approvals, append-only ledger corrected by reversals, duplicate checks...).
   - The visitor's changes are kept in this browser only (localStorage) until "Reset demo".

   It is a simulation for trying the screens and workflow. The real protections (database triggers,
   signed provider webhooks, hash-chained logs) run on the server and are not exercised here. */
"use strict";
(() => {
  const STORE = "igr_browser_demo";
  const PASSWORD = "demo-password-1";
  const realFetch = window.fetch.bind(window);
  let D = null;   // recorded data (read-only)
  let S = null;   // this browser's working copy

  // ---------------------------------------------------------------- loading and saving
  const ready = realFetch("data.json", { cache: "no-cache" }).then(r => r.json()).then(data => {
    D = data;
    try { const saved = JSON.parse(localStorage.getItem(STORE)); if (saved && saved.v === D.recorded_on) S = saved; } catch { /* start fresh */ }
    if (!S) S = fresh();
    document.dispatchEvent(new Event("igr-demo-ready"));
  });
  function fresh() {
    const c = x => JSON.parse(JSON.stringify(x));
    const max = rows => rows.reduce((m, r) => Math.max(m, r.id || 0), 0);
    return {
      v: D.recorded_on, payers: c(D.payers), assets: c(D.assets), bills: c(D.bills), ledger: c(D.ledger), receipts: c(D.receipts),
      payments: c(D.payments), enforcement: c(D.enforcement), objections: c(D.objections), approvals: c(D.approvals), audit: [],
      users: c(D.users), devices: c(D.devices.devices),
      base: { bill: max(D.bills), payment: max(D.payments), ledger: max(D.ledger) },
      seq: { payer: D.seq.payer, bill: D.seq.bill, asset: max(D.assets), ledger: max(D.ledger), payment: max(D.payments), receipt: D.receipts.length,
             approval: max(D.approvals), audit: max(D.audit), enforcement: max(D.enforcement), objection: max(D.objections), device: max(D.devices.devices), user: max(D.users) },
    };
  }
  let resetting = false;
  const save = () => { if (resetting) return; try { localStorage.setItem(STORE, JSON.stringify(S)); } catch { /* storage full or blocked: keep working in memory */ } };
  const next = k => ++S.seq[k];

  // ---------------------------------------------------------------- small helpers (mirroring app/util.py)
  class ApiError extends Error { constructor(status, code, message, extra) { super(message); this.status = status; this.detail = { code, message, ...extra }; } }
  const fail = (status, code, message, extra) => { throw new ApiError(status, code, message, extra); };
  const notHere = what => fail(501, "browser_demo", `${what} is not available in the browser demo. It works on the full platform.`);
  const nowIso = () => new Date().toISOString();
  const lagosToday = () => new Date(Date.now() + 3600e3).toISOString().slice(0, 10);   // Africa/Lagos is UTC+1, no DST
  const addDays = (d, n) => new Date(Date.parse(d + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10);
  const daysBetween = (a, b) => Math.round((Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / 864e5);
  const naira = k => { k = Math.round(Number(k || 0)); const s = k < 0 ? "-" : ""; k = Math.abs(k); return `${s}NGN ${Math.floor(k / 100).toLocaleString("en-US")}.${String(k % 100).padStart(2, "0")}`; };
  const mulBp = (kobo, bp) => Math.floor((kobo * bp + 5000) / 10000);
  const luhnDigit = digits => { let t = 0; [...digits].reverse().forEach((ch, i) => { let d = +ch; if (i % 2 === 0) { d *= 2; if (d > 9) d -= 9; } t += d; }); return String((10 - t % 10) % 10); };
  const billRef = seq => { const yy = lagosToday().slice(2, 4), body = String(seq).padStart(8, "0"); return `LG${yy}-${body}-${luhnDigit(yy + body)}`; };
  const fmtG = n => String(Number(n));
  function trigrams(s) { const out = new Set(); for (const w of s.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)) { const p = `  ${w} `; for (let i = 0; i < p.length - 2; i++) out.add(p.slice(i, i + 3)); } return out; }
  function similarity(a, b) { const A = trigrams(a), B = trigrams(b); if (!A.size || !B.size) return 0; let n = 0; A.forEach(t => B.has(t) && n++); return n / (A.size + B.size - n); }
  function normPhone(p) {
    if (!p) return null; let d = String(p).replace(/\D/g, ""); if (d.startsWith("234")) d = "0" + d.slice(3);
    if (d.length !== 11 || !d.startsWith("0")) fail(422, "bad_phone", "Phone must be a Nigerian number, e.g. 08031234567");
    return d;
  }

  // ---------------------------------------------------------------- session
  let currentUser = null, reqToken = "";
  function auth(perm) {
    const tok = reqToken;
    const u = tok.startsWith("demo:") ? S.users.find(x => x.username === tok.slice(5) && x.active) : null;
    if (!u) fail(401, "unauthenticated", "Sign in again");
    currentUser = u;
    if (perm && !permsFor(u.role).includes(perm)) fail(403, "forbidden", "Your role cannot do this");
    return u;
  }
  const permsFor = role => (Object.values(D.logins).find(l => l.user.role === role) || { permissions: [] }).permissions;
  const userName = id => (S.users.find(u => u.id === id) || {}).full_name || null;
  function audit(action, entity, entityId, details) {
    S.audit.push({ id: next("audit"), ts: nowIso(), actor_id: currentUser?.id ?? null, actor: currentUser?.username ?? "public", action, entity: entity ?? null,
                   entity_id: entityId == null ? null : String(entityId), details: details || {}, ip: null });
  }

  // ---------------------------------------------------------------- derived views (mirroring the SQL views)
  const entryById = id => S.ledger.find(e => e.id === id);
  function balance(bill) {
    let charged = 0, paid = 0, waived = 0, bal = 0;
    for (const e of S.ledger) {
      if (e.bill_id !== bill.id) continue;
      const t = e.entry_type === "REVERSAL" ? entryById(e.reverses_entry_id)?.entry_type : e.entry_type;
      if (t === "CHARGE" || t === "PENALTY") charged += e.amount_kobo;
      else if (t === "PAYMENT" || t === "ALLOCATION") paid -= e.amount_kobo;
      else if (t === "WAIVER") waived -= e.amount_kobo;
      bal += e.amount_kobo;
    }
    return { charged_kobo: charged, paid_kobo: paid, waived_kobo: waived, balance_kobo: bal };
  }
  const openObjection = bill => S.objections.find(o => o.bill_id === bill.id && o.status === "open");
  function status(bill, b) {
    if (b.charged_kobo === 0 && b.paid_kobo === 0) return bill.amount_kobo > 0 ? "cancelled" : "exempt";
    if (b.balance_kobo <= 0) return b.paid_kobo > 0 ? "paid" : "settled";
    if (openObjection(bill)) return "under_objection";
    return b.paid_kobo > 0 ? "part_paid" : "unpaid";
  }
  const payerOf = id => S.payers.find(p => p.id === id);
  function billRow(bill) {
    const p = payerOf(bill.payer_id);
    return { bill_id: bill.id, bill_ref: bill.bill_ref, payer_id: bill.payer_id, due_date: bill.due_date, amount_kobo: bill.amount_kobo, ...balance(bill),
             period_start: bill.period_start, period_end: bill.period_end, item_code: bill.item_code, item_name: bill.item_name, payer_name: p.name, payer_no: p.payer_no };
  }
  const billByRef = ref => S.bills.find(b => b.bill_ref === ref);
  function paymentRow(p) {
    const applied = -S.ledger.filter(e => e.payment_id === p.id && ["PAYMENT", "ALLOCATION", "REVERSAL"].includes(e.entry_type)).reduce((s, e) => s + e.amount_kobo, 0);
    return { ...p, applied_kobo: applied, unapplied_kobo: p.amount_kobo - applied };
  }
  function describe(kind, p) {
    if (kind === "waiver") return `Waive ${naira(p.amount_kobo)} on bill ${p.bill_ref}`;
    if (kind === "reversal") {
      const e = entryById(p.ledger_entry_id); if (!e) return `Reverse ledger entry #${p.ledger_entry_id}`;
      const b = S.bills.find(x => x.id === e.bill_id);
      return `Reverse ledger entry #${e.id}: ${e.entry_type.toLowerCase()} of ${naira(Math.abs(e.amount_kobo))}${b ? " on bill " + b.bill_ref : ""}`;
    }
    if (kind === "allocation") { const pay = S.payments.find(x => x.id === p.payment_id); return `Allocate ${pay ? naira(paymentRow(pay).unapplied_kobo) + " from payment " + pay.provider_ref : "payment #" + p.payment_id} to bill ${p.bill_ref}`; }
    if (kind === "rate") return `New rate for ${p.item_code}: ${p.rate_bp != null ? (p.rate_bp / 100).toFixed(2) + "% of value" : naira(p.amount_kobo)}, from ${p.valid_from} (${p.legal_reference})`;
    return kind;
  }

  // ---------------------------------------------------------------- ledger, receipts
  function post(type, payerId, amount, extra = {}) {
    const e = { id: next("ledger"), entry_type: type, bill_id: null, payer_id: payerId, payment_id: null, amount_kobo: amount, reverses_entry_id: null, memo: null, created_at: nowIso(), ...extra };
    S.ledger.push(e); return e;
  }
  function issueReceipt(entry, payment, bill) {
    const payer = payerOf(entry.payer_id), seq = next("receipt");
    const no = `RC${payment.paid_at.slice(2, 4)}${String(seq).padStart(9, "0")}`;
    const payload = { v: 1, rn: no, lga: D.lga_name, ref: bill ? bill.bill_ref : null, item: bill ? bill.item_name : "Payment on account", payer: payer.name,
                      pno: payer.payer_no, amt: -entry.amount_kobo, ch: payment.channel, txn: payment.provider_ref, paid: payment.paid_at.slice(0, 19) + "+00:00" };
    const r = { receipt_no: no, payment_id: payment.id, bill_id: bill ? bill.id : null, ledger_entry_id: entry.id, amount_kobo: -entry.amount_kobo, payload, signature: null, issued_at: nowIso() };
    S.receipts.push(r); return r;
  }
  function periodFor(freq, start, days) {
    const [y, m] = start.split("-").map(Number), last = mm => new Date(Date.UTC(y, mm, 0)).getUTCDate(), pad = n => String(n).padStart(2, "0");
    if (freq === "daily") return [start, addDays(start, days - 1)];
    if (freq === "monthly") return [`${y}-${pad(m)}-01`, `${y}-${pad(m)}-${pad(last(m))}`];
    if (freq === "quarterly") { const q0 = Math.floor((m - 1) / 3) * 3 + 1; return [`${y}-${pad(q0)}-01`, `${y}-${pad(q0 + 2)}-${pad(last(q0 + 2))}`]; }
    if (freq === "annual") return [`${y}-01-01`, `${y}-12-31`];
    return [start, start];
  }

  // ---------------------------------------------------------------- request handlers
  const routes = [];
  const on = (method, pattern, fn) => routes.push({ method, re: new RegExp("^/api/v1" + pattern + "$"), fn });

  on("POST", "/auth/login", ({ body }) => {
    const u = S.users.find(x => x.username === String(body.username || "").trim() && x.active);
    if (!u || body.password !== PASSWORD || u.username === "system") { currentUser = null; audit("auth.failed", null, null, { username: body.username }); fail(401, "bad_credentials", "Wrong username or password"); }
    currentUser = u; audit("auth.login");
    return { token: "demo:" + u.username, user: { id: u.id, username: u.username, full_name: u.full_name, role: u.role, location_id: u.location_id }, permissions: permsFor(u.role) };
  });
  on("GET", "/public/info", () => ({ lga_name: D.lga_name, state_name: D.state_name }));
  on("POST", "/auth/logout", () => { try { auth(); audit("auth.logout"); } catch { /* already signed out */ } return { ok: true }; });
  on("GET", "/auth/me", () => { const u = auth(); return { id: u.id, username: u.username, full_name: u.full_name, role: u.role, location_id: u.location_id, permissions: permsFor(u.role) }; });

  // Dashboard: the recorded figures plus whatever the visitor has done since.
  on("GET", "/reports/summary", () => {
    auth("report.read");
    const s = JSON.parse(JSON.stringify(D.summary));
    const newBills = S.bills.filter(b => b.id > S.base.bill), newPays = S.payments.filter(p => p.id > S.base.payment), newEntries = S.ledger.filter(e => e.id > S.base.ledger);
    const head = code => s.by_head.find(h => h.code === code);
    for (const b of newBills) { s.billed_kobo += b.amount_kobo; s.bills_issued++; if (head(b.head_code)) head(b.head_code).billed_kobo += b.amount_kobo; }
    for (const p of newPays) {
      s.payments_received_kobo += p.amount_kobo; s.payments_count++;
      const ch = s.by_channel.find(c => c.channel === p.channel); if (ch) { ch.n++; ch.kobo += p.amount_kobo; } else s.by_channel.push({ channel: p.channel, n: 1, kobo: p.amount_kobo });
    }
    for (const e of newEntries) {
      const t = e.entry_type === "REVERSAL" ? entryById(e.reverses_entry_id)?.entry_type : e.entry_type, bill = S.bills.find(b => b.id === e.bill_id);
      if (t === "PAYMENT" || t === "ALLOCATION") { s.collected_against_bills_kobo -= e.amount_kobo; if (bill && head(bill.head_code)) head(bill.head_code).collected_kobo -= e.amount_kobo; }
      if (t === "WAIVER") s.waived_kobo -= e.amount_kobo;
    }
    const outstanding = st => st.bills.reduce((t, b) => { const x = balanceIn(st, b); return t + Math.max(0, x); }, 0);
    s.outstanding_kobo += outstanding(S) - outstanding(baseState());
    const unapplied = S.payments.map(paymentRow).filter(p => p.unapplied_kobo > 0);
    s.suspense_kobo = unapplied.reduce((t, p) => t + p.unapplied_kobo, 0); s.suspense_count = unapplied.length;
    s.collection_rate = s.billed_kobo ? Math.round(s.collected_against_bills_kobo / s.billed_kobo * 1e4) / 1e4 : null;
    return s;
  });
  const baseState = () => ({ bills: D.bills, ledger: D.ledger });
  const balanceIn = (st, bill) => st.ledger.reduce((t, e) => t + (e.bill_id === bill.id ? e.amount_kobo : 0), 0);
  on("GET", "/reports/daily", () => {
    auth("report.read");
    const days = JSON.parse(JSON.stringify(D.daily));
    for (const p of S.payments.filter(x => x.id > S.base.payment)) { const d = days.find(x => x.day === p.paid_at.slice(0, 10)); if (d) { d.received_kobo += p.amount_kobo; d.n = (d.n || 0) + 1; } }
    return days;
  });

  on("GET", "/payers", ({ q }) => {
    auth("payer.read");
    const t = (q.get("q") || "").trim(), lo = t.toLowerCase();
    return S.payers.filter(p => !t || p.payer_no === t.toUpperCase() || p.tin === t || p.phone === t || p.name.toLowerCase().includes(lo))
      .sort((a, b) => a.name.localeCompare(b.name)).slice(0, 50)
      .map(({ id, payer_no, tin, payer_type, name, phone, location_id, status: st }) => ({ id, payer_no, tin, payer_type, name, phone, location_id, status: st }));
  });
  on("GET", "/payers/(\\d+)", ({ m }) => {
    auth("payer.read");
    const p = payerOf(+m[1]); if (!p) fail(404, "not_found", "Payer not found");
    audit("payer.view", "payer", p.id);
    const bills = S.bills.filter(b => b.payer_id === p.id).sort((a, b) => b.id - a.id).map(billRow);
    return { ...p, assets: S.assets.filter(a => a.payer_id === p.id), bills, outstanding_kobo: bills.reduce((t, b) => t + Math.max(0, b.balance_kobo), 0) };
  });
  on("GET", "/payers/(\\d+)/statement", ({ m }) => {
    auth("payer.read");
    let run = 0;
    const entries = S.ledger.filter(e => e.payer_id === +m[1]).map(e => {
      run += e.amount_kobo;
      return { id: e.id, created_at: e.created_at, entry_type: e.entry_type, amount_kobo: e.amount_kobo, bill_ref: S.bills.find(b => b.id === e.bill_id)?.bill_ref ?? null, memo: e.memo, running_balance_kobo: run };
    });
    return { entries, balance_kobo: run, unapplied_credit_kobo: 0 };
  });
  on("POST", "/payers", ({ body }) => {
    auth("payer.write");
    const name = String(body.name || "").trim();
    if (name.length < 2) fail(422, "validation", "Name must be at least 2 characters");
    const phone = normPhone(body.phone), tin = body.tin ? String(body.tin).trim() : null;
    if (tin) {
      if (!new RegExp(D.tin_pattern).test(tin)) fail(422, "bad_tin", "Tax ID format not recognised");
      const hit = S.payers.find(p => p.tin === tin); if (hit) fail(409, "duplicate_tin", "A payer with this Tax ID already exists", { existing: { id: hit.id, payer_no: hit.payer_no, name: hit.name } });
    }
    if (!body.confirm_not_duplicate) {
      const candidates = S.payers.filter(p => p.status === "active").map(p => ({ id: p.id, payer_no: p.payer_no, name: p.name, phone: p.phone, tin: p.tin, location_id: p.location_id, name_similarity: Math.round(similarity(p.name, name) * 100) / 100 }))
        .filter(c => (phone && c.phone === phone) || c.name_similarity > 0.55).sort((a, b) => b.name_similarity - a.name_similarity).slice(0, 10);
      if (candidates.length) fail(409, "possible_duplicate", "Possible duplicate payers found. Link to one, or resend with confirm_not_duplicate=true", { candidates });
    }
    const p = { id: S.payers.reduce((mx, x) => Math.max(mx, x.id), 0) + 1, payer_no: "P" + String(next("payer")).padStart(7, "0"), tin, payer_type: body.payer_type, name, phone,
                email: body.email || null, address: body.address || null, location_id: body.location_id || null, consent_sms: true, status: "active", source: "office", created_at: nowIso() };
    S.payers.push(p); audit("payer.create", "payer", p.id, { confirmed_not_duplicate: !!body.confirm_not_duplicate, source: "office" });
    return p;
  });
  on("POST", "/assets", ({ body }) => {
    auth("asset.write");
    if (!payerOf(body.payer_id)) fail(404, "not_found", "Payer not found");
    const identifier = String(body.identifier || "").trim(); if (!identifier) fail(422, "validation", "Identifier is required");
    if (S.assets.some(a => a.asset_type === body.asset_type && a.identifier === identifier)) fail(409, "duplicate_asset", `A ${body.asset_type} with identifier ${identifier} is already registered`);
    const a = { id: next("asset"), payer_id: body.payer_id, asset_type: body.asset_type, identifier, description: null, attributes: body.attributes || {}, location_id: null,
                lat: body.lat ?? null, lng: body.lng ?? null, active: true, created_at: nowIso() };
    S.assets.push(a); audit("asset.create", "asset", a.id, { payer_id: a.payer_id }); return a;
  });

  on("GET", "/revenue/heads", () => (auth("revenue.read"), D.heads));
  on("GET", "/revenue/items", () => (auth("revenue.read"), D.items));

  on("GET", "/bills", ({ q }) => {
    auth("payer.read");
    const st = q.get("status"), today = lagosToday();
    return S.bills.map(billRow).filter(b => !st || (st === "outstanding" && b.balance_kobo > 0) || (st === "overdue" && b.balance_kobo > 0 && b.due_date < today) || (st === "paid" && b.balance_kobo <= 0 && b.paid_kobo > 0))
      .sort((a, b) => b.bill_id - a.bill_id).slice(0, 100);
  });
  on("GET", "/bills/([^/]+)", ({ m }) => {
    auth("payer.read");
    const bill = billByRef(decodeURIComponent(m[1])); if (!bill) fail(404, "not_found", "No bill with that reference");
    const p = payerOf(bill.payer_id), b = balance(bill);
    return { ...bill, ...b, payer_name: p.name, payer_no: p.payer_no, tin: p.tin, status: status(bill, b), overdue: b.balance_kobo > 0 && bill.due_date < lagosToday(),
             ledger: S.ledger.filter(e => e.bill_id === bill.id), receipts: S.receipts.filter(r => r.bill_id === bill.id).map(r => ({ receipt_no: r.receipt_no, amount_kobo: r.amount_kobo, issued_at: r.issued_at })),
             enforcement: S.enforcement.filter(e => e.bill_id === bill.id), objections: S.objections.filter(o => o.bill_id === bill.id) };
  });
  on("POST", "/bills", ({ body }) => {
    auth("bill.create");
    const item = D.items.find(i => i.code === body.item_code && i.active); if (!item) fail(404, "bad_item", "Unknown or inactive revenue item");
    const payer = payerOf(body.payer_id); if (!payer || payer.status !== "active") fail(404, "not_found", "Payer not found or not active");
    let asset = null;
    if (item.asset_type) {
      if (!body.asset_id) fail(422, "asset_required", `${item.code} must be billed against a ${item.asset_type}`);
      asset = S.assets.find(a => a.id === body.asset_id && a.active);
      if (!asset || asset.payer_id !== payer.id || asset.asset_type !== item.asset_type) fail(422, "bad_asset", "Asset does not belong to this payer or is the wrong type");
    }
    const days = Math.max(1, Number(body.days) || 1), units = Number(body.units) || 1;
    const [ps, pe] = periodFor(item.frequency, body.period_start || lagosToday(), days);
    const dup = S.bills.find(b => b.payer_id === payer.id && (b.asset_id || 0) === (body.asset_id || 0) && b.item_code === item.code && b.period_start === ps);
    if (dup) fail(409, "duplicate_bill", "Already billed for this period", { bill_ref: dup.bill_ref });
    if (!item.rate_id || item.rate_from > ps || (item.rate_to && ps >= item.rate_to)) fail(422, "no_rate", `No approved rate for ${item.code} on ${ps}`);
    let gross, how;
    if (item.basis === "percent_of_value") {
      const value = asset?.attributes?.assessed_value_kobo; if (!value) fail(422, "no_value", "Asset has no assessed_value_kobo");
      gross = Math.max(item.min_kobo, mulBp(value, item.rate_bp)); how = `${(item.rate_bp / 100).toFixed(2)}% of assessed value ${naira(value)} (minimum ${naira(item.min_kobo)})`;
    } else if (item.basis === "per_unit") { gross = Math.round(item.amount_kobo * units); how = `${naira(item.amount_kobo)} per unit x ${fmtG(units)} units`; }
    else { gross = item.amount_kobo; how = `flat rate ${naira(item.amount_kobo)}`; }
    if (item.frequency === "daily" && days > 1) { gross *= days; how += ` x ${days} days`; }
    const today = lagosToday(), due = addDays(ps > today ? ps : today, item.due_days);
    const bill = { id: S.bills.reduce((mx, x) => Math.max(mx, x.id), 0) + 1, bill_ref: billRef(next("bill")), payer_id: payer.id, asset_id: body.asset_id || null, period_start: ps, period_end: pe,
                   units, gross_kobo: gross, exempt_kobo: 0, amount_kobo: gross, due_date: due, calc: { how, rate_id: item.rate_id, legal_reference: item.legal_reference, exemption_id: null, exemption_bp: 0 },
                   created_at: nowIso(), item_code: item.code, item_name: item.name, head_code: item.head_code };
    S.bills.push(bill);
    if (gross > 0) post("CHARGE", payer.id, gross, { bill_id: bill.id, memo: `${item.name} ${ps}..${pe}` });
    audit("bill.issue", "bill", bill.id, { ref: bill.bill_ref, amount_kobo: gross });
    return bill;
  });

  // A bank telling the platform about a payment. On the real platform this arrives as a signed webhook.
  on("POST", "/demo/pay", ({ body }) => {
    auth();
    const bill = billByRef(body.bill_ref); if (!bill) fail(404, "not_found", "No bill with that reference");
    const amount = Math.round(Number(body.amount_kobo)); if (!(amount > 0)) fail(422, "validation", "Enter an amount above zero");
    const ts = nowIso(), seq = next("payment");
    const payment = { id: seq, provider: "demo_bank", provider_ref: "DEMO-" + String(seq).padStart(6, "0"), channel: body.channel || "transfer", bill_ref: bill.bill_ref,
                      amount_kobo: amount, paid_at: ts, received_at: ts, settled: false };
    S.payments.push(payment);
    const owed = Math.max(0, balance(bill).balance_kobo), applied = Math.min(owed, amount);
    let receipt = null;
    if (applied > 0) {
      const e = post("PAYMENT", bill.payer_id, -applied, { bill_id: bill.id, payment_id: payment.id, memo: `${payment.channel} ${payment.provider_ref}` });
      receipt = issueReceipt(e, payment, bill);
    }
    currentUser = null; audit("payment.received", "payment", payment.id, { provider: "demo_bank", bill_ref: bill.bill_ref, amount_kobo: amount, unapplied_kobo: amount - applied });
    return { payment_id: payment.id, applied_kobo: applied, unapplied_kobo: amount - applied, receipt_no: receipt?.receipt_no ?? null };
  });

  on("GET", "/payments", ({ q }) => {
    auth("payment.read");
    const unapplied = q.get("unapplied") === "true";
    return S.payments.map(paymentRow).filter(p => !unapplied || p.unapplied_kobo > 0).sort((a, b) => b.id - a.id).slice(0, 100);
  });
  on("GET", "/recon/exceptions", () => (auth("payment.read"), D.recon));
  on("POST", "/recon/statements", () => { auth("recon.run"); notHere("Loading a bank statement"); });

  on("GET", "/approvals", ({ q }) => {
    auth("report.read");
    const st = q.get("status") || "pending";
    return S.approvals.filter(a => st === "all" || a.status === st).sort((a, b) => b.id - a.id)
      .map(a => ({ ...a, requested_by_name: userName(a.requested_by), decided_by_name: userName(a.decided_by), summary: describe(a.kind, a.payload) }));
  });
  on("POST", "/approvals", ({ body }) => {
    const u = auth("approval.request"), p = body.payload || {};
    if (!String(body.reason || "").trim()) fail(422, "validation", "A reason is required");
    if (body.kind === "waiver") {
      const bill = billByRef(p.bill_ref); if (!bill) fail(404, "not_found", "No bill with that reference");
      if (!(p.amount_kobo > 0) || p.amount_kobo > balance(bill).balance_kobo) fail(422, "bad_amount", "Waiver must be more than zero and no more than the balance");
    } else if (body.kind === "reversal") {
      const e = entryById(p.ledger_entry_id); if (!e) fail(404, "not_found", "Ledger entry not found");
      if (e.entry_type === "REVERSAL") fail(422, "bad_entry", "A reversal cannot itself be reversed");
      if (S.ledger.some(x => x.reverses_entry_id === e.id)) fail(409, "already_reversed", "This entry has already been reversed");
    } else if (body.kind === "allocation") {
      const pay = S.payments.find(x => x.id === p.payment_id); if (!pay || paymentRow(pay).unapplied_kobo <= 0) fail(422, "nothing_to_allocate", "This payment has nothing left to allocate");
      if (!billByRef(p.bill_ref)) fail(404, "not_found", "No bill with that reference");
    } else if (body.kind !== "rate") notHere("This kind of request");
    const a = { id: next("approval"), kind: body.kind, payload: p, reason: body.reason, status: "pending", requested_by: u.id, requested_at: nowIso(), decided_by: null, decided_at: null, decision_note: null, result: null };
    S.approvals.push(a); audit("approval.request", "approval", a.id, { kind: a.kind }); return a;
  });
  on("POST", "/approvals/(\\d+)/(approve|reject)", ({ m, body }) => {
    const u = auth("approval.decide");
    const a = S.approvals.find(x => x.id === +m[1]); if (!a) fail(404, "not_found", "Approval request not found");
    if (a.status !== "pending") fail(409, "already_decided", `Already ${a.status}`);
    if (a.requested_by === u.id) fail(403, "two_person_rule", "You cannot decide a request you made. A second person must approve it.");
    if (m[2] === "approve") a.result = apply(a);
    Object.assign(a, { status: m[2] === "approve" ? "approved" : "rejected", decided_by: u.id, decided_at: nowIso(), decision_note: body.note || null });
    audit(`approval.${a.status}`, "approval", a.id, { kind: a.kind, result: a.result }); return a;
  });
  function apply(a) {
    const p = a.payload, extra = { approval_id: a.id };
    if (a.kind === "waiver") {
      const bill = billByRef(p.bill_ref), owed = balance(bill).balance_kobo;
      if (p.amount_kobo > owed) fail(409, "stale", `The balance is now ${naira(owed)}; the waiver is larger than that`);
      return { ledger_entry_id: post("WAIVER", bill.payer_id, -p.amount_kobo, { ...extra, bill_id: bill.id, memo: a.reason }).id };
    }
    if (a.kind === "reversal") {
      const e = entryById(p.ledger_entry_id);
      if (S.ledger.some(x => x.reverses_entry_id === e.id)) fail(409, "already_reversed", "This entry has already been reversed");
      return { ledger_entry_id: post("REVERSAL", e.payer_id, -e.amount_kobo, { ...extra, bill_id: e.bill_id, payment_id: e.payment_id, reverses_entry_id: e.id, memo: `Reverses #${e.id}: ${a.reason}` }).id };
    }
    if (a.kind === "allocation") {
      const pay = S.payments.find(x => x.id === p.payment_id), bill = billByRef(p.bill_ref);
      const amt = Math.min(paymentRow(pay).unapplied_kobo, Math.max(0, balance(bill).balance_kobo));
      if (amt <= 0) fail(409, "nothing_to_allocate", "Nothing to allocate: the payment is used up or the bill is already paid");
      const e = post("ALLOCATION", bill.payer_id, -amt, { ...extra, bill_id: bill.id, payment_id: pay.id, memo: `Allocated from ${pay.provider_ref}` });
      return { ledger_entry_id: e.id, receipt_no: issueReceipt(e, pay, bill).receipt_no };
    }
    return { note: "Recorded. The browser demo does not change rates; on the platform the new rate starts on its effective date." };
  }

  on("GET", "/enforcement/defaulters", () => {
    auth("payer.read");
    const today = lagosToday();
    const rows = S.bills.map(billRow).filter(b => b.balance_kobo > 0 && b.due_date < today && !openObjection(S.bills.find(x => x.id === b.bill_id)))
      .map(b => ({ ...b, days_overdue: daysBetween(b.due_date, today), last_action: S.enforcement.filter(e => e.bill_id === b.bill_id).pop()?.action ?? null }))
      .sort((a, b) => b.days_overdue - a.days_overdue);
    return { count: rows.length, total_kobo: rows.reduce((t, b) => t + b.balance_kobo, 0), defaulters: rows };
  });
  on("POST", "/enforcement/reminders", () => {
    auth("enforcement.run");
    const n = S.bills.filter(b => balance(b).balance_kobo > 0 && payerOf(b.payer_id).phone).length;
    audit("enforcement.reminders", null, null, { queued: n, note: "browser demo: no SMS sent" });
    return { reminders_queued: n };
  });
  on("POST", "/enforcement/penalties", () => {
    auth("enforcement.run");
    const today = lagosToday();
    if (S.bills.some(b => balance(b).balance_kobo > 0 && b.due_date < today)) notHere("Applying late penalties");
    return { bills_penalised: 0, penalty_total_kobo: 0 };
  });
  on("POST", "/enforcement/notices", ({ body }) => {
    auth("enforcement.run");
    const bill = billByRef(body.bill_ref); if (!bill) fail(404, "not_found", "No bill with that reference");
    if (balance(bill).balance_kobo <= 0) fail(422, "nothing_owed", "Nothing is owed on this bill");
    if (openObjection(bill)) fail(409, "under_objection", "Enforcement is paused while an objection is open");
    const e = { id: next("enforcement"), bill_id: bill.id, action: body.action, note: body.note || null, created_at: nowIso() };
    S.enforcement.push(e); audit("enforcement." + body.action, "bill", bill.id, { note: e.note }); return e;
  });

  on("GET", "/objections", () => (auth("payer.read"), S.objections.filter(o => o.status === "open")));
  on("POST", "/objections", ({ body }) => {
    auth("objection.file");
    const bill = billByRef(body.bill_ref); if (!bill) fail(404, "not_found", "No bill with that reference");
    if (openObjection(bill)) fail(409, "already_open", "There is already an open objection on this bill");
    const payer = payerOf(bill.payer_id);
    const o = { id: next("objection"), bill_id: bill.id, payer_id: payer.id, grounds: body.grounds, stage: "objection", status: "open", filed_via: "office", filed_at: nowIso(), decision: null, bill_ref: bill.bill_ref, payer_name: payer.name };
    S.objections.push(o); audit("objection.file", "objection", o.id, { bill_ref: bill.bill_ref }); return o;
  });
  on("POST", "/objections/(\\d+)/decide", ({ m, body }) => {
    const u = auth("objection.decide");
    const o = S.objections.find(x => x.id === +m[1]); if (!o || o.status !== "open") fail(404, "not_found", "No open objection with that number");
    if (!["upheld", "partly_upheld", "dismissed", "withdrawn"].includes(body.status)) fail(422, "validation", "Decision must be upheld, partly_upheld, dismissed or withdrawn");
    Object.assign(o, { status: body.status, decision: body.decision, decided_by: u.id, decided_at: nowIso() });
    let waiver = null;
    if (body.relief_kobo > 0) {
      waiver = { id: next("approval"), kind: "waiver", payload: { bill_ref: o.bill_ref, amount_kobo: body.relief_kobo }, reason: `Objection #${o.id} ${body.status}: ${body.decision}`, status: "pending",
                 requested_by: u.id, requested_at: nowIso(), decided_by: null, decided_at: null, decision_note: null, result: null };
      S.approvals.push(waiver);
    }
    audit("objection.decide", "objection", o.id, { status: body.status }); return { ...o, waiver_approval_id: waiver?.id ?? null };
  });

  on("GET", "/audit", () => { auth("audit.read"); return [...S.audit].reverse().concat(D.audit).slice(0, 200); });
  on("GET", "/audit/verify", async () => {
    auth("audit.read");
    const chain = async (head, rows) => { let h = head; for (const r of rows) h = await sha256(h + JSON.stringify(r)); return h; };
    const newLedger = S.ledger.filter(e => e.id > S.base.ledger);
    const r = { ledger_entries: { ...D.audit_verify.ledger_entries, rows_checked: S.ledger.length, head_hash: await chain(D.audit_verify.ledger_entries.head_hash, newLedger) },
                audit_log: { ...D.audit_verify.audit_log, rows_checked: D.audit_verify.audit_log.rows_checked + S.audit.length, head_hash: await chain(D.audit_verify.audit_log.head_hash, S.audit) } };
    audit("audit.verify", null, null, { audit_log: true, ledger_entries: true });
    return r;
  });
  async function sha256(text) {
    if (!crypto.subtle) return "(needs https)";
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");
  }

  on("GET", "/field/devices", () => { auth("device.admin"); return { devices: S.devices, agents: S.users.filter(u => u.role === "field_agent" && u.active).map(({ id, username, full_name }) => ({ id, username, full_name })) }; });
  on("POST", "/field/devices", ({ body }) => {
    auth("device.admin");
    const code = String(body.device_code || ""); if (!/^DEV-[A-Z0-9]{3,8}-[A-Z0-9]{3,8}$/.test(code)) fail(422, "bad_code", "Device codes look like DEV-XXXX-XXXX");
    if (S.devices.some(d => d.device_code === code)) fail(409, "duplicate_device", "This phone is already registered");
    const agent = S.users.find(u => u.id === body.user_id && u.role === "field_agent"); if (!agent) fail(404, "not_found", "Field agent not found");
    const d = { id: next("device"), device_code: code, active: true, registered_at: nowIso(), user_id: agent.id, username: agent.username, full_name: agent.full_name, last_sync: null, events_synced: 0 };
    S.devices.push(d); audit("device.register", "device", d.id, { device_code: code }); return d;
  });
  on("POST", "/field/devices/(\\d+)/deactivate", ({ m }) => {
    auth("device.admin"); const d = S.devices.find(x => x.id === +m[1]); if (!d) fail(404, "not_found", "Device not found");
    d.active = false; audit("device.deactivate", "device", d.id); return d;
  });

  on("GET", "/users", () => (auth("user.admin"), S.users));
  on("POST", "/users", ({ body }) => {
    auth("user.admin");
    if (!/^[a-z0-9_.]{3,40}$/.test(body.username || "")) fail(422, "validation", "Username: 3 to 40 lowercase letters, digits, . or _");
    if (S.users.some(u => u.username === body.username)) fail(409, "duplicate_user", "That username is taken");
    if (String(body.password || "").length < 10) fail(422, "weak_password", "Password must be at least 10 characters");
    const u = { id: next("user"), username: body.username, full_name: body.full_name, role: body.role, location_id: null, active: true, created_at: nowIso() };
    S.users.push(u); audit("user.create", "user", u.id, { role: u.role });
    return { ...u, note: `In the browser demo every account signs in with ${PASSWORD}.` };
  });
  on("POST", "/users/(\\d+)/deactivate", ({ m }) => {
    const me = auth("user.admin"); const u = S.users.find(x => x.id === +m[1]); if (!u) fail(404, "not_found", "User not found");
    if (u.id === me.id) fail(422, "self", "You cannot deactivate yourself");
    u.active = false; audit("user.deactivate", "user", u.id); return u;
  });
  on("POST", "/api-clients", () => { auth("user.admin"); notHere("Onboarding a payment provider"); });

  // ---------------------------------------------------------------- fetch stand-in
  window.fetch = async (input, opts = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const at = url.pathname.indexOf("/api/v1/");
    if (url.origin !== location.origin || at < 0) return realFetch(input, opts);
    await ready;
    const path = url.pathname.slice(at), method = (opts.method || "GET").toUpperCase();
    let body = {};
    if (opts.body && typeof opts.body === "string") { try { body = JSON.parse(opts.body); } catch { body = {}; } }
    const json = (status, data) => new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });
    for (const r of routes) {
      const m = r.method === method && path.match(r.re);
      if (!m) continue;
      currentUser = null; reqToken = String((opts.headers || {}).Authorization || "").replace(/^Bearer /, "");
      try { const out = await r.fn({ m, q: url.searchParams, body }); save(); return json(200, out); }
      catch (e) { if (e instanceof ApiError) { save(); return json(e.status, { detail: e.detail }); } console.error(e); return json(500, { detail: { code: "demo_error", message: "Something went wrong in the browser demo: " + e.message } }); }
    }
    return json(501, { detail: { code: "browser_demo", message: "This is not available in the browser demo. It works on the full platform." } });
  };

  // ---------------------------------------------------------------- hooks used by app.js
  window.IGR_DEMO = {
    verifyUrl: no => "verify.html#" + encodeURIComponent(no),
    qrSrc: no => {
      if (typeof qrcode !== "function") return "";
      const qr = qrcode(0, "M"); qr.addData(new URL("verify.html#" + no, location.href).href); qr.make();
      return qr.createDataURL(3, 2);
    },
    reset() { resetting = true; localStorage.removeItem(STORE); sessionStorage.removeItem("igr_token"); location.hash = ""; location.reload(); },
  };

  // ---------------------------------------------------------------- banner and sign-in help
  function decorate() {
    const bar = document.createElement("div");
    bar.className = "demo-bar";
    const txt = document.createElement("span");
    txt.textContent = "Browser demo with fictional data. Your changes stay in this browser.";
    const walk = document.createElement("a"); walk.href = "walkthrough/"; walk.textContent = "Walkthrough";
    const reset = document.createElement("button"); reset.className = "link"; reset.textContent = "Reset demo";
    reset.addEventListener("click", () => { if (confirm("Start the demo again from the original data? Everything you did here is cleared.")) window.IGR_DEMO.reset(); });
    bar.append(txt, " ", walk, " · ", reset);
    document.body.prepend(bar);

    const form = document.getElementById("login-form");
    if (!form) return;
    const help = document.createElement("div");
    help.className = "demo-logins";
    const p = document.createElement("p");
    p.textContent = "Demo sign-ins. Tap one, then Sign in. Password for all: ";
    const code = document.createElement("code"); code.textContent = PASSWORD; p.append(code);
    help.append(p);
    const roles = [["officer", "Revenue officer: register, bill, request waivers"], ["supervisor", "Supervisor: approve or reject requests"], ["finance", "Finance: payments and reconciliation"],
                   ["auditor", "Auditor: audit log and tamper check"], ["admin", "Administrator: users and devices"]];
    for (const [u, label] of roles) {
      const b = document.createElement("button"); b.type = "button"; b.className = "secondary"; b.textContent = u;
      b.title = label; b.addEventListener("click", () => { form.username.value = u; form.password.value = PASSWORD; });
      const row = document.createElement("div"); row.className = "demo-login-row";
      const s = document.createElement("span"); s.className = "muted"; s.textContent = label.split(": ")[1];
      row.append(b, s); help.append(row);
    }
    form.append(help);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", decorate); else decorate();
})();
