// A coach saves a reward for the weekly team goal; an athlete opens the app and sees Rookie Week, this week's
// challenge and the team goal with that reward, none of which anybody set up.
//   node walk-challenges.mjs <base> <out-dir>     (scratch server with POST /__athlete/{org}/{team}/{name}/{age})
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
for (const name of ['Ryder Cole', 'Avery Stone', 'Blake Rivers', 'Casey Flint', 'Devon Marsh']) {
  kids.push((await j(`/__athlete/${made.org_id}/${red}/${encodeURIComponent(name)}/12`, null, {})).json);
}

const b = await chromium.launch();
const errs = [];

// ---- the coach
const cctx = await b.newContext({ viewport: { width: 1280, height: 950 } });
const coach = await cctx.newPage();
coach.on('pageerror', (e) => errs.push('coach: ' + e.message));
await coach.addInitScript((t) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.wizard', 'done'); } catch (e) {} }, dt);
await coach.goto(`${base}/app/coach.html`, { waitUntil: 'networkidle' });
await coach.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await coach.click('[data-tab="today"]').catch(() => {});
await coach.evaluate(() => document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen()));
await coach.waitForFunction(() => /Set automatically for 2031 Red this week/.test(document.getElementById('auto-week').innerText), null, { timeout: 15000 });
const auto = (await coach.locator('#auto-week').innerText()).replace(/\s+/g, ' ');
check(/0 of 5 players have earned it/.test(auto) && /You do not need to do anything/.test(auto), 'the coach is told the week set itself', auto.slice(0, 200));
check(/This week's team goal/.test(await coach.locator('#goals').innerText()) && /automatic/i.test(await coach.locator('#goals').innerText()), 'the automatic team goal is listed');
await coach.fill('#g-reward', 'The team picks the practice playlist');
await coach.click('#g-reward-save');
await coach.waitForFunction(() => /Saved\. Players see it/.test(document.getElementById('g-reward-note').innerText), null, { timeout: 10000 });
await coach.waitForFunction(() => /Reward: The team picks the practice playlist/.test(document.getElementById('goals').innerText), null, { timeout: 10000 });
check(true, 'the reward saves and shows on the goal');
await coach.locator('#goals-card').scrollIntoViewIfNeeded();
await coach.locator('#goals-card').screenshot({ path: `${out}/1-coach-goals.png` });
const box = await coach.locator('#g-reward').boundingBox();
check(box && box.height >= 30 && box.width >= 200, 'the reward box is styled', JSON.stringify(box));

// ---- the athlete, on a phone
const actx = await b.newContext({ ...devices['iPhone 13'] });
const kid = await actx.newPage();
kid.on('pageerror', (e) => errs.push('athlete: ' + e.message));
// Past the three-step welcome a first visit shows; the home screen is what is being looked at here.
await kid.addInitScript(() => { try { localStorage.setItem('offdays.awizard', 'done'); } catch (e) {} });
await kid.goto(`${base}/app/index.html?code=${kids[0].token}`, { waitUntil: 'networkidle' });
await kid.waitForSelector('#challenge-card:not(.hidden)', { timeout: 20000 });
const card = (await kid.locator('#challenge-card').innerText()).replace(/\s+/g, ' ');
check(/Rookie Week/.test(card) && /First session/.test(card) && /Do one session today and Rookie Week starts/.test(card), 'Rookie Week is on the home screen', card.slice(0, 160));
check(/This week: /.test(card) && /by Sunday/.test(card) && /0\/\d/.test(card), 'so is this week\'s challenge');
await kid.waitForSelector('#goal-card:not(.hidden)', { timeout: 10000 });
const goal = (await kid.locator('#goal-card').innerText()).replace(/\s+/g, ' ');
check(/This week's team goal/.test(goal) && /0\/3/.test(goal), 'and the team goal', goal.slice(0, 160));
check(/Reward from your coach: The team picks the practice playlist/.test(goal), 'with the coach\'s reward');
check(!/Avery|Blake|Casey|Devon/.test(card + goal), 'no teammate is named');
const strip = await kid.locator('#challenge-strip').boundingBox();
const stripText = await kid.locator('#challenge-strip').innerText();
check(strip && strip.y < 400 && /Rookie Week 0\/3/.test(stripText), 'a one line summary sits above the drill picker', `${stripText} y=${strip && Math.round(strip.y)}`);
const pick = await kid.locator('#drill-card button, #drill-card select, #drill-card [role="button"]').first().boundingBox();
check(pick && pick.y + pick.height < 844, 'and the drill picker is still on the first screen', JSON.stringify(pick));
await kid.screenshot({ path: `${out}/2a-athlete-top.png` });
await kid.locator('#challenge-card').scrollIntoViewIfNeeded();
await kid.screenshot({ path: `${out}/2-athlete-home.png` });
await kid.locator('#challenge-card').screenshot({ path: `${out}/3-challenge-card.png` });
await kid.locator('#goal-card').screenshot({ path: `${out}/4-goal-card.png` });
const first = await kid.evaluate(() => { const a = document.querySelector('#challenge-card'); const r = a.getBoundingClientRect(); return Math.round(r.top + window.scrollY); });
console.log('challenge card top (px from page top):', first);
check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
