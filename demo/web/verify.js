/* Receipt check for the browser demo, laid out like the platform's public /verify page.
   Receipts recorded from the platform carry its Ed25519 signature, which is checked here against the
   platform's public key. Receipts made in the browser demo are not signed (the signing key never leaves
   the server), and the page says so. */
"use strict";
(async () => {
  const no = decodeURIComponent(location.hash.slice(1)).trim().toUpperCase();
  const $ = id => document.getElementById(id);
  const CHANNELS = { bank_branch: "Bank branch", transfer: "Bank transfer", card: "Card", ussd: "USSD", pos: "POS", direct_debit: "Direct debit" };
  const naira = k => { k = Number(k || 0); return `NGN ${Math.floor(k / 100).toLocaleString("en-US")}.${String(k % 100).padStart(2, "0")}`; };
  const lagos = iso => new Date(iso).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true })
    .replace(" at ", ", ").replace(/\s?(am|pm)$/i, (m, x) => " " + x.toLowerCase());

  const data = await fetch("data.json", { cache: "no-cache" }).then(r => r.json());
  let state = null;
  try { state = JSON.parse(localStorage.getItem("igr_browser_demo")); } catch { /* use the recorded data */ }
  if (!state || state.v !== data.recorded_on) state = data;
  const r = state.receipts.find(x => x.receipt_no === no);

  let valid = !!r, reason = r ? "" : "No such receipt. It may be forged.", note = "";
  if (r && state.ledger.some(e => e.reverses_entry_id === r.ledger_entry_id)) { valid = false; reason = "This payment was reversed after the receipt was issued."; }
  if (r && r.signature) {
    const sig = await checkSignature(r.payload, r.signature, data.receipt_public_key);
    if (sig === false) { valid = false; reason = "Signature does not match."; }
    note = sig ? "Signature checked in your browser against the platform's public key: this receipt was signed by the platform."
               : sig === null ? "This browser cannot check Ed25519 signatures, so only the receipt record was checked." : "";
  } else if (r) {
    note = "Demo receipt: issued in this browser and not signed. On the platform every receipt is signed by the server, and the QR code holds the signature so field officers can check it offline.";
  }

  document.title = valid ? "Genuine receipt" : "Receipt not valid";
  $("title").textContent = valid ? "GENUINE RECEIPT" : "NOT VALID";
  $("title").className = valid ? "ok" : "bad";
  $("reason").textContent = reason;
  const p = r ? r.payload : {};
  for (const [k, v] of [["Receipt", p.rn || no], ["Payer", p.payer], ["For", p.item], ["Bill ref", p.ref], ["Amount", r ? naira(p.amt) : ""],
                        ["Paid by", CHANNELS[p.ch] || p.ch], ["Paid on", p.paid ? lagos(p.paid) + " (Nigerian time)" : ""]]) {
    const tr = document.createElement("tr"), th = document.createElement("th"), td = document.createElement("td");
    th.textContent = k; td.textContent = v || ""; tr.append(th, td); $("rows").append(tr);
  }
  $("note").textContent = (note ? note + " " : "") + "Browser demo with fictional data.";

  // Same canonical form the server signs: keys sorted, no spaces, non-ASCII kept as is.
  function canonical(v) {
    if (Array.isArray(v)) return "[" + v.map(canonical).join(",") + "]";
    if (v && typeof v === "object") return "{" + Object.keys(v).sort().map(k => JSON.stringify(k) + ":" + canonical(v[k])).join(",") + "}";
    return JSON.stringify(v);
  }
  async function checkSignature(payload, sigB64u, keyB64u) {
    const bytes = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0));
    try {
      const key = await crypto.subtle.importKey("raw", bytes(keyB64u), { name: "Ed25519" }, false, ["verify"]);
      return await crypto.subtle.verify({ name: "Ed25519" }, key, bytes(sigB64u), new TextEncoder().encode(canonical(payload)));
    } catch { return null; }
  }
})();
