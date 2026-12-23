// End-to-end check of the browser demo, served like GitHub Pages under /lga-igr-platform/.
// Needs Playwright with Chromium. Run against the recorded data (run "Reset demo" first if you used it):
//   scripts/build_browser_demo.sh /tmp/site && mkdir -p /tmp/pages && ln -sfn /tmp/site /tmp/pages/lga-igr-platform
//   (cd /tmp/pages && python3 -m http.server 8765 &) && node demo/test_browser_demo.js
const { chromium } = require("playwright");
const BASE = process.env.DEMO_URL || "http://localhost:8765/lga-igr-platform/";
const SHOTS = process.env.SHOTS_DIR || require("os").tmpdir() + "/igr-demo-shots/";
const ok = (cond, msg) => { if (!cond) throw new Error("FAILED: " + msg); console.log("ok  " + msg); };

(async () => {
  require("fs").mkdirSync(SHOTS, { recursive: true });
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => m.type() === "error" && errors.push(m.text()));
  const offsite = [];
  page.on("request", r => { const u = new URL(r.url()); if (u.pathname.includes("/api/v1/")) offsite.push(r.url()); });
  page.on("dialog", d => d.accept(dialogAnswer.shift() ?? ""));
  let dialogAnswer = [];

  const signIn = async user => {
    await page.goto(BASE); await page.waitForSelector("#login-form", { state: "visible" });
    await page.click(`.demo-login-row button:text-is("${user}")`); await page.click("#login-form button[type=submit]");
    await page.waitForSelector("#shell:not(.hidden)"); await page.waitForSelector("main h1");
  };
  const signOut = async () => { await page.click("#logout"); await page.waitForSelector("#login:not(.hidden)"); };
  const toast = async () => { await page.waitForSelector("#toast:not([hidden])"); const t = await page.textContent("#toast"); await page.evaluate(() => (document.getElementById("toast").hidden = true)); return t; };
  const fill = async (cardTitle, values) => { const c = page.locator(".card", { has: page.locator("h2", { hasText: cardTitle }) }); for (const [n, v] of Object.entries(values)) { const el = c.locator(`[name=${n}]`); (await el.evaluate(e => e.tagName)) === "SELECT" ? await el.selectOption(v) : await el.fill(String(v)); } await c.locator("button[type=submit]").click(); };

  // 1. Sign-in screen
  await page.goto(BASE);
  await page.waitForSelector(".demo-bar");
  ok(await page.isVisible(".demo-logins"), "sign-in help is shown");
  await page.screenshot({ path: SHOTS + "01-login.png" });

  // 2. Officer: register, add a shop, bill it
  await signIn("officer");
  ok((await page.textContent("main h1")) === "Dashboard", "officer lands on the dashboard");
  const billedBefore = await page.textContent(".kpi .value");
  await page.click('nav a[data-v="payers"]'); await page.waitForSelector("main h1:text('Payers')");
  await page.waitForSelector("main table");
  ok((await page.locator("main table tbody tr").count()) === 30, "30 recorded payers listed");
  await fill("Register a payer", { payer_type: "business", name: "Chidinma Okafor Provisions", phone: "0803 111 2233", tin: "" });
  await page.waitForSelector("main h1:has-text('Chidinma Okafor Provisions')");
  ok((await toast()).startsWith("Registered P0000031"), "payer registered as P0000031");
  await fill("Add an asset", { asset_type: "shop", identifier: "SHOP-B12" });
  ok((await toast()) === "Asset added", "shop added");
  await page.waitForSelector("text=SHOP-B12");
  const shopOpt = await page.locator('.card:has(h2:text("Issue a bill")) select[name=asset_id] option', { hasText: "SHOP-B12" }).getAttribute("value");
  await fill("Issue a bill", { item_code: "WASTE", asset_id: shopOpt });
  const t1 = await toast(); ok(/Bill LG26-00000101-\d issued for ₦1,500\.00/.test(t1), "bill issued: " + t1);
  const ref = t1.match(/LG26-\d{8}-\d/)[0];
  await page.waitForSelector("text=How calculated");
  ok((await page.textContent("main")).includes("How calculated: flat rate NGN 1,500.00"), "calculation shown in naira");
  // Duplicate bill is refused
  await page.goto(BASE + "#payers/31"); await page.waitForSelector("text=Issue a bill");
  await fill("Issue a bill", { item_code: "WASTE", asset_id: shopOpt });
  ok((await toast()).includes("Already billed for this period"), "duplicate bill refused");

  // 3. Pay ₦1,000 as the bank
  await page.goto(BASE + "#bills/" + ref); await page.waitForSelector("text=Simulate a payment");
  await fill("Simulate a payment", { amount: "1000", channel: "transfer" });
  const t2 = await toast(); ok(/Paid\. Receipt RC26000000060 issued/.test(t2), "payment receipted: " + t2);
  await page.waitForSelector("text=part paid");
  const qr = await page.getAttribute('img[alt="QR for RC26000000060"]', "src");
  ok(qr && qr.startsWith("data:image/gif"), "receipt QR drawn in the browser");
  const href = await page.getAttribute('a:text("RC26000000060")', "href");
  ok(href === "verify.html#RC26000000060", "receipt links to the check page");

  // 4. Waiver request for the rest
  await fill("Request a waiver", { amount: "500", reason: "Shop closed for renovation for two weeks; letter from market association on file." });
  ok((await toast()) === "Waiver request submitted", "waiver requested");
  await page.screenshot({ path: SHOTS + "02-bill-part-paid.png", fullPage: true });
  ok(!(await page.isVisible('nav a[data-v="approvals"]')) || !(await page.textContent("main")).includes("Approve"), "officer has no approve button");
  await signOut();

  // 5. Supervisor approves
  await signIn("supervisor");
  await page.click('nav a[data-v="approvals"]'); await page.waitForSelector("text=Waive NGN 500.00 on bill " + ref);
  dialogAnswer = ["Evidence checked"];
  await page.click('main button:text-is("Approve")');
  ok((await toast()) === "Done", "supervisor approved the waiver");
  await page.goto(BASE + "#bills/" + ref); await page.waitForSelector("main .badge");
  ok((await page.textContent("main .badge")) === "paid", "bill now paid");
  const kpis = await page.locator("main .kpi .value").allTextContents();
  ok(kpis.join("|") === "₦1,500.00|₦1,500.00|₦1,000.00|₦500.00|₦0.00", "amount, charged, paid, waived, balance: " + kpis.join(" | "));
  await page.screenshot({ path: SHOTS + "03-bill-settled.png", fullPage: true });
  // Two-person rule: the supervisor's own request cannot be approved by the supervisor
  const own = await page.evaluate(async () => {
    const h = { Authorization: "Bearer " + sessionStorage.getItem("igr_token"), "Content-Type": "application/json" };
    const a = await (await fetch("/api/v1/approvals", { method: "POST", headers: h, body: JSON.stringify({ kind: "reversal", payload: { ledger_entry_id: 1 }, reason: "test" }) })).json();
    const r = await fetch(`/api/v1/approvals/${a.id}/approve`, { method: "POST", headers: h, body: JSON.stringify({ note: "self" }) });
    return [r.status, (await r.json()).detail.message];
  });
  ok(own[0] === 403 && own[1].startsWith("You cannot decide a request you made"), "two-person rule enforced: " + own[1]);
  await signOut();

  // 6. Receipt check pages
  const v = await ctx.newPage();
  await v.goto(BASE + "verify.html#RC26000000060"); await v.waitForFunction(() => document.getElementById("title").textContent !== "Checking…");
  ok((await v.textContent("h1")) === "GENUINE RECEIPT", "new receipt checks as genuine");
  ok((await v.textContent("body")).includes("NGN 1,000.00") && (await v.textContent("body")).includes("Demo receipt"), "new receipt says it is an unsigned demo receipt");
  await v.goto(BASE + "verify.html#RC26000000001"); await v.reload(); await v.waitForFunction(() => document.getElementById("title").textContent !== "Checking…");
  const recNote = await v.textContent("#note");
  ok((await v.textContent("h1")) === "GENUINE RECEIPT" && recNote.includes("signed by the platform"), "recorded receipt's real signature verifies: " + recNote.slice(0, 60));
  await v.screenshot({ path: SHOTS + "04-verify.png" });
  await v.goto(BASE + "verify.html#RC99999999999"); await v.reload(); await v.waitForFunction(() => document.getElementById("title").textContent !== "Checking…");
  ok((await v.textContent("h1")) === "NOT VALID", "unknown receipt is NOT VALID");
  // Tampered signature fails
  const tampered = await v.evaluate(async () => {
    const st = JSON.parse(localStorage.getItem("igr_browser_demo")); st.receipts[0].payload.amt += 100; localStorage.setItem("igr_browser_demo", JSON.stringify(st)); return true;
  });
  await v.goto(BASE + "verify.html#RC26000000001"); await v.reload(); await v.waitForFunction(() => document.getElementById("title").textContent !== "Checking…");
  ok((await v.textContent("h1")) === "NOT VALID" && (await v.textContent("#reason")).includes("Signature does not match"), "altered receipt amount fails the signature check");
  await v.evaluate(() => { const st = JSON.parse(localStorage.getItem("igr_browser_demo")); st.receipts[0].payload.amt -= 100; localStorage.setItem("igr_browser_demo", JSON.stringify(st)); });
  await v.close();

  // 7. Finance, auditor, admin screens
  await signIn("finance");
  ok((await page.textContent("main")).includes("Dashboard"), "finance dashboard");
  await page.click('nav a[data-v="payments"]'); await page.waitForSelector("text=DEMO-000061");
  ok(true, "simulated payment listed under Payments");
  await page.click('nav a[data-v="recon"]'); await page.waitForSelector("text=Reported paid but not in the bank");
  ok(true, "reconciliation renders");
  await page.click('nav a[data-v="dashboard"]'); await page.waitForSelector(".kpi");
  const billedAfter = await page.textContent(".kpi .value");
  ok(billedBefore !== billedAfter, `dashboard billed figure moved: ${billedBefore} -> ${billedAfter}`);
  await page.screenshot({ path: SHOTS + "05-dashboard.png" });
  await signOut();
  await signIn("auditor");
  await page.click('nav a[data-v="audit"]'); await page.waitForSelector("text=Latest activity");
  const auditText = await page.textContent("main");
  ok(auditText.includes("approval.approved") && auditText.includes("bill.issue") && auditText.includes("payer.view"), "audit shows the visitor's actions, including payer views");
  await page.click('main button:text-is("Verify now")'); await page.waitForSelector("text=intact");
  ok(true, "tamper check runs");
  await signOut();
  await signIn("admin");
  await page.click('nav a[data-v="devices"]'); await page.waitForSelector("text=DEV-AG1-0001"); ok(true, "field devices render");
  await page.click('nav a[data-v="users"]'); await page.waitForSelector("text=Staff accounts"); ok(true, "users render");
  await page.click('nav a[data-v="revenue"]'); await page.waitForSelector("text=Items and current rates"); ok(true, "revenue setup renders");

  // 8. Persistence and reset
  await signOut(); await signIn("officer"); await page.reload(); await page.waitForSelector("main h1");
  await page.goto(BASE + "#payers/31"); await page.waitForSelector("text=Chidinma Okafor Provisions"); ok(true, "changes survive a reload");
  dialogAnswer = [""];
  await page.click(".demo-bar button"); await page.waitForSelector("#login-form", { state: "visible" });
  await signIn("officer");
  await page.click('nav a[data-v="enforcement"]'); await page.waitForSelector("text=Defaulters"); ok(true, "enforcement renders (officer)");
  await page.goto(BASE + "#payers/31"); await page.waitForSelector("main h1");
  ok((await page.textContent("main h1")).includes("Musa") || !(await page.textContent("main")).includes("Chidinma"), "reset returns to the recorded data");

  ok(offsite.length === 0, "no request ever left the browser for /api/v1 (" + offsite.length + ")");
  ok(errors.length === 0, "no script errors" + (errors.length ? ": " + errors.join(" / ") : ""));
  await browser.close();
})().catch(e => { console.error(e.message); process.exit(1); });
