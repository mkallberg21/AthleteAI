// "Start a program" from 0ffdays.com: index.html#start shows only the start form.  node walk-start-program.mjs <base> <outdir>
import { chromium, devices } from 'playwright';
import { mkdirSync } from 'node:fs';
import path from 'node:path';
const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const browser = await chromium.launch();

for (const [tag, ctx] of [['laptop', { viewport: { width: 1366, height: 900 } }], ['phone', { ...devices['iPhone 13'] }]]) {
  const page = await (await browser.newContext(ctx)).newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  let sent = null;
  await page.route('**/api/orgs/start', async (r) => { sent = JSON.parse(r.request().postData()); await r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, email: sent.email, message: 'ok' }) }); });
  await page.goto(`${base}/app/index.html#start`);
  await page.locator('#org-name').waitFor({ state: 'visible' });
  await page.waitForTimeout(400);
  check(await page.evaluate(() => document.activeElement && document.activeElement.id) === 'org-name', `${tag}: the cursor is in Program name`);
  for (const id of ['org-name', 'org-sport', 'org-director', 'org-email', 'org-phone', 'org-terms', 'create-org'])
    check(await page.locator(`#${id}`).isVisible(), `${tag}: #${id} shows`);
  check(!(await page.locator('#roles').isVisible()), `${tag}: no athlete, parent, coach or director choice`);
  check(!(await page.locator('#director-signin-card').isVisible()), `${tag}: no sign-in card`);
  check(!(await page.locator('.landing-hero').isVisible()), `${tag}: no hero`);
  const top = await page.locator('#org-name').boundingBox();
  check(top.y < ctx.viewport?.height ?? 700, `${tag}: the form is on the first screen`, String(Math.round(top.y)));
  await page.screenshot({ path: path.join(out, `${tag}-start.png`) });

  await page.fill('#org-name', 'Riverside Lacrosse');
  await page.selectOption('#org-sport', 'lacrosse');
  await page.fill('#org-director', 'Dana Pierce');
  await page.fill('#org-email', 'dana@example.com');
  await page.check('#org-terms');
  await page.locator('#create-org').click();
  check(/phone/i.test(await page.locator('#oerr').innerText()) && !sent, `${tag}: no phone is refused in words`);
  await page.fill('#org-phone', '615 555 0100');
  await page.locator('#create-org').click();
  await page.waitForTimeout(600);
  check(sent && sent.phone === '615 555 0100' && sent.name === 'Riverside Lacrosse' && sent.director_name === 'Dana Pierce' && sent.email === 'dana@example.com',
    `${tag}: it sends name, sport, director, email and phone`, JSON.stringify(sent));

  // Already a director: Sign in brings the sign-in back.
  await page.goto(`${base}/app/index.html#start`);
  await page.locator('#start-to-signin').click();
  await page.waitForTimeout(500);
  check(await page.locator('#director-signin-card').isVisible() && await page.locator('#director-email').isVisible(), `${tag}: "Sign in" shows the director sign-in`);
  // The plain page still shows the four choices.
  await page.goto(`${base}/app/index.html`);
  await page.reload();
  check(await page.locator('#roles').isVisible(), `${tag}: the plain app page still shows the four choices`);
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(ov <= 1, `${tag}: no sideways scroll`);
  check(errors.length === 0, `${tag}: no script errors`, errors.join(' | '));
  await page.close();
}
await browser.close();
console.log(bad ? `\n${bad} FAILED` : '\nall good');
process.exit(bad ? 1 : 0);
