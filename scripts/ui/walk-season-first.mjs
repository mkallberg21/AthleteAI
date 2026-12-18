// A director with no season dates is told on the roster cards before picking a file, and the server refuses the
// import; once both dates are set the notice goes and the roster goes in.
//   node walk-season-first.mjs <base> <out-dir> <walk.json>
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, out, cfgFile] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const cfg = JSON.parse(readFileSync(cfgFile, 'utf-8'));
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };

const b = await chromium.launch();
for (const [label, size] of [['phone', { width: 402, height: 874 }], ['desktop', { width: 1366, height: 900 }]]) {
  const ctx = await b.newContext({ viewport: size });
  const page = await ctx.newPage();
  const errs = [];
  page.on('pageerror', (e) => errs.push(e.message));
  await page.addInitScript((t) => { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.dwizard', 'done'); }, cfg.token);
  await page.goto(base + '/app/coach.html', { waitUntil: 'networkidle' });
  await page.locator('#wizard-skip').click({ timeout: 2500 }).catch(() => {});
  await page.waitForTimeout(1500);
  await page.locator('[data-tab="families"]').click();
  await page.evaluate(() => ['import-card', 'add-player-card'].forEach((id) => { const c = document.getElementById(id); if (c && c._foldOpen) c._foldOpen(); }));
  const box = page.locator('#import-card [data-season-first]');
  await box.waitFor({ state: 'visible', timeout: 8000 }).catch(() => {});
  check(await box.isVisible(), `${label}: import card says set the season dates first`, (await box.innerText().catch(() => '')).replace(/\s+/g, ' '));
  check(await page.locator('#add-player-card [data-season-first]').isVisible(), `${label}: add a player card says it too`);
  await box.scrollIntoViewIfNeeded();
  await page.locator('#import-card').screenshot({ path: `${out}/${label}-import-no-season.png` });

  // The server refuses even if the page is bypassed.
  const refused = await page.evaluate(async ([t, team]) => {
    const r = await fetch('/api/coach/roster/import', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` },
      body: JSON.stringify({ content: 'First Name,Last Name\nAva,Reed\n', team_id: team }) });
    return [r.status, (await r.json()).detail];
  }, [cfg.token, cfg.team]);
  check(refused[0] === 409, `${label}: server refuses the import`, refused.join(' '));

  if (label === 'desktop') {
    await page.locator('#import-card [data-go-season]').click();
    await page.waitForTimeout(600);
    check(await page.locator('#season-starts').isVisible(), 'desktop: Set the dates opens the Season card');
    const fmt = (d) => d.toISOString().slice(0, 10);
    const now = new Date();
    await page.fill('#season-starts', fmt(new Date(now.getTime() - 5 * 864e5)));
    await page.locator('#season-starts').dispatchEvent('change');
    await page.waitForTimeout(500);
    check(!(await box.evaluate((n) => n.classList.contains('hidden'))), 'desktop: a start date alone is not enough');
    await page.fill('#season-ends', fmt(new Date(now.getTime() + 120 * 864e5)));
    await page.locator('#season-ends').dispatchEvent('change');
    await page.waitForFunction(() => document.querySelector('#import-card [data-season-first]').classList.contains('hidden'), null, { timeout: 8000 })
      .then(() => check(true, 'desktop: both dates set, the notice goes'))
      .catch(() => check(false, 'desktop: both dates set, the notice goes'));
    const ok = await page.evaluate(async ([t, team]) => {
      const r = await fetch('/api/coach/roster/import', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` },
        body: JSON.stringify({ content: 'First Name,Last Name,Parent Email\nAva,Reed,pat@example.com\n', team_id: team }) });
      return r.status;
    }, [cfg.token, cfg.team]);
    check(ok === 201, 'desktop: with dates the roster goes in', String(ok));
  }
  check(errs.length === 0, `${label}: no script errors`, errs.join(' | '));
  await ctx.close();
}
await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
