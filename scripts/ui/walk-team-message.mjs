// A director messages every team from the dashboard; the athlete sees it; the weekly report card lists the teams.
// Scratch server with POST /__athlete/{org}/{team}/{name}/{age} (cs_server.py):
//   node walk-team-message.mjs <base> <out-dir>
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
const blue = (await j('/api/teams', dt, { name: '2031 Blue' })).json.id;
const ryder = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/14`, null, {})).json;
const far = (await j(`/__athlete/${made.org_id}/${blue}/${encodeURIComponent('Far Away')}/14`, null, {})).json;

const b = await chromium.launch();
const errs = [];
const page = await (await b.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
page.on('pageerror', (e) => errs.push(e.message));
await page.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await page.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await page.waitForFunction(() => document.querySelectorAll('#b-team option').length >= 3, null, { timeout: 20000 });

const opts = await page.locator('#b-team option').allInnerTexts();
check(opts.length === 3 && /Every team \(2\)/.test(opts[2]), 'the team box offers each team, then every team last', JSON.stringify(opts));
check((await page.locator('#b-team').inputValue()) !== 'all', 'every team is not the default');
check(/Each parent gets the same words/.test(await page.locator('#b-about').innerText()), 'the card says parents get the same words');

await page.evaluate(() => { document.getElementById('b-team').closest('.card').scrollIntoView(); });
await page.selectOption('#b-team', 'all');
await page.fill('#b-title', 'Practice moved to 6');
await page.fill('#b-body', 'Turf field. Bring both sticks.');
const card = page.locator('.card', { has: page.locator('#b-send') });
if (!(await page.locator('#b-send').isVisible())) {
  // the card lives on another tab of the dashboard
  await page.evaluate(() => { let el = document.getElementById('b-send'); while (el && el !== document.body) { el.classList.remove('hidden'); el.style.display = ''; el = el.parentElement; } });
}
await page.locator('#b-send').click();
await page.waitForSelector('#b-note:not(.hidden)', { timeout: 15000 });
const note = await page.locator('#b-note').innerText();
check(/Sent to 2 athletes on 2 teams\./.test(note), 'the sender is told who it reached', note);
check(/No parent has signed up yet/.test(note), 'and that there was no parent to copy yet');
await card.screenshot({ path: `${out}/1-message-card.png` }).catch(() => {});

for (const [kid, name] of [[ryder, 'Ryder'], [far, 'Far']]) {
  const feed = (await j('/api/notifications', kid.token)).json.notifications.filter((n) => n.kind === 'coach_message');
  check(feed.length === 1 && feed[0].title === 'Practice moved to 6' && feed[0].body === 'Turf field. Bring both sticks.', `${name} got it, word for word`);
}

const d = (await j('/api/coach/digest', dt)).json;
check(d.teams.length === 2 && d.families.athletes === 2, 'the weekly report lists both teams', JSON.stringify(d.teams.map((t) => t.team_name)));
await page.reload({ waitUntil: 'networkidle' });
await page.waitForFunction(() => document.querySelectorAll('#digest-teams tr').length === 3, null, { timeout: 20000 });
check(/2031 Blue/.test(await page.locator('#digest-teams').innerText()), 'and the dashboard card shows the team table');
check(/Every Monday morning it is emailed to the director, the admins and each coach/.test(await page.locator('#digest-card').innerText()), 'the card says who is emailed and when');
const html = await (await fetch(`${base}/api/coach/digest/preview`, { headers: { Authorization: 'Bearer ' + dt } })).text();
check(/Team by team/.test(html) && /2031 Red/.test(html), 'the email preview has the team table');

check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
