// Game of the week on the dashboard: off by default, a director turns it on, the pick shows, Skip stops it.
//   node walk-game-watch.mjs <base> <out-dir>      (scratch server with POST /__gw_seed, which makes a game and a pick)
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

const made = (await j('/api/orgs', null, { name: 'Riverside Lacrosse', sport: 'lacrosse', accept_terms: true, director_name: 'Jordan Hale' })).json;
const token = made.director.token;
await j('/api/teams', token, { name: '2031 Red' });
await j('/api/teams', token, { name: '2031 Blue' });

const b = await chromium.launch();
const page = await (await b.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
const errs = [];
page.on('pageerror', (e) => errs.push(e.message));
await page.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.tab.v2', 'settings'); } catch (e) {} }, token);
const openSettings = async () => {
  await page.waitForTimeout(1500);
  if (await page.locator('#wizard-skip').isVisible().catch(() => false)) { await page.click('#wizard-skip'); await page.waitForTimeout(600); }
  await page.click('#tabbar [data-tab="settings"]');
  await page.waitForTimeout(400);
};
await page.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await page.waitForSelector('#game-watch-card', { state: 'attached' });
await openSettings();
const card = page.locator('#game-watch-card');
if (!(await card.evaluate((c) => c.classList.contains('open')))) await card.locator('h2').first().click();
await page.waitForSelector('#gw-program-value', { state: 'visible', timeout: 15000 });
check(await page.locator('#gw-program-value').inputValue() === 'off', 'it starts off');
check(await page.locator('[data-gw-team]').count() === 2, 'both teams are listed');
check(!(await page.locator('#gw-teams').innerText()).includes('Going out'), 'and nothing is going out');

await page.locator('#gw-program-value').selectOption('m');
await page.waitForFunction(() => /On for the program/.test(document.getElementById('gw-status').textContent));
check(await page.locator('#gw-status').isVisible(), 'saving says so where it can be seen', await page.locator('#gw-status').innerText());
check((await page.locator('#gw-teams').innerText()).includes('No game picked yet'), 'with no pick yet it says when one is made');

const seeded = (await j('/__gw_seed', null, {})).json;
check(Array.isArray(seeded.picked) && seeded.picked.length === 1, 'a pick is made two days before the game', JSON.stringify(seeded));
await page.reload({ waitUntil: 'networkidle' });
await openSettings();
if (!(await card.evaluate((c) => c.classList.contains('open')))) await card.locator('h2').first().click();
await page.waitForSelector('[data-gw-skip]', { state: 'visible', timeout: 15000 });
const text = await page.locator('#gw-teams').innerText();
check(/Game of the week: Canada at United States/.test(text) && /ESPN2, which comes with most cable/.test(text) && /From Riverside Lacrosse/.test(text),
  'the dashboard shows the words that will go out');
check(await page.locator('[data-gw-skip]').count() === 2, 'each team has its own Skip');
await card.scrollIntoViewIfNeeded();
await page.screenshot({ path: `${out}/1-game-of-the-week.png`, fullPage: false });

await page.locator('[data-gw-skip]').first().click();
await page.waitForFunction(() => /Skipped\./.test(document.getElementById('gw-status').textContent));
check(await page.locator('[data-gw-skip]').count() === 1 && /Skipped: Game of the week/.test(await page.locator('#gw-teams').innerText()),
  'Skip stops it for that team only');

await page.locator('[data-gw-team]').nth(1).selectOption('off');
await page.waitForFunction(() => document.getElementById('gw-status').textContent === 'Saved.');
check(await page.locator('[data-gw-skip]').count() === 0, 'a team switched off is sent nothing');
check(errs.length === 0, 'no script errors', errs.join(' ; '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good'); process.exit(bad ? 1 : 0);
