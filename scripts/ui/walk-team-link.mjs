// One link for the whole team: a director makes it and copies it, a parent taps it on a phone, says who they are with
// the mobile number on the roster, and finishes signing up. The director sees the sign-up and can remove it.
// Run against a scratch server with sign-up verification off:
//   node walk-team-link.mjs <base> <out-dir>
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
const CSV = 'Last Name,First Name,Birth Year,Parent Name,Parent Email,Parent Phone\n'
  + 'Pierce,Jordan,2012,Dana Pierce,dana@example.com,615 555 0100\n'
  + 'Pierce,Robin,2014,Dana Pierce,dana@example.com,615 555 0100\n'
  + 'Rivera,Sam,2012,Maria Rivera,,615 555 0200\n';
const imp = await j('/api/coach/roster/import', dt, { content: CSV, team_id: red });
check(imp.status < 300, 'roster imported', String(imp.status));

const b = await chromium.launch();
const errs = [];
const deskCtx = await b.newContext({ ...devices['Desktop Chrome'], viewport: { width: 1280, height: 900 }, permissions: ['clipboard-read', 'clipboard-write'] });
const desk = await deskCtx.newPage();
desk.on('pageerror', (e) => errs.push('director: ' + e.message));
desk.on('dialog', (d) => d.accept());
await desk.addInitScript(() => { try { localStorage.setItem('offdays.dwizard', 'done'); } catch (e) {} });

// ---------------------------------------------------------------- the director makes the link and copies it
// Cards on the dashboard are folded shut until opened; open them the way a click on the heading does.
const openFolds = () => desk.evaluate(() => document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen()));
await desk.goto(`${base}/app/index.html?code=${dt}`, { waitUntil: 'networkidle' });
await desk.waitForURL(/coach\.html/, { timeout: 15000 });
await desk.locator('#wizard-skip').click({ timeout: 3000 }).catch(() => {});
await desk.click('[data-tab="families"]');
await openFolds();
await desk.waitForSelector('#team-link-box', { state: 'visible', timeout: 15000 });
await desk.locator('#team-link-box').scrollIntoViewIfNeeded();
check(await desk.locator('#team-link-make').isVisible(), 'no link yet: the director is offered "Make the team link"');
check(!(await desk.locator('#team-link-on').isVisible()), 'and no link is shown');
await desk.click('#team-link-make');
await desk.waitForSelector('#team-link-on:not(.hidden)');
const link = await desk.locator('#team-link-url').inputValue();
check(/^http.*\/app\/index\.html\?join=[a-z0-9]{14}$/.test(link), 'the link is a whole address', link);
await desk.click('#team-link-copy-text');
const pasted = await desk.evaluate(() => navigator.clipboard.readText());
check(pasted.includes(link) && /Nashville Dogs parents/.test(pasted), 'copy puts a message with the link on the clipboard');
check(!/[\u2013\u2014]/.test(pasted), 'the message has no dashes');
await desk.screenshot({ path: `${out}/1-director-link.png` });
await desk.locator('#team-link-box').screenshot({ path: `${out}/1b-link-box.png` });

// ---------------------------------------------------------------- a parent taps it on a phone
const phoneCtx = await b.newContext({ ...devices['iPhone 13'] });
const phone = await phoneCtx.newPage();
phone.on('pageerror', (e) => errs.push('parent: ' + e.message));
await phone.goto(link, { waitUntil: 'networkidle' });
await phone.waitForSelector('#join-card:not(.hidden)');
await phone.waitForFunction(() => /Nashville Dogs/.test(document.getElementById('join-title').textContent));
check(!(await phone.locator('#parent-card').isVisible()), 'the sign-up form is not shown until the parent says who they are');
await phone.screenshot({ path: `${out}/2-parent-asks.png` });

await phone.fill('#join-contact', 'stranger@example.com');
await phone.click('#join-go');
await phone.waitForSelector('#join-err:not(.hidden)');
check(/not the email or mobile number/.test(await phone.locator('#join-err').innerText()), 'an address that is not on the roster is told so');
check(await phone.locator('#join-card').isVisible() && !(await phone.locator('#parent-card').isVisible()), 'and gets no further');

