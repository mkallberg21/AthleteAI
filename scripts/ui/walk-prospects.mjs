// Operator prospect list: import two sports' sheets, filter, work a club, reload.  node walk-prospects.mjs <base> <outdir> <lacrosse-boys.csv> <soccer.csv>
import { chromium, devices } from 'playwright';
import { mkdirSync } from 'node:fs';
import path from 'node:path';
const [base, out, sheet, soccer] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const OPKEY = 'k'.repeat(32);
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };
const browser = await chromium.launch();

for (const [tag, ctx] of [['laptop', { viewport: { width: 1366, height: 900 } }], ['phone', { ...devices['iPhone 13'] }]]) {
  const page = await (await browser.newContext(ctx)).newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('dialog', (d) => d.accept());
  await page.goto(`${base}/admin`);
  await page.fill('#key', OPKEY);
  await page.locator('#enter').click();
  await page.locator('[data-page="prospects"]').click();
  await page.locator('#pr-list').waitFor({ state: 'visible' });

  if (tag === 'laptop') {
    check(/Nothing here/.test(await page.locator('#pr-list').innerText()), `${tag}: starts empty`);
    await page.locator('#pr-import').click();
    check(/Choose a CSV/.test(await page.locator('#pr-import-msg').innerText()), `${tag}: import with no file says so`);
    await page.setInputFiles('#pr-file', sheet);
    await page.selectOption('#pr-sport', 'lacrosse');
    await page.selectOption('#pr-segment', 'boys');
    await page.locator('#pr-import').click();
    await page.waitForFunction(() => /added/.test(document.getElementById('pr-import-msg').textContent), null, { timeout: 20000 });
    const msg = await page.locator('#pr-import-msg').innerText();
    check(/^563 added, 0 already listed/.test(msg), `${tag}: the lacrosse boys sheet imports`, msg);
    await page.setInputFiles('#pr-file', soccer);
    await page.selectOption('#pr-sport', 'soccer');
    await page.selectOption('#pr-segment', '');
    await page.locator('#pr-import').click();
    await page.waitForFunction(() => /^2122 added/.test(document.getElementById('pr-import-msg').textContent), null, { timeout: 30000 }).catch(() => {});
    check(/^2122 added/.test(await page.locator('#pr-import-msg').innerText()), `${tag}: the soccer sheet imports`, await page.locator('#pr-import-msg').innerText());
  }
  await page.waitForFunction(() => /of 2685 clubs/.test(document.getElementById('pr-count').textContent), null, { timeout: 15000 });
  check(true, `${tag}: 2685 clubs listed across two sports`);
  await page.selectOption('#pr-sport-f', 'lacrosse');
  check(/^563 of 2685/.test(await page.locator('#pr-count').innerText()), `${tag}: the sport filter`, await page.locator('#pr-count').innerText());
  check(/^563/.test(await page.locator('#pr-numbers .big').first().innerText()), `${tag}: the numbers follow the sport`);
  const rows = await page.locator('#pr-list .prog').count();
  check(rows === 50 && await page.locator('#pr-more').isVisible(), `${tag}: first 50 shown, with Show more`, String(rows));
  const first = await page.locator('#pr-list .prog h3').first().innerText();
  check(first === 'True Lacrosse', `${tag}: tier 1 and most ranked teams first`, first);

  if (tag === 'laptop') {
    await page.selectOption('#pr-tier', '1');
    check(/^4 of 2685/.test(await page.locator('#pr-count').innerText()), `${tag}: tier filter`);
    await page.selectOption('#pr-tier', '');
    await page.check('#pr-has-email');
    check(/^8 of 2685/.test(await page.locator('#pr-count').innerText()), `${tag}: has an email filter`, await page.locator('#pr-count').innerText());
    await page.uncheck('#pr-has-email');
    await page.fill('#pr-search', 'mad dog');
    check(/^1 of 2685/.test(await page.locator('#pr-count').innerText()), `${tag}: search`);
    const row = page.locator('#pr-list .prog').first();
    await row.getByRole('button', { name: 'Reached out today' }).click();
    await page.waitForFunction(() => /Saved/.test(document.querySelector('#pr-list .prog').textContent), null, { timeout: 10000 });
    check(await page.locator('#pr-list .prog select').first().inputValue() === 'contacted', `${tag}: reached out today marks it reached out`);
    await page.locator('#pr-list .prog').first().getByRole('button', { name: 'Edit' }).click();
    const id = (await page.locator('#pr-list .prog').first().getAttribute('id')).slice(3);
    await page.fill(`#pr-notes-${id}`, 'Spoke to the director. Call back after tryouts. Source: https://maddoglax.com/contact');
    await page.fill(`#pr-follow_up_on-${id}`, '2020-01-05');
    await page.fill(`#pr-contact_email-${id}`, 'director@example.com');
    await page.fill(`#pr-contact_name-${id}`, 'Jamie Ortiz');
    await page.fill(`#pr-contact_phone-${id}`, '(615) 555-0142');
    await page.fill(`#pr-website-${id}`, 'maddoglacrosse.com');
    await page.locator(`[data-pr-save="${id}"]`).click();
    await page.waitForFunction(() => /Saved/.test(document.querySelector('#pr-list .prog').textContent), null, { timeout: 10000 });
    const saved = await page.locator('#pr-list .prog').first().innerText();
    check(/Jamie Ortiz/.test(saved) && /\(615\) 555-0142/.test(saved) && /director@example.com/.test(saved), `${tag}: director, phone and email show on the row`);
    check(await page.inputValue(`#pr-website-${id}`) === 'https://maddoglacrosse.com', `${tag}: website saved with https`);
    const row1 = page.locator('#pr-list .prog').first();
    check(await row1.locator('a[href="https://maddoglacrosse.com"][target="_blank"]').innerText() === 'maddoglacrosse.com', `${tag}: the website is a link showing its address`);
    check(await row1.locator('a[href="https://maddoglax.com/contact"]').count() === 1, `${tag}: a web address in the notes is a link`);
    await page.locator('#pr-list .prog').first().screenshot({ path: path.join(out, `${tag}-row-open.png`) });
    await page.fill(`#pr-contact_email-${id}`, 'not an email');
    await page.locator(`[data-pr-save="${id}"]`).click();
    await page.waitForFunction(() => /look complete/.test(document.querySelector('#pr-list .prog').textContent), null, { timeout: 10000 }).catch(() => {});
    check(/look complete/.test(await page.locator('#pr-list .prog').first().innerText()), `${tag}: a bad email is refused in words`);
    await page.locator('#pr-list .prog').first().getByRole('button', { name: 'Close' }).click();
    await page.fill('#pr-search', '');
  }
  check(/^1$/.test(await page.locator('#pr-numbers .big', { hasText: 'Follow ups due' }).locator('b').innerText()), `${tag}: the overdue follow up is counted`);
  await page.check('#pr-due');
  const dueRow = await page.locator('#pr-list .prog').first().innerText();
  check(/Mad Dog/.test(dueRow) && /Follow up was due/.test(dueRow) && /Call back after tryouts/.test(dueRow), `${tag}: it kept the note and date after a reload`);
  await page.uncheck('#pr-due');
  await page.selectOption('#pr-sport-f', 'soccer');
  const soc = await page.locator('#pr-list .prog').first().innerText();
  check(/Soccer/.test(soc) && /Size \d+/.test(soc), `${tag}: soccer rows show the sport and size`, soc.split('\n').slice(0, 3).join(' / '));
  await page.selectOption('#pr-sport-f', 'lacrosse');
  await page.locator('#pr-more').click();
  check(await page.locator('#pr-list .prog').count() === 100, `${tag}: Show more adds 50`);
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(ov <= 1, `${tag}: no sideways scroll`, String(ov));
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: path.join(out, `${tag}-prospects.png`) });
  check(errors.length === 0, `${tag}: no script errors`, errors.join(' | '));
  await page.close();
}
await browser.close();
console.log(bad ? `\n${bad} FAILED` : '\nall good');
process.exit(bad ? 1 : 0);
