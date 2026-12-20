// A director adds a film clip for one player through the form; that player sees "Picked for you", a teammate does not.
//   node walk-clip-for.mjs <base> <out-dir>     (scratch server with POST /__athlete/{org}/{team}/{name}/{age})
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
const kids = [];
for (const name of ['Ryder Cole', 'Avery Stone', 'Blake Rivers']) {
  kids.push((await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent(name)}/13`, null, {})).json);
}

const b = await chromium.launch();
const errs = [];
const cctx = await b.newContext({ viewport: { width: 1280, height: 950 } });
const coach = await cctx.newPage();
coach.on('pageerror', (e) => errs.push('coach: ' + e.message));
await coach.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await coach.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await coach.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await coach.evaluate(() => {
  document.querySelectorAll('.tab-off').forEach((c) => c.classList.remove('tab-off'));
  document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen());
  document.querySelector('#film-card details').open = true;
});
await coach.waitForFunction(() => document.querySelectorAll('#clip-for option').length >= 5, null, { timeout: 15000 });
const options = await coach.locator('#clip-for option').allInnerTexts();
check(options[0] === 'Everyone in the program' && options.includes('2031 Red') && options.includes('Ryder Cole'),
  'the form asks who the clip is for: everyone, a team or a player', options.join(' | '));
await coach.fill('#clip-url', 'https://youtu.be/dQw4w9WgXcQ');
await coach.fill('#clip-title', 'Sliding early off the crease');
await coach.fill('#clip-focus', 'The crease defender moves before the dodge commits');
await coach.fill('#clip-end', '60');
await coach.selectOption('#clip-for', { label: 'Ryder Cole' });
const note = await coach.locator('#clip-for-note').innerText();
check(/Only this player sees it/.test(note) && /parents get the same words/.test(note), 'choosing a player says what will happen', note);
await coach.locator('#film-card details').scrollIntoViewIfNeeded();
await coach.locator('#film-card').screenshot({ path: `${out}/1-coach-form.png` });
await coach.click('#clip-save');
await coach.waitForFunction(() => /Added\./.test(document.getElementById('clip-status').innerText), null, { timeout: 15000 });
const status = await coach.locator('#clip-status').innerText();
check(/For Ryder Cole\. 1 player was told\./.test(status), 'the coach is told who it went to', status);
const list = (await coach.locator('#clip-list').innerText()).replace(/\s+/g, ' ');
check(/Sliding early off the crease For Ryder Cole/.test(list), 'the list says who it is for', list.slice(0, 120));
check((await coach.inputValue('#clip-for')).startsWith('athlete:'), 'the choice is kept for the next clip');
await coach.locator('#clip-list').screenshot({ path: `${out}/2-coach-list.png` });

const phone = async (kid) => {
  const ctx = await b.newContext({ ...devices['iPhone 13'] });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errs.push('athlete: ' + e.message));
  await page.addInitScript(() => { try { localStorage.setItem('offdays.awizard', 'done'); } catch (e) {} });
  await page.goto(`${base}/app/index.html?code=${kid.token}`, { waitUntil: 'networkidle' });
  await page.waitForSelector('#film-card:not(.hidden)', { timeout: 20000 });
  return page;
};
const ryder = await phone(kids[0]);
const film = (await ryder.locator('#film-list').innerText()).replace(/\s+/g, ' ');
check(/^Sliding early off the crease ?Picked for you/.test(film), 'the player sees it first, marked "Picked for you"', film.slice(0, 120));
await ryder.locator('#film-card').scrollIntoViewIfNeeded();
await ryder.screenshot({ path: `${out}/3-athlete-film.png` });
const feed = (await j('/api/notifications', kids[0].token)).json;
const said = JSON.stringify(feed);
check(/Matt Kallberg picked a film clip for you/.test(said) && /What to watch for: The crease defender moves before the dodge commits\./.test(said),
  'and has a message from the coach saying so');
const avery = await phone(kids[1]);
check(!/Sliding early off the crease/.test(await avery.locator('#film-list').innerText()), 'a teammate is not shown it');
check(errs.length === 0, 'no script errors', errs.join(' ; '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good'); process.exit(bad ? 1 : 0);
