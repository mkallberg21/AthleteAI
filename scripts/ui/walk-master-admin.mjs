// A 0FFDAYS master admin signs in with their own key, sees every program, opens one to look, cannot change it, and
// the visit is written down. Run against a scratch server (sign-up verification off) with a master admin made by
// scripts/master_admin.py:
//   node walk-master-admin.mjs <base> <out-dir> <master key>
import { chromium, devices } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base, out, KEY] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const j = async (path, token, body) => {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch(base + path, { method: body ? 'POST' : 'GET', headers, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const CSV = 'Last Name,First Name,Birth Year,Parent Name,Parent Email,Parent Phone\nPierce,Jordan,2012,Dana Pierce,dana@example.com,615 555 0100\n';
const clubs = {};
for (const name of ['Nashville Dogs', 'Other Club']) {
  const made = (await j('/api/orgs', null, { name, sport: 'lacrosse', accept_terms: true, director_name: `${name} Director` })).json;
  const team = (await j('/api/teams', made.director.token, { name: '2031 Red' })).json.id;
  await j('/api/coach/roster/import', made.director.token, { content: CSV, team_id: team });
  clubs[name] = made;
}

const b = await chromium.launch();
const errs = [];
const ctx = await b.newContext({ ...devices['Desktop Chrome'], viewport: { width: 1280, height: 900 } });
const page = await ctx.newPage();
page.on('pageerror', (e) => errs.push('master: ' + e.message));

// This browser is also signed in as an ordinary director of another program. Looking must not disturb that.
const OWN = clubs['Other Club'].director.token;
await page.goto(`${base}/app/admin.html`, { waitUntil: 'networkidle' });
await page.evaluate((t) => localStorage.setItem('offdays.token', t), OWN);

// ---------------------------------------------------------------- the door
await page.fill('#key', clubs['Nashville Dogs'].director.token);
await page.click('#enter');
await page.waitForSelector('#door-err:not(.hidden)');
check(/not the key/i.test(await page.locator('#door-err').innerText()), "a director's own sign-in does not open the master page");
await page.fill('#key', KEY);
await page.click('#enter');
await page.waitForSelector('#app:not(.hidden)');
await page.waitForFunction(() => document.getElementById('who').textContent.length > 0);
check((await page.locator('#who').innerText()) === 'Matt Kallberg', 'the page says who is signed in');
const names = await page.locator('#programs h3').allInnerTexts();
check(names.includes('Nashville Dogs') && names.includes('Other Club'), 'every program is listed', names.join(', '));
await page.screenshot({ path: `${out}/1-master-page.png`, fullPage: true });

// ---------------------------------------------------------------- open one to look
const dogs = clubs['Nashville Dogs'].org_id;
const [tab] = await Promise.all([ctx.waitForEvent('page'), page.click(`[data-open="${dogs}"]`)]);
tab.on('pageerror', (e) => errs.push('dashboard: ' + e.message));
tab.on('dialog', (d) => d.accept());
await tab.waitForURL(/coach\.html/, { timeout: 15000 });
await tab.waitForSelector('#master-banner', { state: 'visible', timeout: 15000 });
const banner = await tab.locator('#master-banner-text').innerText();
check(/Matt Kallberg is looking at Nashville Dogs/.test(banner) && /changes anything/.test(banner), 'the dashboard carries the banner', banner);
check(!/master=/.test(tab.url()), 'the pass is not left in the address bar', tab.url());
check((await tab.evaluate(() => localStorage.getItem('offdays.token'))) === OWN, "the browser's own sign-in is untouched");
await tab.locator('#wizard-skip').click({ timeout: 2000 }).catch(() => {});
await tab.click('[data-tab="families"]');
await tab.evaluate(() => document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen()));
await tab.waitForFunction(() => /Jordan/.test(document.getElementById('families').innerText), null, { timeout: 15000 });
check(true, 'the roster of the program that was opened is shown');
await tab.screenshot({ path: `${out}/2-looking.png` });

// pressing something that would change the program is refused, in words
await tab.waitForSelector('#team-link-make', { state: 'visible' });
await tab.click('#team-link-make');
await tab.waitForFunction(() => document.getElementById('team-link-status').textContent.length > 0);
const refused = await tab.locator('#team-link-status').innerText();
check(/nothing can be changed from here/.test(refused), 'a change is refused and says why', refused);
const still = await j('/api/coach/team-link', clubs['Nashville Dogs'].director.token);
check(still.json.on === false, 'and really did not happen');
await tab.locator('#team-link-box').screenshot({ path: `${out}/3-refused.png` });

// a reload keeps the view (same tab), and Leave ends it
await tab.reload({ waitUntil: 'networkidle' });
await tab.waitForSelector('#master-banner', { state: 'visible' });
check(true, 'the view survives a reload in the same tab');
await tab.click('#master-leave');
await tab.waitForURL(/admin\.html/, { timeout: 15000 });
check((await tab.evaluate(() => sessionStorage.getItem('offdays.master'))) === null, 'Leave drops the pass');
check((await tab.evaluate(() => localStorage.getItem('offdays.token'))) === OWN, 'and the own sign-in is still there');

// ---------------------------------------------------------------- it was written down
await page.reload({ waitUntil: 'networkidle' });
await page.fill('#key', KEY);
await page.click('#enter');
await page.waitForFunction(() => /opened/.test(document.getElementById('log').innerText), null, { timeout: 15000 });
const log = (await page.locator('#log').innerText()).replace(/\s+/g, ' ');
check(/Matt Kallberg opened Nashville Dogs/.test(log), 'the log shows the opening', log.slice(0, 160));
check(/was refused a change in Nashville Dogs/.test(log) && /POST \/api\/coach\/team-link\/new/.test(log), 'and the refused change');
await page.locator('#log').scrollIntoViewIfNeeded();
await page.screenshot({ path: `${out}/4-log.png` });

// an ordinary director's dashboard has no banner
const plain = await (await b.newContext({ ...devices['Desktop Chrome'] })).newPage();
await plain.goto(`${base}/app/index.html?code=${OWN}`, { waitUntil: 'networkidle' });
await plain.waitForURL(/coach\.html/, { timeout: 15000 });
await plain.waitForFunction(() => document.getElementById('whoami').textContent.length > 0);
check(!(await plain.locator('#master-banner').isVisible()), 'a real director sees no banner');

check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