await phone.fill('#join-contact', '(615) 555-0100');
await phone.click('#join-go');
await phone.waitForSelector('#parent-card:not(.hidden)');
const who = await phone.locator('#join-who').innerText();
check(/Jordan and Robin at Nashville Dogs/.test(who), 'the roster mobile number finds both children', who);
check(!(await phone.locator('#invite-group').isVisible()), 'no invite code to type');
check(!/emailed you an invite code/.test(await phone.locator('#parent-card').innerText()), 'and no talk of an emailed code');
check((await phone.locator('#pphone').inputValue()) === '(615) 555-0100', 'the number typed is carried into the form');
check((await phone.locator('#pemail').inputValue()) === '', 'the roster email is NOT revealed to someone who typed a number');
await phone.screenshot({ path: `${out}/3-parent-form.png` });
await phone.fill('#pname', 'Dana Pierce');
await phone.fill('#pemail', 'dana@example.com');
await phone.click('#redeem');
await phone.waitForURL(/parent\.html/, { timeout: 15000 });
await phone.waitForLoadState('networkidle');
const portal = await phone.locator('body').innerText();
check(/Jordan/.test(portal) && /Nashville Dogs/.test(portal), 'the parent lands in their portal and is asked about the first child');
const leftover = await j('/api/coach/team-link', dt);
check(leftover.json.signups.length === 1 && leftover.json.signups[0].athletes.length === 2, 'one account, both children');
await phone.screenshot({ path: `${out}/4-parent-portal.png` });

// the same parent tapping the link again is not given a second account
const again = await (await b.newContext({ ...devices['iPhone 13'] })).newPage();
await again.goto(link, { waitUntil: 'networkidle' });
await again.fill('#join-contact', 'dana@example.com');
await again.click('#join-go');
await again.waitForSelector('#join-who:not(.hidden)');
check(/already a parent account/.test(await again.locator('#join-who').innerText()), 'a second try is pointed at Get back in');
check(await again.locator('#parent-back-form').isVisible(), 'with the get-back-in form open');
await again.screenshot({ path: `${out}/5-already.png` });

// ---------------------------------------------------------------- the director sees it and can undo it
await desk.reload({ waitUntil: 'networkidle' });
await desk.click('[data-tab="families"]');
await openFolds();
await desk.waitForSelector('[data-team-link-remove]', { timeout: 15000 });
const listed = await desk.locator('#team-link-signups').innerText();
check(/Dana Pierce, parent of Jordan Pierce, Robin Pierce/.test(listed), 'the director sees who signed up from the link', listed.replace(/\s+/g, ' '));
await desk.locator('#team-link-box').scrollIntoViewIfNeeded();
await desk.locator('#team-link-box').screenshot({ path: `${out}/6-director-sees.png` });
await desk.click('[data-team-link-remove]');
await desk.waitForFunction(() => /Removed/.test(document.getElementById('team-link-status').textContent), null, { timeout: 15000 });
check((await desk.locator('[data-team-link-remove]').count()) === 0, 'removing takes the account off the list');
const me = await j('/api/coach/families', dt);
const jordan = (me.json.athletes || me.json.rows || me.json.families || []).find((a) => /Jordan/.test(a.display_name || a.name || ''));
check(!jordan || !/training|signed_in|link_/.test(jordan.stage || ''), 'and the family is back to waiting on a parent', jordan ? jordan.stage : '(row not found)');

// replacing the link kills the old one
await desk.click('#team-link-new');
await desk.waitForFunction((old) => document.getElementById('team-link-url').value !== old, link);
const dead = await (await b.newContext({ ...devices['iPhone 13'] })).newPage();
await dead.goto(link, { waitUntil: 'networkidle' });
await dead.waitForSelector('#join-err:not(.hidden)');
check(/no longer in use/.test(await dead.locator('#join-err').innerText()), 'the old link says it is no longer in use');
check(await dead.locator('#join-go').isDisabled(), 'and cannot be used');
await dead.screenshot({ path: `${out}/7-old-link.png` });

check(errs.length === 0, 'no page errors', errs.join(' | '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
