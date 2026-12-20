// Wire invoices: the operator fills in the wire instructions, a director confirms, and the invoice is kept under the
// program in Customers with its PDF.   node walk-wire-invoice.mjs <base> <out-dir> <walk.json>
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, out, cfgFile] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const cfg = JSON.parse(readFileSync(cfgFile, 'utf-8'));
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const errs = [];

const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: 1366, height: 900 }, acceptDownloads: true });
const page = await ctx.newPage();
page.on('pageerror', (e) => errs.push(e.message));
await page.goto(base + '/app/admin.html', { waitUntil: 'networkidle' });
await page.fill('#key', cfg.key);
await page.click('#enter');
await page.waitForSelector('#crm-list .prog', { timeout: 15000 });
await page.click('[data-page="money"]');
await page.waitForSelector('#wire-state .pill');
check(/Not set up/.test(await page.locator('#wire-state').innerText()), 'wire starts not set up');

const fill = { beneficiary_name: 'K6 Labs LLC', beneficiary_address: '100 Main St\nNashville TN 37201', bank_name: 'Example Bank',
  routing_number: '021000022', account_number: '123456789012', verify_phone: '615 555 0100' };
for (const [k, v] of Object.entries(fill)) await page.fill(`#w-${k}`, v);
await page.click('#wire-save');
await page.waitForFunction(() => /routing number/.test(document.getElementById('wire-msg').textContent));
check(true, 'a mistyped routing number is refused');
await page.fill('#w-routing_number', '021000021');
await page.click('#wire-save');
await page.waitForFunction(() => /Ready/.test(document.getElementById('wire-state').textContent));
check(await page.locator('#w-account_number').inputValue() === '' && /ending 9012/.test(await page.locator('#w-account_number').getAttribute('placeholder')),
  'saved; the account number is not shown back');
await page.locator('#wire-card').screenshot({ path: `${out}/wire-card.png` });

// The director confirms (as the Teams card would).
const r = await page.evaluate(async (t) => (await fetch('/api/org/enrollment/confirm', { method: 'POST', headers: { Authorization: `Bearer ${t}` } })).status, cfg.token);
check(r === 200, 'director confirms', String(r));

await page.reload({ waitUntil: 'networkidle' });
await page.fill('#key', cfg.key);
await page.click('#enter');
await page.waitForSelector(`[data-crm-open="${cfg.org}"]`);
await page.click(`[data-crm-open="${cfg.org}"]`);
await page.waitForSelector(`#crm-detail-${cfg.org} [data-pdf]`, { timeout: 10000 });
const d = await page.locator(`#crm-detail-${cfg.org}`).innerText();
check(/OFD-\d{4}-0001/.test(d) && /dana@riverside\.example/.test(d) && /Sent, waiting/.test(d), 'invoice kept under the program');
const [dl] = await Promise.all([page.waitForEvent('download'), page.click(`#crm-detail-${cfg.org} [data-pdf]`)]);
const pdf = readFileSync(await dl.path());
check(pdf.subarray(0, 4).toString() === '%PDF' && /OFD-\d{4}-0001\.pdf$/.test(dl.suggestedFilename()), 'PDF downloads', dl.suggestedFilename());
await page.locator(`#crm-detail-${cfg.org}`).screenshot({ path: `${out}/crm-invoice.png` });

check(errs.length === 0, 'no script errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
