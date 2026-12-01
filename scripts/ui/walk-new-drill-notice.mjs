// A coach puts a new drill on a team's list; the athlete's home screen says so, marks the drill, and stops saying so
// once the athlete has opened it or pressed "Got it".
// Run against a scratch server with POST /__athlete/{org}/{team}/{name}/{age} (cs_server.py):
//   node walk-new-drill-notice.mjs <base> <out-dir>
import { chromium, devices } from 'playwright';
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
const kid = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/14`, null, {})).json;
const now = (await j(`/api/coach/teams/${red}/drills`, dt)).json.selected;

const b = await chromium.launch();
const errs = [];
const ctx = await b.newContext({ ...devices['iPhone 13'] });
const phone = await ctx.newPage();
phone.on('pageerror', (e) => errs.push(e.message));
await phone.addInitScript(() => { try { localStorage.setItem('offdays.awizard', 'done'); } catch (e) {} });
const home = async () => {
  await phone.goto(`${base}/app/index.html?code=${kid.token}`, { waitUntil: 'networkidle' });
  await phone.waitForURL(/capture\.html/, { timeout: 15000 });
  await phone.waitForSelector('#drill-list button', { timeout: 15000 });
  await phone.locator('#awizard-skip, #awizard-close').first().click({ timeout: 1500 }).catch(() => {});
  await phone.waitForTimeout(600);
};

await home();
check(!(await phone.locator('#new-drills-card').isVisible()), 'nothing new: no card');
check((await phone.locator('[data-new-drill]').count()) === 0, 'and no drill is marked');

// ---------------------------------------------------------------- the coach adds two drills
const put = await j(`/api/coach/teams/${red}/drills`, dt, { drill_keys: [...now, 'gen_wall_sit', 'gen_lunge'] }, 'PUT');
check(put.json.athletes_notified === 1, 'the coach is told one athlete was notified', JSON.stringify(put.json.athletes_notified));

await home();
await phone.waitForSelector('#new-drills-card:not(.hidden)', { timeout: 15000 });
const card = (await phone.locator('#new-drills-card').innerText()).replace(/\s+/g, ' ');
check(/New from your coach/.test(card) && /2 new drills from Matt Kallberg/.test(card), 'the home screen says what is new and who from', card.slice(0, 120));
check(/Wall Sit/.test(card) && /Lunge/.test(card), 'and names both drills');
check((await phone.locator('#bell-dot').innerText()).trim() === '1' && await phone.locator('#bell-dot').isVisible(), 'the alerts count shows 1');
check((await phone.locator('#drill-list [data-new-drill]').count()) === 2, 'both drills are marked New in the list');
const top = await phone.locator('#new-drills-card').boundingBox();
const list = await phone.locator('#drill-card').boundingBox();
check(top && list && top.y < list.y, 'the card sits above the drill list');
await phone.screenshot({ path: `${out}/1-new-drills.png` });

// ---------------------------------------------------------------- opening one is seeing it
await phone.click('#new-drills-list button[data-new-key="gen_wall_sit"]');
await phone.waitForFunction(() => document.getElementById('view-home').classList.contains('hidden') || getComputedStyle(document.getElementById('view-home')).display === 'none', null, { timeout: 15000 });
check(true, 'tapping a new drill opens it');
let feed = (await j('/api/notifications', kid.token)).json;
check(feed.unread === 1, 'one of two opened: still unread', String(feed.unread));

await home();
check(await phone.locator('#new-drills-card').isVisible(), 'the card is still there for the other drill');
await phone.click('#new-drills-seen');
await phone.waitForSelector('#new-drills-card', { state: 'hidden', timeout: 15000 });
check((await phone.locator('#drill-list [data-new-drill]').count()) === 0, '"Got it" clears the card and the marks');
feed = (await j('/api/notifications', kid.token)).json;
check(feed.unread === 0, 'and the notification is read');
await phone.screenshot({ path: `${out}/2-after-got-it.png` });

// ---------------------------------------------------------------- one drill, opened from the list itself
await j(`/api/coach/teams/${red}/drills`, dt, { drill_keys: [...now, 'gen_wall_sit', 'gen_lunge', 'gen_dead_bug'] }, 'PUT');
await home();
await phone.waitForSelector('#new-drills-card:not(.hidden)');
check(/New drill from Matt Kallberg: Dead Bug/.test(await phone.locator('#new-drills-card').innerText()), 'a single drill is named in the heading line');
await phone.locator('#drill-list button', { has: phone.locator('[data-new-drill]') }).click();
await phone.waitForTimeout(1200);
feed = (await j('/api/notifications', kid.token)).json;
check(feed.unread === 0, 'opening it from the list marks it seen');

check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
