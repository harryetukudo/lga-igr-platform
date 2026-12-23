/* IGR staff portal: a dependency-free single-page app over the platform's JSON API.
   All text goes in through textContent (never innerHTML) so payer-supplied data cannot inject markup. */
"use strict";

const S = { token: sessionStorage.getItem("igr_token"), user: null, perms: new Set() };
const DEMO = window.IGR_DEMO;   // set only by the browser demo (demo/web/demo.js); undefined on the real platform

// ------------------------------------------------------------------ helpers
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k instanceof Node ? k : String(k));
  return el;
}
const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}, text) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
}
const naira = k => (k == null ? "—" : (k < 0 ? "-" : "") + "₦" + (Math.abs(Number(k)) / 100).toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const nairaShort = k => { const n = Number(k) / 100; return n >= 1e9 ? "₦" + (n / 1e9).toFixed(1) + "bn" : n >= 1e6 ? "₦" + (n / 1e6).toFixed(1) + "m" : n >= 1e3 ? "₦" + (n / 1e3).toFixed(0) + "k" : "₦" + n.toFixed(0); };
const toKobo = v => Math.round(parseFloat(String(v).replace(/,/g, "")) * 100);
const fmtDate = d => (d ? String(d).slice(0, 10) : "—");
const can = p => S.perms.has(p);
const today = () => new Date().toISOString().slice(0, 10);

function toast(msg, err = false) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 4500);
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (S.token) headers.Authorization = "Bearer " + S.token;
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const r = await fetch(path, { method: opts.method || (body ? "POST" : "GET"), headers, body });
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (r.status === 401 && path !== "/api/v1/auth/login") { logout(); throw new Error("Session expired"); }
  if (!r.ok) { const e = new Error(data?.detail?.message || r.statusText); e.detail = data?.detail; e.status = r.status; throw e; }
  return data;
}
const fail = e => toast(e.message + (e.detail?.errors ? " — " + e.detail.errors.map(x => x.loc.slice(-1)[0] + ": " + x.msg).join("; ") : ""), true);

function table(cols, rows, onclick) {
  const head = h("tr", {}, cols.map(c => h("th", { class: c.num ? "num" : "" }, c.label)));
  const body = rows.map(r => h("tr", { class: onclick ? "click" : "", onclick: onclick ? () => onclick(r) : null },
    cols.map(c => h("td", { class: c.num ? "num" : "", "data-label": c.label }, c.render ? c.render(r) : (r[c.key] ?? "—")))));
  return rows.length ? h("table", {}, h("thead", {}, head), h("tbody", {}, body)) : h("p", { class: "muted" }, "Nothing to show.");
}
function form(fields, submitLabel, onsubmit) {
  const f = h("form", { onsubmit: async ev => { ev.preventDefault(); const d = Object.fromEntries(new FormData(f)); try { await onsubmit(d, f); } catch (e) { fail(e); } } },
    h("div", { class: "row" }, fields.map(x => x.type === "select"
      ? h("label", {}, x.label, h("select", { name: x.name }, x.options.map(o => h("option", { value: o[0] }, o[1]))))
      : x.type === "textarea" ? h("label", {}, x.label, h("textarea", { name: x.name, rows: 2, required: x.required }))
      : h("label", {}, x.label, h("input", { name: x.name, type: x.type || "text", value: x.value ?? "", required: x.required, placeholder: x.placeholder, step: x.step })))),
    h("button", { type: "submit" }, submitLabel));
  return f;
}
const card = (title, ...kids) => h("div", { class: "card" }, title ? h("h2", {}, title) : null, ...kids);
const badge = (text, kind) => h("span", { class: "badge " + (kind || "") }, text);
const statusBadge = st => badge(st.replace(/_/g, " "), { paid: "good", settled: "good", unpaid: "bad", part_paid: "warn", under_objection: "warn" }[st]);

// ------------------------------------------------------------------ charts (single series, one hue, hover + table)
const tip = document.getElementById("tooltip");
function showTip(ev, text) { tip.textContent = text; tip.hidden = false; tip.style.left = ev.clientX + 12 + "px"; tip.style.top = ev.clientY - 28 + "px"; }
const hideTip = () => (tip.hidden = true);

