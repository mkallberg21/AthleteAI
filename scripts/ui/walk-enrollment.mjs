// "Are these all your teams?": blocked while a team is empty, confirmed once every team has players, and the
// operator then sees the program as ready to invoice and sets where the morning email goes.
//   node walk-enrollment.mjs <base> <out-dir> <walk.json>
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, out, cfgFile] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const cfg = JSON.parse(readFileSync(cfgFile, 'utf-8'));
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };

const b = await chromium.launch();
const errs = [];

// ---- the director, on a phone
const ctx = await b.newContext({ viewport: { width: 402, height: 874 } });
const page = await ctx.newPage();
page.on('pageerror', (e) => errs.push(e.message));
await page.addInitScript((t) => { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.dwizard', 'done'); }, cfg.token);
await page.goto(base + '/app/coach.html', { waitUntil: 'networkidle' });
await page.locator('#wizard-skip').click({ timeout: 2500 }).catch(() => {});
await page.waitForTimeout(1200);
await page.locator('[data-tab="teams"]').click();
await page.evaluate(() => { const c = document.getElementById('enroll-card'); if (c && c._foldOpen) c._foldOpen(); });
await page.waitForSelector('#enroll-card:not(.hidden) #enroll-teams table', { timeout: 8000 });
const before = await page.locator('#enroll-card').innerText();
check(/2030 Blue\s+No players yet/.test(before) && /2031 Red\s+2 players/.test(before), 'empty team is called out', before.replace(/\s+/g, ' ').slice(0, 160));
check(/Add the roster for 2030 Blue/.test(before), 'says what to do about it');
check(await page.locator('#enroll-tick').isDisabled() && await page.locator('#enroll-confirm').isDisabled(), 'cannot confirm yet');
await page.locator('#enroll-card').screenshot({ path: `${out}/director-blocked.png` });

// The roster for Blue lands (through the API, as the import card would).
await page.evaluate(async ([t, team]) => {
  await fetch('/api/coach/roster/import', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` },
    body: JSON.stringify({ content: 'First Name,Last Name,Parent Email\nCy,Young,lee@example.com\n', team_id: team }) });
}, [cfg.token, cfg.blue]);
await page.reload({ waitUntil: 'networkidle' });
await page.locator('#wizard-skip').click({ timeout: 2500 }).catch(() => {});
await page.waitForTimeout(1200);
await page.locator('[data-tab="teams"]').click();
await page.evaluate(() => { const c = document.getElementById('enroll-card'); if (c && c._foldOpen) c._foldOpen(); });
await page.waitForSelector('#enroll-card:not(.hidden) #enroll-teams table');
check(await page.locator('#enroll-confirm').isDisabled(), 'confirm waits for the tick');
await page.locator('#enroll-tick').check();
check(!(await page.locator('#enroll-confirm').isDisabled()), 'ticking enables confirm');
await page.locator('#enroll-confirm').click();
await page.waitForSelector('#enroll-reopen:not(.hidden)', { timeout: 8000 });
const after = await page.locator('#enroll-state').innerText();
check(/Confirmed/.test(after), 'confirmed', after);
await page.locator('#enroll-card').screenshot({ path: `${out}/director-confirmed.png` });
await ctx.close();

// ---- the operator, on a laptop
const op = await b.newContext({ viewport: { width: 1366, height: 900 } });
const ap = await op.newPage();
ap.on('pageerror', (e) => errs.push(e.message));
await ap.goto(base + '/app/admin.html', { waitUntil: 'networkidle' });
await ap.fill('#key', cfg.key);
await ap.click('#enter');
await ap.waitForSelector('#ready-list .flag', { timeout: 15000 });
const ready = await ap.locator('#ready-list').innerText();
check(/Riverside Lacrosse: Make the season invoice \(3 athletes, 2 teams, \$154\.50/.test(ready.replace(/\s+/g, ' ')), 'operator sees it ready to invoice', ready.replace(/\s+/g, ' '));
const list = await ap.locator('#crm-list').innerText();
check(/ALL TEAMS IN|All teams in/.test(list) && /ready for the season invoice/.test(list), 'customer list flags it');
await ap.fill('#alert-email', 'matt@example.com');
await ap.click('#alert-save');
await ap.waitForFunction(() => /Saved/.test(document.getElementById('alert-msg').textContent));
check(true, 'alert email saved');
await ap.locator('#alert-card').screenshot({ path: `${out}/operator-ready.png` });
await op.close();

check(errs.length === 0, 'no script errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
