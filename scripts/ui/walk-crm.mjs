// Customers tab on the master admin page: rolls up, by sport, open a program, note, follow-up, contacts download.
//   node walk-crm.mjs <base> <out-dir> <walk.json>   (scratch server seeds the programs and a test key)
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, out, cfgFile] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const cfg = JSON.parse(readFileSync(cfgFile, 'utf-8'));
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };

const b = await chromium.launch();
for (const [label, size] of [['desktop', { width: 1366, height: 900 }], ['phone', { width: 402, height: 874 }]]) {
  const ctx = await b.newContext({ viewport: size, acceptDownloads: true });
  const page = await ctx.newPage();
  const errs = [];
  page.on('pageerror', (e) => errs.push(e.message));
  await page.goto(base + '/app/admin.html', { waitUntil: 'networkidle' });
  await page.fill('#key', cfg.key);
  await page.click('#enter');
  await page.waitForSelector('#crm-list .prog', { timeout: 15000 });
  const nums = await page.locator('#crm-numbers').innerText();
  check(/3\s*PROGRAMS/i.test(nums.replace(/\n/g, ' ')), `${label}: three programs counted`, nums.replace(/\s+/g, ' '));
  const sports = await page.locator('#crm-sports').innerText();
  check(/Lacrosse\s+2/.test(sports) && /Basketball\s+1/.test(sports), `${label}: by sport`, sports.replace(/\s+/g, ' ').slice(0, 160));
  const list = await page.locator('#crm-list').innerText();
  check(/Hoops Academy/.test(list) && /no team yet/.test(list), `${label}: the basketball program is flagged for no team`);
  check(/no parent has joined/.test(list), `${label}: Hillside flagged, roster in and no parent`);
  await page.screenshot({ path: `${out}/${label}-customers.png`, fullPage: true });

  await page.locator('#crm-sports tr[data-sport="basketball"]').click();
  const filtered = await page.locator('#crm-count').innerText();
  check(/1 of 3/.test(filtered), `${label}: tapping Basketball filters`, filtered);
  await page.locator('#crm-sports tr[data-sport="basketball"]').click();

  if (label === 'desktop') {
    await page.click(`[data-crm-open="${cfg.a}"]`);
    await page.waitForSelector(`#crm-detail-${cfg.a} .detail h4`);
    const d = await page.locator(`#crm-detail-${cfg.a}`).innerText();
    check(/Casey Coach/.test(d) && /2031 Red/.test(d) && /pat\.stone@example\.com/.test(d), 'desktop: coaches, teams and parents roll up');
    check(/Program started/.test(d) && /Roster uploaded: roster\.csv/.test(d), 'desktop: what happened');
    await page.fill(`#note-${cfg.a}`, 'Called Jordan. Wants the parent flyer before Friday.');
    await page.click(`#note-add-${cfg.a}`);
    await page.waitForFunction((id) => /parent flyer/.test(document.getElementById(`notes-${id}`).textContent), cfg.a);
    check(true, 'desktop: note added');
    const today = new Date().toISOString().slice(0, 10);
    await page.fill(`#fu-on-${cfg.a}`, today);
    await page.fill(`#fu-what-${cfg.a}`, 'send the flyer');
    await page.click(`#fu-save-${cfg.a}`);
    await page.waitForFunction(() => /Follow up today: send the flyer/.test(document.getElementById('crm-list').textContent));
    check(true, 'desktop: follow-up due today shows as a flag');
    await page.waitForTimeout(800);   // saving redraws the list; let it settle before the picture
    await page.locator(`#crm-detail-${cfg.a}`).screenshot({ path: `${out}/desktop-detail.png` });
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#crm-csv')]);
    const text = readFileSync(await dl.path(), 'utf-8');
    check(text.startsWith('program,sport,role,name,email') && /parent/.test(text) && /,yes,/.test(text), 'desktop: contacts download', `${text.split('\n').length - 2} people`);
  }
  check(errs.length === 0, `${label}: no script errors`, errs.join(' | '));
  await ctx.close();
}
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