function columnChart(points, { label, value, title }) {
  const W = 520, H = 220, L = 52, B = 26, T = 10, max = Math.max(1, ...points.map(value));
  const step = niceStep(max), top = Math.ceil(max / step) * step, bw = (W - L) / points.length;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title });
  for (let v = 0; v <= top; v += step) {
    const y = T + (H - B - T) * (1 - v / top);
    svg.append(s("line", { x1: L, x2: W, y1: y, y2: y, class: v ? "gridline" : "base" }), s("text", { x: L - 6, y: y + 4, "text-anchor": "end", class: "tick" }, nairaShort(v)));
  }
  points.forEach((p, i) => {
    const v = value(p), x = L + i * bw, hgt = (H - B - T) * (v / top), y = H - B - hgt, w = Math.max(2, bw - 2);
    const bar = s("path", { class: "bar", d: roundedTop(x + 1, y, w, hgt, Math.min(4, w / 2)) });
    const hit = s("rect", { class: "hit", x, y: T, width: bw, height: H - B - T });
    hit.addEventListener("mousemove", ev => { bar.classList.add("on"); showTip(ev, `${label(p)}: ${naira(v)}`); });
    hit.addEventListener("mouseleave", () => { bar.classList.remove("on"); hideTip(); });
    svg.append(bar, hit);
    if (i % Math.ceil(points.length / 8) === 0) svg.append(s("text", { x: x + bw / 2, y: H - 8, "text-anchor": "middle", class: "tick" }, label(p).slice(5)));
  });
  return h("div", { class: "chart" }, svg,
    h("details", {}, h("summary", {}, "Show as table"), table([{ label: "Day", key: "day", render: label }, { label: "Amount", num: true, render: p => naira(value(p)) }], points)));
}
function barList(rows, { label, value, note }) {
  const W = 520, rowH = 30, L = 150, R = 70, max = Math.max(1, ...rows.map(value));
  const svg = s("svg", { viewBox: `0 0 ${W} ${rows.length * rowH + 4}`, role: "img", "aria-label": "Collections by revenue head" });
  rows.forEach((r, i) => {
    const v = value(r), y = i * rowH + 6, w = Math.max(v > 0 ? 3 : 0, (W - L - R) * v / max);
    svg.append(s("text", { x: L - 8, y: y + 14, "text-anchor": "end", class: "lbl" }, label(r)));
    const bar = s("path", { class: "bar", d: roundedRight(L, y + 2, w, 16, Math.min(4, w)) });
    const hit = s("rect", { class: "hit", x: 0, y: y - 2, width: W, height: rowH });
    hit.addEventListener("mousemove", ev => { bar.classList.add("on"); showTip(ev, `${label(r)}: ${naira(v)}${note ? " · " + note(r) : ""}`); });
    hit.addEventListener("mouseleave", () => { bar.classList.remove("on"); hideTip(); });
    svg.append(bar, s("text", { x: L + w + 6, y: y + 14, class: "tick" }, nairaShort(v)), hit);
  });
  return h("div", { class: "chart" }, svg);
}
function niceStep(max) { const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw)), m = raw / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; }
function roundedTop(x, y, w, hgt, r) { if (hgt <= 0) return ""; r = Math.min(r, hgt); return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`; }
function roundedRight(x, y, w, hgt, r) { if (w <= 0) return ""; r = Math.min(r, w); return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt - r}Q${x + w},${y + hgt} ${x + w - r},${y + hgt}H${x}Z`; }

// ------------------------------------------------------------------ views
const VIEWS = {
  dashboard: { label: "Dashboard", perm: "report.read", render: viewDashboard },
  payers: { label: "Payers", perm: "payer.read", render: viewPayers },
  bills: { label: "Bills", perm: "payer.read", render: viewBills },
  payments: { label: "Payments", perm: "payment.read", render: viewPayments },
  recon: { label: "Reconciliation", perm: "payment.read", render: viewRecon },
  approvals: { label: "Approvals", perm: "report.read", render: viewApprovals },
  enforcement: { label: "Enforcement", perm: "payer.read", render: viewEnforcement },
  revenue: { label: "Revenue setup", perm: "revenue.read", render: viewRevenue },
  audit: { label: "Audit", perm: "audit.read", render: viewAudit },
  devices: { label: "Field devices", perm: "device.admin", render: viewDevices },
  users: { label: "Users & clients", perm: "user.admin", render: viewUsers },
};

async function viewDashboard(v) {
  const [sum, daily] = await Promise.all([api("/api/v1/reports/summary"), api("/api/v1/reports/daily?days=30")]);
  const kpi = (label, value, sub) => h("div", { class: "kpi" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value), sub ? h("div", { class: "sub" }, sub) : null);
  v.append(h("h1", {}, "Dashboard"), h("p", { class: "muted" }, `Month to date: ${sum.period.from} to ${sum.period.to}`),
    h("div", { class: "kpis" },
      kpi("Billed", naira(sum.billed_kobo), `${sum.bills_issued} bills`),
      kpi("Collected against bills", naira(sum.collected_against_bills_kobo), sum.collection_rate == null ? "" : `${(sum.collection_rate * 100).toFixed(1)}% of billed`),
      kpi("Payments received", naira(sum.payments_received_kobo), `${sum.payments_count} transactions`),
      kpi("Outstanding", naira(sum.outstanding_kobo), `${naira(sum.overdue_kobo)} overdue`),
      kpi("In suspense", naira(sum.suspense_kobo), `${sum.suspense_count} payment(s) to allocate`),
      kpi("Not yet in bank", naira(sum.unsettled_kobo), `${sum.unsettled_count} payments over 2 days old`)),
    h("div", { class: "grid2" },
      card("Payments received per day, last 30 days", columnChart(daily, { label: d => d.day, value: d => d.received_kobo, title: "Payments received per day" })),
      card("Collected by revenue head, this month",
        barList(sum.by_head.filter(r => r.billed_kobo > 0 || r.collected_kobo > 0), { label: r => r.name, value: r => r.collected_kobo, note: r => "billed " + naira(r.billed_kobo) }),
        h("details", {}, h("summary", {}, "Show as table"), table([{ label: "Head", key: "name" }, { label: "Billed", num: true, render: r => naira(r.billed_kobo) }, { label: "Collected", num: true, render: r => naira(r.collected_kobo) }], sum.by_head)))),
    h("div", { class: "grid2" },
      card("By channel", table([{ label: "Channel", key: "channel" }, { label: "Count", key: "n", num: true }, { label: "Amount", num: true, render: r => naira(r.kobo) }], sum.by_channel)),
      card("By location", table([{ label: "Location", key: "location" }, { label: "Collected", num: true, render: r => naira(r.collected_kobo) }], sum.by_location))));
}

