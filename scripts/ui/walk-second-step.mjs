// The sign-in page asks for the emailed code when the server says a second step is needed.
//   node walk-second-step.mjs <base> <out-dir>
// The server's answers are stood in for here (a scratch server has no mail provider); tests/test_second_step_and_access_log.py
// covers the server. This checks the page: it names its device, shows the code box, and finishes signing in.
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };

const b = await chromium.launch();
const page = await (await b.newContext({ viewport: { width: 900, height: 1000 } })).newPage();
const errs = [];
page.on('pageerror', (e) => errs.push(e.message));
const seen = {};
await page.route('**/api/login/password', async (route) => {
  seen.login = JSON.parse(route.request().postData());
  await route.fulfill({ status: 200, contentType: 'application/json',
    body: JSON.stringify({ second_step: true, challenge: 'challenge-abcdefghijk', sent_to: 'm***@example.com' }) });
});
await page.route('**/api/login/second-step', async (route) => {
  seen.second = JSON.parse(route.request().postData());
  if (seen.second.code !== '123456') {
    return route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ detail: 'That code is not right, or it has run out. Sign in again to get a new one.' }) });
  }
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ token: 'session-token-for-the-walk', role: 'director' }) });
});
await page.goto(`${base}/app/index.html`, { waitUntil: 'networkidle' });
await page.evaluate(() => {
  document.querySelectorAll('.role-panel, .hidden').forEach((n) => { if (n.id === 'panel-director' || n.closest('#panel-director') || n.querySelector?.('#director-email')) n.classList.remove('hidden'); });
  let n = document.getElementById('director-email');
  while (n && n !== document.body) { n.classList.remove('hidden'); n.style.display = n.style.display === 'none' ? '' : n.style.display; if (n.tagName === 'DETAILS') n.open = true; n = n.parentElement; }
});
await page.fill('#director-email', 'matt@example.com');
await page.fill('#director-pw', 'correct horse battery staple');
await page.locator('#panel-director .pw-signin button[type="submit"]').click();
await page.waitForSelector('.second-step .second-code', { timeout: 10000 });
check(typeof seen.login.device === 'string' && seen.login.device.length >= 16, 'the page names its device when signing in', String(seen.login.device).slice(0, 8) + '...');
const words = (await page.locator('.second-step').innerText()).replace(/\s+/g, ' ');
const codeBox = await page.locator('.second-code').boundingBox();
check(codeBox && codeBox.height >= 36 && codeBox.width >= 200, 'the code box is styled like the other fields', JSON.stringify(codeBox));
check(/Code we emailed to m\*\*\*@example\.com/i.test(words) && /not signed in on before/.test(words), 'it asks for the emailed code and says why', words.slice(0, 160));
await page.locator('.second-step').scrollIntoViewIfNeeded();
await page.screenshot({ path: `${out}/1-second-step.png` });
await page.fill('.second-code', '999999');
await page.locator('.second-step button').click();
await page.waitForFunction(() => /not right/.test(document.getElementById('director-pwerr').innerText), null, { timeout: 10000 });
check(true, 'a wrong code is refused in words');
await page.fill('.second-code', '123456');
await Promise.all([page.waitForURL(/coach\.html/, { timeout: 15000 }), page.locator('.second-step button').click()]);
check(seen.second.challenge === 'challenge-abcdefghijk' && seen.second.device === seen.login.device, 'the code goes back with the same device');
check(/coach\.html/.test(page.url()), 'and the page goes on to the dashboard');
check(errs.filter((e) => !/401|Unauthorized/.test(e)).length === 0, 'no script errors', errs.join(' ; '));
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good'); process.exit(bad ? 1 : 0);
