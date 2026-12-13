// No video from a player: the dashboard, the parent page and the training screen load clean and offer nothing to send.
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
const token = made.director && made.director.token;
check(!!token, 'a program was made');
check([404, 405].includes((await j('/api/clips', token, { data: 'AAAA' })).status), 'sending a clip is refused');
check([404, 405].includes((await j('/api/coach/clips-shared', token)).status), 'there is no list of clips from players');
const film = await j('/api/coach/clips', token, { video: 'https://youtu.be/dQw4w9WgXcQ', title: 'Sliding early', start_s: 10, end_s: 70 });
check(film.status === 201, 'a coach can still add a YouTube link', String(film.status));

const b = await chromium.launch();
for (const [name, path, size] of [['coach', '/app/coach.html', { width: 1280, height: 900 }],
  ['parent', '/app/parent.html', { width: 402, height: 874 }], ['capture', '/app/capture.html', { width: 402, height: 874 }],
  ['privacy', '/app/privacy.html', { width: 402, height: 874 }], ['support', '/app/support.html', { width: 402, height: 874 }]]) {
  const page = await (await b.newContext({ viewport: size })).newPage();
  const errs = [];
  const calls = [];
  page.on('pageerror', (e) => errs.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && /SyntaxError|ReferenceError|TypeError/.test(m.text())) errs.push(m.text()); });
  page.on('request', (r) => { if (/clips-shared|\/api\/clips|athletes\/\d+\/clips/.test(r.url())) calls.push(r.url()); });
  await page.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); } catch (e) {} }, token);
  await page.goto(base + path, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);
  if (name === 'coach' && await page.locator('#wizard-skip').isVisible().catch(() => false)) { await page.click('#wizard-skip'); await page.waitForTimeout(800); }
  check(errs.length === 0, `${name}: no script errors`, errs.join(' | ').slice(0, 300));
  check(calls.length === 0, `${name}: asks for no clips from players`, calls.join(' '));
  const text = await page.locator('body').innerText();
  check(!/Clips sent to you|Clips they have sent|Send this one to my coach|One exception|clip sharing/i.test(text), `${name}: says nothing about sending a clip`);
  if (name === 'coach') {
    check(await page.locator('#tabbar').count() === 1 && /Your program/.test(text), 'coach: the dashboard drew');
    check(await page.locator('#clip-list').count() === 1, 'coach: the film card is still there');
  }
  if (name === 'privacy') check(/There is no way in the app for an athlete to send video to a coach/.test(text), 'privacy: says so');
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: name === 'privacy' || name === 'support' });
  await page.close();
}
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