async function viewPayers(v, arg) {
  if (arg) return viewPayer(v, arg);
  const results = h("div", { class: "scroll-x" });
  const search = async q => { results.replaceChildren(table(
    [{ label: "Payer no", key: "payer_no" }, { label: "Name", key: "name" }, { label: "Type", key: "payer_type" }, { label: "Tax ID", key: "tin" }, { label: "Phone", key: "phone" }],
    await api("/api/v1/payers?q=" + encodeURIComponent(q)), r => go("payers", r.id))); };
  v.append(h("h1", {}, "Payers"),
    card(null, form([{ name: "q", label: "Search by name, payer no, Tax ID or phone" }], "Search", d => search(d.q))), results);
  if (can("payer.write")) {
    const dupBox = h("div");
    v.append(card("Register a payer", form([
      { name: "payer_type", label: "Type", type: "select", options: [["individual", "Individual"], ["business", "Business"], ["government", "Government"], ["ngo", "NGO"]] },
      { name: "name", label: "Full name / business name", required: true }, { name: "tin", label: "Tax ID" },
      { name: "phone", label: "Phone", placeholder: "080..." }, { name: "address", label: "Address" }], "Register", async (d, f) => {
        const body = { ...d, tin: d.tin || null, phone: d.phone || null, confirm_not_duplicate: f.dataset.confirm === "1" };
        try { const p = await api("/api/v1/payers", { body }); toast(`Registered ${p.payer_no}`); go("payers", p.id); }
        catch (e) {
          if (e.detail?.code !== "possible_duplicate") throw e;
          dupBox.replaceChildren(h("p", { class: "error" }, "Possible duplicates. Open one, or confirm this is a new payer:"),
            table([{ label: "Payer no", key: "payer_no" }, { label: "Name", key: "name" }, { label: "Phone", key: "phone" }, { label: "Similarity", key: "name_similarity", num: true }], e.detail.candidates, r => go("payers", r.id)),
            h("button", { class: "secondary", onclick: () => { f.dataset.confirm = "1"; f.requestSubmit(); } }, "Not a duplicate: register anyway"));
        }
      }), dupBox));
  }
  search("");
}

async function viewPayer(v, id) {
  const [p, st, items] = await Promise.all([api("/api/v1/payers/" + id), api(`/api/v1/payers/${id}/statement`), api("/api/v1/revenue/items")]);
  v.append(h("h1", {}, `${p.name} `, h("span", { class: "muted" }, p.payer_no)),
    h("div", { class: "kpis" },
      h("div", { class: "kpi" }, h("div", { class: "label" }, "Outstanding"), h("div", { class: "value" }, naira(p.outstanding_kobo))),
      h("div", { class: "kpi" }, h("div", { class: "label" }, "Tax ID"), h("div", { class: "value" }, p.tin || "not captured")),
      h("div", { class: "kpi" }, h("div", { class: "label" }, "Phone"), h("div", { class: "value" }, p.phone || "—"))),
    card("Bills", table([{ label: "Ref", key: "bill_ref" }, { label: "Item", key: "item_name" }, { label: "Due", render: r => fmtDate(r.due_date) },
      { label: "Amount", num: true, render: r => naira(r.amount_kobo) }, { label: "Paid", num: true, render: r => naira(r.paid_kobo) }, { label: "Balance", num: true, render: r => naira(r.balance_kobo) }],
      p.bills, r => go("bills", r.bill_ref))),
    card("Assets", table([{ label: "Type", key: "asset_type" }, { label: "Identifier", key: "identifier" }, { label: "Attributes", render: r => JSON.stringify(r.attributes) }, { label: "Map", render: r => r.lat ? `${r.lat}, ${r.lng}` : "—" }], p.assets)));
  if (can("bill.create")) {
    v.append(card("Issue a bill", form([
      { name: "item_code", label: "Revenue item", type: "select", options: items.filter(i => i.rate_id).map(i => [i.code, `${i.name} (${i.head_code})`]) },
      { name: "asset_id", label: "Asset (if required)", type: "select", options: [["", "—"], ...p.assets.map(a => [a.id, `${a.asset_type} ${a.identifier}`])] },
      { name: "period_start", label: "Period start", type: "date", value: today() }, { name: "days", label: "Days (daily items)", type: "number", value: 1 }], "Issue bill", async d => {
        const b = await api("/api/v1/bills", { body: { payer_id: p.id, item_code: d.item_code, asset_id: d.asset_id ? Number(d.asset_id) : null, period_start: d.period_start, days: Number(d.days) } });
        toast(`Bill ${b.bill_ref} issued for ${naira(b.amount_kobo)}`); go("bills", b.bill_ref);
      })));
  }
  if (can("asset.write")) {
    v.append(card("Add an asset", form([
      { name: "asset_type", label: "Type", type: "select", options: ["property", "shop", "stall", "vehicle", "signage", "other"].map(x => [x, x]) },
      { name: "identifier", label: "Identifier (property id, plate, shop no)", required: true },
      { name: "value", label: "Assessed value ₦ (property)", type: "number", step: "0.01" }, { name: "units", label: "Units (e.g. sqm)", type: "number", step: "0.01" },
      { name: "lat", label: "Latitude", type: "number", step: "any" }, { name: "lng", label: "Longitude", type: "number", step: "any" }], "Add asset", async d => {
        const attributes = {}; if (d.value) attributes.assessed_value_kobo = toKobo(d.value); if (d.units) attributes.units = Number(d.units);
        await api("/api/v1/assets", { body: { payer_id: p.id, asset_type: d.asset_type, identifier: d.identifier, attributes, lat: d.lat ? Number(d.lat) : null, lng: d.lng ? Number(d.lng) : null } });
        toast("Asset added"); go("payers", p.id);
      })));
  }
  v.append(card("Statement", table([{ label: "Date", render: r => fmtDate(r.created_at) }, { label: "Type", key: "entry_type" }, { label: "Bill", key: "bill_ref" },
    { label: "Memo", key: "memo" }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) }, { label: "Balance", num: true, render: r => naira(r.running_balance_kobo) }], st.entries)));
}

