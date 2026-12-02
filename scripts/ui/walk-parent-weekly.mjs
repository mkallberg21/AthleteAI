// A director opens a player's card and looks at the weekly email that player's parents get.
//   node walk-parent-weekly.mjs <base> <out-dir>     (scratch server with POST /__athlete/{org}/{team}/{name}/{age})
import { chromium } from 'playwright';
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
const dt = made.director.token;
const red = (await j('/api/teams', dt, { name: '2031 Red' })).json.id;
const kid = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/12`, null, {})).json;

const api = await j(`/api/coach/athletes/${kid.id}/parent-week`, dt);
check(api.status === 200 && /Ryder's week in 0FFDAYS/.test(api.json.subject || ''), 'the server hands staff the parent email', String(api.status));

const b = await chromium.launch();
const errs = [];
const ctx = await b.newContext({ viewport: { width: 1280, height: 950 } });
const page = await ctx.newPage();
page.on('pageerror', (e) => errs.push(e.message));
await page.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await page.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await page.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
// The card opens from any player's name on the dashboard; a name is put on the page so the walk does not depend on which tab lists it.
await page.evaluate((id) => { const a = document.createElement('a'); a.href = '#'; a.dataset.openAthlete = id; a.textContent = 'open'; document.body.appendChild(a); a.click(); }, kid.id);
await page.waitForSelector('[data-dd-parent-week]', { timeout: 15000 });
await page.screenshot({ path: `${out}/1-player-card.png` });
const [tab] = await Promise.all([ctx.waitForEvent('page'), page.click('[data-dd-parent-week]')]);
await tab.waitForFunction(() => /How to read these numbers/.test(document.body ? document.body.innerText : ''), null, { timeout: 15000 });
const text = (await tab.locator('body').innerText()).replace(/\s+/g, ' ');
check(/Ryder Cole/.test(text) && /No training was recorded for Ryder this week/.test(text), 'the new tab is the email, about this player', text.slice(0, 160));
check(/Getting started/i.test(text) && /has not done a first session/.test(text), 'a player who has not started is told how to');
check(!/quarter/i.test(text), 'no comparison for a week with no training');
await tab.screenshot({ path: `${out}/2-email.png`, fullPage: true });
check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
