// An athlete who did 30 reps yesterday opens the drill: "31 more to beat yesterday" sits under the rep count,
// and a result that beat it says so.
//   node walk-beat-last.mjs <base> <out-dir>
//   (scratch server with POST /__athlete/{org}/{team}/{name}/{age} and POST /__counted/{athlete}/{drill}/{reps}/{days_ago})
import { chromium, devices } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const j = async (path, token, body) => {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch(base + path, { method: body ? 'POST' : 'GET', headers, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};

const made = (await j('/api/orgs', null, { name: 'Nashville Dogs', sport: 'lacrosse', accept_terms: true, director_name: 'Matt Kallberg' })).json;
const red = (await j('/api/teams', made.director.token, { name: '2031 Red' })).json.id;
const kid = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/13`, null, {})).json;
const DRILL = 'lax_wall_ball_strong';
await j(`/__counted/${kid.id}/${DRILL}/30/1`, null, {});
const ask = (await j(`/api/drills/${DRILL}/last-time`, kid.token)).json;
check(ask.show === true && ask.to_beat === 31 && ask.when === 'yesterday', 'the server says 31 more would beat yesterday', JSON.stringify(ask));

const b = await chromium.launch({ args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
const ctx = await b.newContext({ ...devices['iPhone 13'], permissions: ['camera', 'microphone'] });
const page = await ctx.newPage();
const errs = [];
page.on('pageerror', (e) => errs.push(e.message));
await page.addInitScript(() => { try { localStorage.setItem('offdays.awizard', 'done'); } catch (e) {} });
await page.goto(`${base}/app/index.html?code=${kid.token}`, { waitUntil: 'networkidle' });
await page.waitForSelector('#drill-list button', { timeout: 20000 });
const name = (await j(`/api/drills/${DRILL}`, null)).json.name;
await page.locator('#drill-list button', { hasText: name }).first().click();
await page.waitForFunction(() => !document.getElementById('beat-line').classList.contains('hidden'), null, { timeout: 15000 });
const line = await page.locator('#beat-line').innerText();
check(line === '31 more to beat yesterday', 'the training screen says it under the rep count', line);
check(await page.locator('#beat-line').isVisible(), 'and it can be seen');
await page.locator('#reps').scrollIntoViewIfNeeded();
await page.evaluate(() => window.scrollTo(0, 0));
await page.screenshot({ path: `${out}/1-training.png` });
const rc = await page.locator('#reps').boundingBox(); const bl = await page.locator('#beat-line').boundingBox();
check(bl && rc && bl.y >= rc.y + rc.height - 4 && bl.y < rc.y + rc.height + 60, 'it sits just under the count', JSON.stringify({ rc, bl }));

// The count passing it, as the page draws it.
const drawn = await page.evaluate(() => {
  const line = document.getElementById('beat-line');
  return { cls: line.className, text: line.textContent };
});
check(/31 more/.test(drawn.text), 'before any rep it is the full number');

// A drill with nothing to beat shows nothing.
await page.click('#back');
await page.locator('#drill-list button').filter({ hasNotText: name }).first().click();
await page.waitForTimeout(2500);
check(!(await page.locator('#beat-line').isVisible()), 'a drill with no last time shows nothing');
check(errs.length === 0, 'no script errors', errs.join(' ; '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good'); process.exit(bad ? 1 : 0);