async function viewBills(v, ref) {
  v.append(h("h1", {}, "Bills"), card(null, form([{ name: "ref", label: "Bill reference", value: ref || "", placeholder: "LG26-00000001-2" }], "Open", d => go("bills", d.ref.trim().toUpperCase()))));
  if (!ref) {
    const tabs = h("div", { class: "pill-tabs" }), list = h("div");
    const load = async st => list.replaceChildren(table([{ label: "Ref", key: "bill_ref" }, { label: "Payer", key: "payer_name" }, { label: "Item", key: "item_name" },
      { label: "Due", render: r => fmtDate(r.due_date) }, { label: "Balance", num: true, render: r => naira(r.balance_kobo) }], await api("/api/v1/bills?status=" + st), r => go("bills", r.bill_ref)));
    ["outstanding", "overdue", "paid"].forEach(st => tabs.append(h("button", { class: "secondary", onclick: () => load(st) }, st)));
    v.append(card("Recent bills", tabs, list)); load("outstanding"); return;
  }
  const b = await api("/api/v1/bills/" + encodeURIComponent(ref));
  v.append(card(`${b.bill_ref} · ${b.item_name}`,
    h("p", {}, statusBadge(b.status), " ", h("a", { href: "#payers/" + b.payer_id }, `${b.payer_name} (${b.payer_no})`), ` · period ${b.period_start} to ${b.period_end} · due ${b.due_date}`),
    h("div", { class: "kpis" }, ...[["Amount", b.amount_kobo], ["Charged incl. penalties", b.charged_kobo], ["Paid", b.paid_kobo], ["Waived", b.waived_kobo], ["Balance", b.balance_kobo]]
      .map(([l, k]) => h("div", { class: "kpi" }, h("div", { class: "label" }, l), h("div", { class: "value" }, naira(k))))),
    h("p", { class: "muted" }, "How calculated: " + b.calc.how + (b.calc.legal_reference ? ` · legal basis: ${b.calc.legal_reference}` : ""))),
    card("Ledger (append-only)", table([{ label: "#", key: "id" }, { label: "When", render: r => r.created_at.slice(0, 16).replace("T", " ") }, { label: "Type", key: "entry_type" },
      { label: "Memo", key: "memo" }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) },
      { label: "", render: r => can("approval.request") && r.entry_type !== "REVERSAL" ? h("button", { class: "link", onclick: ev => { ev.stopPropagation(); requestReversal(r); } }, "Request reversal") : "" }], b.ledger)),
    card("Receipts", table([{ label: "Receipt", render: r => h("a", { href: DEMO ? DEMO.verifyUrl(r.receipt_no) : "/verify/" + r.receipt_no, target: "_blank" }, r.receipt_no) }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) },
      { label: "QR", render: r => h("img", { src: DEMO ? DEMO.qrSrc(r.receipt_no) : `/api/v1/receipts/${r.receipt_no}/qr.png`, width: 72, alt: "QR for " + r.receipt_no }) }], b.receipts)),
    card("Enforcement actions", table([{ label: "When", render: r => fmtDate(r.created_at) }, { label: "Action", key: "action" }, { label: "Note", key: "note" }], b.enforcement)),
    card("Objections and appeals", table([{ label: "Objection", key: "id" }, { label: "Stage", key: "stage" }, { label: "Status", key: "status" }, { label: "Grounds", key: "grounds" }, { label: "Decision", key: "decision" }], b.objections)));
  if (DEMO && b.balance_kobo > 0) v.querySelectorAll(":scope > .card")[1].after(card("Simulate a payment (browser demo only)",
    h("p", { class: "muted" }, "On the platform, banks, USSD, card and POS providers report payments to the server. Here you can play the bank."),
    form([{ name: "amount", label: "Amount ₦", type: "number", step: "0.01", value: (b.balance_kobo / 100).toFixed(2), required: true },
      { name: "channel", label: "Paid by", type: "select", options: [["transfer", "Bank transfer"], ["card", "Card"], ["ussd", "USSD"], ["pos", "POS"], ["bank_branch", "Bank branch"]] }], "Pay as the bank",
      async d => { const r = await api("/api/v1/demo/pay", { body: { bill_ref: b.bill_ref, amount_kobo: toKobo(d.amount), channel: d.channel } });
        toast(r.receipt_no ? `Paid. Receipt ${r.receipt_no} issued` + (r.unapplied_kobo ? `; ${naira(r.unapplied_kobo)} over the balance went to suspense` : "") : "Paid; the amount went to suspense"); go("bills", b.bill_ref); })));
  if (can("approval.request") && b.balance_kobo > 0) v.append(card("Request a waiver (needs a second person to approve)", form(
    [{ name: "amount", label: "Amount ₦", type: "number", step: "0.01", required: true }, { name: "reason", label: "Reason and evidence", type: "textarea", required: true }], "Submit for approval",
    async d => { await api("/api/v1/approvals", { body: { kind: "waiver", payload: { bill_ref: b.bill_ref, amount_kobo: toKobo(d.amount) }, reason: d.reason } }); toast("Waiver request submitted"); })));
  if (can("enforcement.run") && b.balance_kobo > 0) v.append(card("Escalate", form([{ name: "action", label: "Action", type: "select", options: [["demand_notice", "Demand notice"], ["final_notice", "Final notice"], ["referred_to_legal", "Refer to legal"]] }, { name: "note", label: "Note" }],
    "Record", async d => { await api("/api/v1/enforcement/notices", { body: { bill_ref: b.bill_ref, ...d } }); toast("Recorded"); go("bills", b.bill_ref); })));
  if (can("objection.file") && b.status !== "under_objection") v.append(card("File an objection for the payer", form([{ name: "grounds", label: "Grounds", type: "textarea", required: true }],
    "File objection", async d => { await api("/api/v1/objections", { body: { bill_ref: b.bill_ref, grounds: d.grounds } }); toast("Objection filed; enforcement paused"); go("bills", b.bill_ref); })));
}

