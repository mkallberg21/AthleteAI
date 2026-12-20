// A clip sent to one team shows under "From other coaches" with one button that sends it to another team.
//   node walk-clip-share.mjs <base> <out-dir>     (scratch server with POST /__athlete/{org}/{team}/{name}/{age})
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
const dt = made.director.token;
const red = (await j('/api/teams', dt, { name: '2031 Red' })).json.id;
const blue = (await j('/api/teams', dt, { name: '2031 Blue' })).json.id;
const ryder = (await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent('Ryder Cole')}/13`, null, {})).json;
const blake = (await j(`/__athlete/${made.org_id}/${blue}/${encodeURIComponent('Blake Stone')}/13`, null, {})).json;
const sent = await j('/api/coach/clips', dt, { video: 'https://youtu.be/dQw4w9WgXcQ', title: 'Sliding early off the crease',
  focus: 'The crease defender moves before the dodge commits', end_s: 60, for_team_id: red });
check(sent.status === 201, 'a clip is sent to 2031 Red', String(sent.status));

const b = await chromium.launch();
const errs = [];
const coach = await (await b.newContext({ viewport: { width: 1280, height: 950 } })).newPage();
coach.on('pageerror', (e) => errs.push('coach: ' + e.message));
await coach.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await coach.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await coach.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await coach.evaluate(() => {
  document.querySelectorAll('.tab-off').forEach((c) => c.classList.remove('tab-off'));
  document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen());
});
await coach.waitForSelector('#clip-shared-wrap:not(.hidden)', { timeout: 15000 });
const row = (await coach.locator('#clip-shared').innerText()).replace(/\s+/g, ' ');
check(/Sliding early off the crease/.test(row) && /sent this to 2031 Red/.test(row) && /Watch it/.test(row)
  && /What to watch for: The crease defender moves/.test(row), 'it is listed under "From other coaches" with who it went to', row.slice(0, 200));
const buttons = await coach.locator('#clip-shared [data-send-clip]').allInnerTexts();
check(buttons.length === 1 && buttons[0] === 'Send to 2031 Blue', 'with one button for the team that does not have it', buttons.join(' | '));
await coach.locator('#clip-shared-wrap').scrollIntoViewIfNeeded();
await coach.locator('#clip-shared-wrap').screenshot({ path: `${out}/1-from-other-coaches.png` });
await coach.click('#clip-shared [data-send-clip]');
await coach.waitForFunction(() => /Sent to 2031 Blue/.test(document.getElementById('clip-shared-status').innerText), null, { timeout: 15000 });
const status = await coach.locator('#clip-shared-status').innerText();
check(/Sent to 2031 Blue\. 1 player was told\./.test(status), 'one press sends it and says who was told', status);
check(await coach.locator('#clip-shared-status').isVisible(), 'and the coach can see that');
check(await coach.locator('#clip-shared [data-send-clip]').count() === 0, 'and the button is gone: every team has it');
const list = (await coach.locator('#clip-list').innerText()).replace(/\s+/g, ' ');
check(/For 2031 Blue/.test(list) && /For 2031 Red/.test(list), 'both teams\' clips are on the list', list.slice(0, 160));
await coach.locator('#film-card').screenshot({ path: `${out}/2-after-sending.png` });

const phone = async (kid) => {
  const page = await (await b.newContext({ ...devices['iPhone 13'] })).newPage();
  page.on('pageerror', (e) => errs.push('athlete: ' + e.message));
  await page.addInitScript(() => { try { localStorage.setItem('offdays.awizard', 'done'); } catch (e) {} });
  await page.goto(`${base}/app/index.html?code=${kid.token}`, { waitUntil: 'networkidle' });
  await page.waitForSelector('#film-card:not(.hidden)', { timeout: 20000 });
  return (await page.locator('#film-list').innerText()).replace(/\s+/g, ' ');
};
check(/^Sliding early off the crease ?For your team/.test(await phone(blake)), 'a 2031 Blue player now has it, marked "For your team"');
check(/^Sliding early off the crease ?For your team/.test(await phone(ryder)), 'and the 2031 Red player still does');
check(errs.length === 0, 'no script errors', errs.join(' ; '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good'); process.exit(bad ? 1 : 0);
