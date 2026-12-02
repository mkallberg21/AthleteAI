// Families tab: add a parent, then another, for an athlete whose first parent has not signed up.
// Scratch server with POST /__athlete/{org}/{team}/{name}/{age} (cs_server.py):
//   node walk-second-parent.mjs <base> <out-dir>
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const j = async (path, token, body, method) => {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch(base + path, { method: method || (body ? 'POST' : 'GET'), headers, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};

const made = (await j('/api/orgs', null, { name: 'Nashville Dogs', sport: 'lacrosse', accept_terms: true, director_name: 'Matt Kallberg' })).json;
const dt = made.director.token;
const red = (await j('/api/teams', dt, { name: '2031 Red' })).json.id;
const kid = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/12`, null, {})).json;
const first = await j('/api/coach/families/parent', dt, { athlete_id: kid.id, email: 'dana@example.com', name: 'Dana Cole' });
check(first.status === 201, 'set up: the first parent is on file and invited', String(first.status));

const b = await chromium.launch();
const errs = [];
const page = await (await b.newContext({ viewport: { width: 1280, height: 950 } })).newPage();
page.on('pageerror', (e) => errs.push(e.message));
page.on('dialog', (d) => d.accept());
await page.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await page.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await page.waitForSelector('#families .family-row', { state: 'attached', timeout: 20000 });
await page.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await page.click('[data-tab="families"]');
await page.evaluate(() => document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen()));

const rowSel = '#families .family-row';
check(/dana@example\.com/.test(await page.locator(rowSel).first().innerText()), 'the row shows the first parent');
check(!(await page.locator('#fam-add-box').isVisible()), 'the form is closed to begin with');
await page.locator('button[data-add-parent]').first().click();
await page.waitForSelector('#fam-add-box:not(.hidden)');
check(/Add another parent for Ryder Cole/.test(await page.locator('#fam-add-title').innerText()), 'the form says whose parent it is');

await page.fill('#fam-add-email', 'not an address');
await page.click('#fam-add-send');
await page.waitForSelector('#fam-add-err:not(.hidden)');
check(/email address/i.test(await page.locator('#fam-add-err').innerText()), 'a bad address is refused in words', await page.locator('#fam-add-err').innerText());

await page.fill('#fam-add-name', 'Pat Cole');
await page.fill('#fam-add-email', 'pat@example.com');
await page.screenshot({ path: `${out}/1-add-form.png` });
await page.click('#fam-add-send');
await page.waitForSelector('#fam-add-box', { state: 'hidden', timeout: 15000 });
await page.waitForFunction(() => /pat@example\.com/.test(document.getElementById('families').innerText), null, { timeout: 15000 });
const text = (await page.locator(rowSel).first().innerText()).replace(/\s+/g, ' ');
check(/dana@example\.com/.test(text) && /Pat Cole/.test(text) && /pat@example\.com/.test(text), 'both parents are on the row', text.slice(0, 200));
check(/New invite ready|Sent to pat@example\.com/.test(text), 'the row says what happened with the invite', text.slice(0, 200));
await page.locator(rowSel).first().screenshot({ path: `${out}/2-two-parents.png` });

const fam = (await j('/api/coach/families', dt)).json.athletes[0];
check(fam.parents.length === 2 && fam.parent_email === 'dana@example.com', 'the server has both, first one first');
await page.reload({ waitUntil: 'networkidle' });
await page.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await page.click('[data-tab="families"]');
await page.evaluate(() => document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen()));
await page.waitForSelector('button[data-nudge-email="pat@example.com"]', { state: 'attached', timeout: 15000 });
check(true, 'the second parent has a Resend of their own');

check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