async function requestReversal(entry) {
  const reason = prompt(`Reason for reversing ledger entry #${entry.id} (${naira(entry.amount_kobo)})? A second person must approve.`);
  if (!reason) return;
  try { await api("/api/v1/approvals", { body: { kind: "reversal", payload: { ledger_entry_id: entry.id }, reason } }); toast("Reversal request submitted"); } catch (e) { fail(e); }
}

async function viewPayments(v) {
  const list = h("div");
  const load = async unapplied => list.replaceChildren(table([{ label: "#", key: "id" }, { label: "Provider", key: "provider" }, { label: "Txn", key: "provider_ref" }, { label: "Channel", key: "channel" },
    { label: "Quoted ref", key: "bill_ref" }, { label: "Paid", render: r => r.paid_at.slice(0, 16).replace("T", " ") }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) },
    { label: "Unapplied", num: true, render: r => r.unapplied_kobo ? naira(r.unapplied_kobo) : "" }, { label: "In bank", render: r => r.settled ? badge("settled", "good") : badge("not yet", "warn") },
    { label: "", render: r => r.unapplied_kobo > 0 && can("approval.request") ? h("button", { class: "link", onclick: () => requestAllocation(r) }, "Allocate…") : "" }],
    await api("/api/v1/payments?unapplied=" + unapplied)));
  v.append(h("h1", {}, "Payments"), h("p", { class: "muted" }, "Payments arrive from banks, USSD, card and POS providers. Staff cannot record cash."),
    card(null, h("div", { class: "pill-tabs" }, h("button", { class: "secondary", onclick: () => load(false) }, "All"), h("button", { class: "secondary", onclick: () => load(true) }, "Suspense (unapplied)")), list));
  load(false);
}
async function requestAllocation(p) {
  const ref = prompt(`Allocate ${naira(p.unapplied_kobo)} from ${p.provider_ref} to which bill reference?`); if (!ref) return;
  const reason = prompt("Evidence (e.g. teller slip, payer statement):"); if (!reason) return;
  try { await api("/api/v1/approvals", { body: { kind: "allocation", payload: { payment_id: p.id, bill_ref: ref.trim().toUpperCase() }, reason } }); toast("Allocation request submitted for approval"); } catch (e) { fail(e); }
}

async function viewRecon(v) {
  const ex = await api("/api/v1/recon/exceptions");
  v.append(h("h1", {}, "Reconciliation"));
  if (can("recon.run")) {
    const f = h("form", { onsubmit: async ev => { ev.preventDefault(); try { const r = await api("/api/v1/recon/statements", { body: new FormData(f) }); toast(`Loaded ${r.lines} lines; matched ${r.auto_match.matched_by_provider_ref + r.auto_match.matched_by_narration}`); go("recon"); } catch (e) { fail(e); } } },
      h("div", { class: "row" }, h("label", {}, "Bank", h("input", { name: "bank", required: true })), h("label", {}, "Account no", h("input", { name: "account_no", required: true })),
        h("label", {}, "Statement date", h("input", { name: "statement_date", type: "date", value: today(), required: true })), h("label", {}, "CSV file", h("input", { name: "file", type: "file", accept: ".csv", required: true }))),
      h("button", { type: "submit" }, "Upload and match"));
    v.append(card("Load a bank statement", h("p", { class: "muted" }, "CSV columns: value_date, amount, bank_ref, provider_ref, narration"), f));
  }
  v.append(card(`Reported paid but not in the bank (${naira(ex.unsettled_total_kobo)})`, h("p", { class: "muted" }, "Possible leakage. Chase the provider for settlement."),
      table([{ label: "Provider", key: "provider" }, { label: "Txn", key: "provider_ref" }, { label: "Ref", key: "bill_ref" }, { label: "Paid", render: r => fmtDate(r.paid_at) }, { label: "Days", key: "days_outstanding", num: true }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) }], ex.unsettled_payments)),
    card(`In the bank but not identified (${naira(ex.unidentified_total_kobo)})`,
      table([{ label: "Line", key: "id" }, { label: "Bank", key: "bank" }, { label: "Date", key: "value_date" }, { label: "Narration", key: "narration" }, { label: "Amount", num: true, render: r => naira(r.amount_kobo) }], ex.unidentified_credits)),
    card("Amount mismatches", table([{ label: "Line", key: "line_id" }, { label: "Payment", key: "payment_id" }, { label: "Txn", key: "provider_ref" }, { label: "Bank says", num: true, render: r => naira(r.bank_amount_kobo) }, { label: "Provider said", num: true, render: r => naira(r.reported_amount_kobo) }], ex.amount_mismatches)));
}

async function viewApprovals(v) {
  const rows = await api("/api/v1/approvals?status=pending");
  const decide = async (r, ok) => {
    const note = prompt(`${ok ? "Approve" : "Reject"} ${r.kind} #${r.id}: your note`); if (!note) return;
    try { await api(`/api/v1/approvals/${r.id}/${ok ? "approve" : "reject"}`, { body: { note } }); toast("Done"); go("approvals"); } catch (e) { fail(e); }
  };
  v.append(h("h1", {}, "Approvals"), h("p", { class: "muted" }, "Two-person rule: you can never decide a request you made."),
    card("Pending", table([{ label: "#", key: "id" }, { label: "Request", key: "summary" }, { label: "Reason", key: "reason" },
      { label: "Requested by", key: "requested_by_name" }, { label: "", render: r => can("approval.decide") && r.requested_by !== S.user.id
        ? h("span", {}, h("button", { onclick: () => decide(r, true) }, "Approve"), " ", h("button", { class: "secondary", onclick: () => decide(r, false) }, "Reject")) : "" }], rows)));
  const done = await api("/api/v1/approvals?status=all");
  v.append(card("History", table([{ label: "#", key: "id" }, { label: "Request", key: "summary" }, { label: "Status", key: "status" }, { label: "By", key: "requested_by_name" }, { label: "Decided by", key: "decided_by_name" }, { label: "Note", key: "decision_note" }], done.filter(r => r.status !== "pending"))));
}

async function viewEnforcement(v) {
  const [d, objs] = await Promise.all([api("/api/v1/enforcement/defaulters"), api("/api/v1/objections")]);
  v.append(h("h1", {}, "Enforcement"));
  if (can("enforcement.run")) v.append(card("Daily runs", h("div", { class: "row" },
    h("button", { onclick: async () => { try { const r = await api("/api/v1/enforcement/reminders", { body: {} }); toast(`${r.reminders_queued} reminders queued`); } catch (e) { fail(e); } } }, "Send SMS reminders"),
    h("button", { class: "secondary", onclick: async () => { try { const r = await api("/api/v1/enforcement/penalties", { body: {} }); toast(`Penalties on ${r.bills_penalised} bills: ${naira(r.penalty_total_kobo)}`); go("enforcement"); } catch (e) { fail(e); } } }, "Apply late penalties"))));
  v.append(card(`Defaulters: ${d.count} bills, ${naira(d.total_kobo)}`, h("p", { class: "muted" }, "Bills under open objection are excluded."),
    table([{ label: "Ref", key: "bill_ref" }, { label: "Payer", key: "payer_name" }, { label: "Item", key: "item_name" }, { label: "Days overdue", key: "days_overdue", num: true },
      { label: "Last action", key: "last_action" }, { label: "Balance", num: true, render: r => naira(r.balance_kobo) }], d.defaulters, r => go("bills", r.bill_ref))));
  const decide = async o => {
    const status = prompt("Decision: upheld, partly_upheld, dismissed or withdrawn"); if (!status) return;
    const decision = prompt("Reasons for the decision"); if (!decision) return;
    const relief = ["upheld", "partly_upheld"].includes(status) ? toKobo(prompt("Relief to waive (₦)") || 0) : 0;
    try { const r = await api(`/api/v1/objections/${o.id}/decide`, { body: { status, decision, relief_kobo: relief } }); toast(r.waiver_approval_id ? `Decided; waiver #${r.waiver_approval_id} awaits a second approver` : "Decided"); go("enforcement"); } catch (e) { fail(e); }
  };
  v.append(card("Open objections and appeals", table([{ label: "#", key: "id" }, { label: "Stage", key: "stage" }, { label: "Bill", key: "bill_ref" }, { label: "Payer", key: "payer_name" },
    { label: "Grounds", key: "grounds" }, { label: "Via", key: "filed_via" }, { label: "", render: o => can("objection.decide") ? h("button", { class: "link", onclick: () => decide(o) }, "Decide…") : "" }], objs)));
}

async function viewRevenue(v) {
  const [heads, items] = await Promise.all([api("/api/v1/revenue/heads"), api("/api/v1/revenue/items")]);
  const rate = i => i.basis === "percent_of_value" ? `${(i.rate_bp / 100).toFixed(2)}% (min ${naira(i.min_kobo)})` : i.amount_kobo != null ? naira(i.amount_kobo) + (i.basis === "per_unit" ? " / unit" : "") : "no rate";
  v.append(h("h1", {}, "Revenue setup"), card("Items and current rates", table([{ label: "Head", key: "head_code" }, { label: "Code", key: "code" }, { label: "Item", key: "name" }, { label: "Frequency", key: "frequency" },
    { label: "Rate", render: rate }, { label: "Penalty", render: i => i.penalty_bp_per_month ? `${i.penalty_bp_per_month / 100}%/month after ${i.penalty_grace_days}d` : "—" },
    { label: "From", render: i => fmtDate(i.rate_from) }, { label: "Legal basis", key: "legal_reference" }], items)));
  if (can("revenue.request")) v.append(card("Propose a rate change (takes effect only after approval; never backdated)", form([
    { name: "item_code", label: "Item", type: "select", options: items.map(i => [i.code, i.name]) }, { name: "amount", label: "Amount ₦ (flat / per unit)", type: "number", step: "0.01" },
    { name: "rate_pct", label: "or % of value", type: "number", step: "0.01" }, { name: "valid_from", label: "Effective from", type: "date", required: true },
    { name: "legal_reference", label: "Legal reference", required: true }, { name: "reason", label: "Reason", type: "textarea", required: true }], "Submit for approval", async d => {
      const payload = { item_code: d.item_code, valid_from: d.valid_from, legal_reference: d.legal_reference };
      if (d.amount) payload.amount_kobo = toKobo(d.amount); if (d.rate_pct) payload.rate_bp = Math.round(parseFloat(d.rate_pct) * 100);
      await api("/api/v1/approvals", { body: { kind: "rate", payload, reason: d.reason } }); toast("Rate change submitted for approval");
    })));
  if (can("revenue.write")) v.append(card("Add a revenue item", form([
    { name: "head_code", label: "Head", type: "select", options: heads.map(x => [x.code, x.name]) }, { name: "code", label: "Code (A-Z, 0-9, _)", required: true }, { name: "name", label: "Name", required: true },
    { name: "basis", label: "Basis", type: "select", options: [["flat", "Flat"], ["per_unit", "Per unit"], ["percent_of_value", "% of value"]] },
    { name: "frequency", label: "Frequency", type: "select", options: ["daily", "monthly", "quarterly", "annual", "one_off"].map(x => [x, x]) },
    { name: "asset_type", label: "Asset type", type: "select", options: [["", "none"], ...["property", "shop", "stall", "vehicle", "signage"].map(x => [x, x])] }, { name: "due_days", label: "Days to pay", type: "number", value: 30 }],
    "Add item", async d => { await api("/api/v1/revenue/items", { body: { ...d, asset_type: d.asset_type || null, due_days: Number(d.due_days) } }); toast("Item added; now propose its rate"); go("revenue"); })));
}

async function viewAudit(v) {
  const box = h("div");
  v.append(h("h1", {}, "Audit"), card("Tamper check", h("p", { class: "muted" }, "Recomputes the SHA-256 hash chains over the ledger and the audit log. Record the head hashes in the auditor's daily minutes."),
    h("button", { onclick: async () => { try { const r = await api("/api/v1/audit/verify"); box.replaceChildren(table([{ label: "Chain", key: "t" }, { label: "Rows", key: "rows_checked", num: true },
      { label: "Status", render: x => x.intact ? badge("intact", "good") : badge("BROKEN at " + x.first_bad_id, "bad") }, { label: "Head hash", render: x => h("code", {}, x.head_hash) }],
      Object.entries(r).map(([t, x]) => ({ t, ...x })))); } catch (e) { fail(e); } } }, "Verify now"), box));
  const rows = await api("/api/v1/audit?limit=200");
  v.append(card("Latest activity", table([{ label: "#", key: "id" }, { label: "When", render: r => r.ts.slice(0, 19).replace("T", " ") }, { label: "Who", key: "actor" }, { label: "Action", key: "action" },
    { label: "Entity", render: r => r.entity ? `${r.entity} ${r.entity_id ?? ""}` : "—" }, { label: "Details", render: r => h("code", {}, JSON.stringify(r.details).slice(0, 120)) }], rows)));
}

async function viewDevices(v) {
  const { devices, agents } = await api("/api/v1/field/devices");
  const ago = t => { if (!t) return "never"; const m = Math.round((Date.now() - new Date(t)) / 60000); return m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`; };
  v.append(h("h1", {}, "Field devices"),
    h("p", { class: "muted" }, "Each agent's phone shows its own device code on the sign-in screen. Register it here before the agent's first sync. Deactivate a lost or stolen phone at once: it can no longer upload, and the agent is signed out everywhere."),
    card("Register a phone", form([
      { name: "user_id", label: "Field agent", type: "select", options: agents.map(a => [a.id, `${a.full_name} (${a.username})`]) },
      { name: "device_code", label: "Device code shown on the phone", placeholder: "DEV-XXXX-XXXX", required: true }], "Register", async d => {
        await api("/api/v1/field/devices", { body: { user_id: Number(d.user_id), device_code: d.device_code.trim().toUpperCase() } });
        toast("Phone registered"); go("devices");
      })),
    card("Phones", table([{ label: "Device", render: r => h("code", {}, r.device_code) }, { label: "Agent", render: r => `${r.full_name} (${r.username})` },
      { label: "Status", render: r => r.active ? badge("active", "good") : badge("deactivated", "bad") },
      { label: "Last sync", render: r => ago(r.last_sync) }, { label: "Events", key: "events_synced", num: true },
      { label: "", render: r => r.active ? h("button", { class: "link", onclick: async () => {
        if (!confirm(`Deactivate ${r.device_code}? Anything captured on it but not yet synced will be lost.`)) return;
        try { await api(`/api/v1/field/devices/${r.id}/deactivate`, { body: {} }); toast("Phone deactivated"); go("devices"); } catch (e) { fail(e); } } }, "Deactivate") : "" }],
      devices)));
}

async function viewUsers(v) {
  const users = await api("/api/v1/users");
  v.append(h("h1", {}, "Users & API clients"),
    card("Staff accounts", table([{ label: "Username", key: "username" }, { label: "Name", key: "full_name" }, { label: "Role", key: "role" }, { label: "Active", render: u => u.active ? "yes" : "no" },
      { label: "", render: u => u.active && u.id !== S.user.id ? h("button", { class: "link", onclick: async () => { if (confirm(`Deactivate ${u.username}?`)) { try { await api(`/api/v1/users/${u.id}/deactivate`, { body: {} }); go("users"); } catch (e) { fail(e); } } } }, "Deactivate") : "" }], users)),
    card("Create a staff account", form([{ name: "username", label: "Username", required: true }, { name: "full_name", label: "Full name", required: true },
      { name: "role", label: "Role", type: "select", options: ["revenue_officer", "supervisor", "field_agent", "finance", "auditor", "admin"].map(x => [x, x]) },
      { name: "password", label: "Initial password (10+ chars)", type: "password", required: true }], "Create", async d => { await api("/api/v1/users", { body: d }); toast("User created"); go("users"); })),
    card("Onboard a bank / payment provider", form([{ name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, { name: "channels", label: "Channels (comma separated)", value: "transfer,ussd,card,bank_branch" }],
      "Create client", async d => { const r = await api("/api/v1/api-clients", { body: { code: d.code, name: d.name, channels: d.channels.split(",").map(x => x.trim()).filter(Boolean) } });
        alert(`Signing secret for ${r.code} (shown once, send it securely):\n\n${r.secret}`); })));
}

// ------------------------------------------------------------------ shell
function go(view, arg) {
  const hash = "#" + (arg != null ? `${view}/${encodeURIComponent(arg)}` : view);
  if (location.hash === hash) route();   // same page: no hashchange event fires, so re-render it here
  else location.hash = hash;
}
async function route() {
  const [name, arg] = location.hash.slice(1).split("/");
  const allowed = Object.keys(VIEWS).filter(k => can(VIEWS[k].perm));
  const view = allowed.includes(name) ? name : allowed[0];
  document.querySelectorAll("nav a").forEach(a => a.classList.toggle("active", a.dataset.v === view));
  const v = document.getElementById("view"); v.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  const frag = h("div");
  try { await VIEWS[view].render(frag, arg ? decodeURIComponent(arg) : undefined); v.replaceChildren(frag); }
  catch (e) { v.replaceChildren(h("h1", {}, "Could not load"), h("p", { class: "error" }, e.message)); }
}
async function start() {
  try { const me = await api("/api/v1/auth/me"); S.user = me; S.perms = new Set(me.permissions); }
  catch { return showLogin(); }
  document.getElementById("login").classList.add("hidden"); document.getElementById("shell").classList.remove("hidden");
  const role = S.user.role.replace("_", " ");
  document.getElementById("who").replaceChildren(h("strong", {}, S.user.full_name), h("span", {}, role[0].toUpperCase() + role.slice(1)));
  document.getElementById("nav").replaceChildren(...Object.entries(VIEWS).filter(([, x]) => can(x.perm)).map(([k, x]) => h("a", { href: "#" + k, "data-v": k }, x.label)));
  route();
}
function showLogin() { document.getElementById("shell").classList.add("hidden"); document.getElementById("login").classList.remove("hidden"); }
function logout() { if (S.token) fetch("/api/v1/auth/logout", { method: "POST", headers: { Authorization: "Bearer " + S.token } }); S.token = null; sessionStorage.removeItem("igr_token"); showLogin(); }

document.getElementById("login-form").addEventListener("submit", async ev => {
  ev.preventDefault(); const d = Object.fromEntries(new FormData(ev.target));
  try { const r = await api("/api/v1/auth/login", { body: d }); S.token = r.token; sessionStorage.setItem("igr_token", r.token); document.getElementById("login-error").textContent = ""; start(); }
  catch (e) { document.getElementById("login-error").textContent = e.message; }
});
document.getElementById("logout").addEventListener("click", logout);
// The council's own name on the sign-in screen and in the header, from its settings.
api("/api/v1/public/info").then(i => {
  if (i.lga_name) document.querySelectorAll("[data-lga]").forEach(el => (el.textContent = i.lga_name));
  if (i.state_name) document.querySelectorAll("[data-state]").forEach(el => (el.textContent = i.state_name));
  document.title = `${i.lga_name || "Revenue"} revenue portal${DEMO ? " (demo)" : ""}`;
}).catch(() => {});
window.addEventListener("hashchange", () => S.user && route());
start();
