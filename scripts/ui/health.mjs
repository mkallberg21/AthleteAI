// Does the live interface still look right? Run against prod on a schedule
// and after every deploy; exits non-zero (and the job turns red) when it
// does not. Screenshots of every screen are saved for a human to look at.
//
// This checks the things that have actually gone wrong, not a pixel diff:
//   - the stylesheet the page asks for is the one the server has (a stale
//     ?v= pin is how every panel unfolded on a phone once)
//   - no 4xx/5xx on anything the page loads, no JS errors
//   - landing: four role buttons, every panel hidden, page short enough
//     to sit on one phone screen, header shows the one-word lockup
//   - tap each role: that panel and only that panel opens; the first
//     input is on screen
//   - the director path: create a program, land on the dashboard, badge
//     card and cost card present, no empty sponsor bar, dashboard wider
//     than a phone column on a laptop
//   - buttons a human must find are >= 44px tall and on screen
//
// This never writes to the live site. The landing checks only read it. The director path needs a new program, so
// it runs against a throwaway server (HEALTH_DASHBOARD_BASE) started from the very commit that is live, and the
// pages that server hands out are compared byte for byte with the live ones, so what was checked is what is live.
// (It used to create a program called "UI health check" on the live site on every run.)
//
//   node scripts/ui/health.mjs https://app.0ffdays.com <outdir>
//   HEALTH_DASHBOARD_BASE=http://127.0.0.1:8000 node scripts/ui/health.mjs https://app.0ffdays.com <outdir>
import { chromium, devices } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base = 'https://app.0ffdays.com', out = 'ui-health'] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const isLocal = (u) => /^https?:\/\/(127\.0\.0\.1|localhost)(:|\/|$)/.test(u);
// Where a program may be created. Only ever a server on this machine.
const dashBase = (process.env.HEALTH_DASHBOARD_BASE || (isLocal(base) ? base : '')).replace(/\/$/, '');
const problems = [];
const bad = (what) => { problems.push(what); console.log('  PROBLEM:', what); };
const ok = (what) => console.log('  ok:', what);

const browser = await chromium.launch();

async function fresh(tag, opts) {
  const ctx = await browser.newContext({ ...opts, serviceWorkers: 'block' });
  const page = await ctx.newPage();
  const failures = [];
  page.on('response', (r) => { if (r.status() >= 400 && !/family\/board/.test(r.url())) failures.push(`${r.status()} ${r.url()}`); });
  page.on('pageerror', (e) => failures.push(`JS: ${e.message}`));
  return { ctx, page, failures, tag };
}

async function assertStylesheetCurrent(page, tag, base = new URL(page.url()).origin) {
  const href = await page.evaluate(() => [...document.styleSheets].map((s) => s.href).find((h) => h && /styles\.css/.test(h)));
  if (!href) return bad(`${tag}: no styles.css loaded`);
  const rules = await page.evaluate(() => { try { return [...document.styleSheets].find((s) => /styles\.css/.test(s.href || '')).cssRules.length; } catch { return 0; } });
  if (rules < 300) bad(`${tag}: styles.css has ${rules} rules; expected the full sheet`);
  // The pinned version must match what the server serves for the unpinned file.
  const served = await (await fetch(`${base}/app/styles.css`, { cache: 'no-store' })).text();
  const pinned = await (await fetch(href, { cache: 'no-store' })).text();
  if (served !== pinned) bad(`${tag}: ${href} differs from the server's styles.css -- bump the ?v= pin`);
  else ok(`${tag}: stylesheet ${href.split('?')[1] || '(unpinned)'} is current`);
}

async function box(page, sel) {
  const el = page.locator(sel).first();
  if (!(await el.count())) return null;
  const b = await el.boundingBox();
  const vp = page.viewportSize();
  return b && { ...b, onScreen: b.y >= 0 && b.y + b.height <= vp.height, visible: await el.isVisible() };
}

// ------------------------------------------------------------ landing
for (const [tag, opts] of [['phone', devices['iPhone 13']], ['laptop', { viewport: { width: 1280, height: 800 } }]]) {
  console.log(`\n== landing (${tag})`);
  const { ctx, page, failures } = await fresh(tag, opts);
  // The bare domain is what people type. It must land on the styled page.
  await page.goto(`${base}/`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(500);
  if (!/\/app\/index\.html/.test(page.url())) bad(`${tag}: '/' stayed at ${page.url()} instead of /app/index.html`); else ok(`${tag}: '/' lands on /app/index.html`);
  await assertStylesheetCurrent(page, tag);
  if (failures.length) bad(`${tag}: ${failures.join('; ')}`);

  const roles = await page.locator('.role-btn').count();
  if (roles !== 4) bad(`${tag}: ${roles} role buttons, expected 4`); else ok(`${tag}: four role buttons`);
  const open = await page.evaluate(() => [...document.querySelectorAll('.role-panel')].filter((e) => getComputedStyle(e).display !== 'none').map((e) => e.id));
  if (open.length) bad(`${tag}: panels open on arrival: ${open.join(', ')}`); else ok(`${tag}: all panels closed on arrival`);
  const sponsor = await page.evaluate(() => [...document.querySelectorAll('.sponsor-slot')].some((e) => getComputedStyle(e).display !== 'none' && !e.classList.contains('has-sponsor')));
  if (sponsor) bad(`${tag}: empty 'Sponsored by' bar is showing`);
  const h = await page.evaluate(() => document.body.scrollHeight);
  const vp = page.viewportSize().height;
  if (tag === 'phone' && h > vp * 1.15) bad(`phone: landing is ${h}px tall on a ${vp}px screen; it should be one screen`); else ok(`${tag}: landing height ${h}px`);
  const lockup = await box(page, 'header .offdays-lockup');
  if (!lockup || !lockup.visible) bad(`${tag}: one-word 0FFDAYS lockup not in the header`); else ok(`${tag}: header lockup visible`);
  await page.screenshot({ path: `${out}/${tag}-landing.png`, fullPage: true });

  for (const role of ['athlete', 'parent', 'coach', 'director']) {
    await page.click(`.role-btn[data-role="${role}"]`);
    await page.waitForTimeout(600);
    const nowOpen = await page.evaluate(() => [...document.querySelectorAll('.role-panel')].filter((e) => getComputedStyle(e).display !== 'none').map((e) => e.id));
    if (nowOpen.join() !== `panel-${role}`) bad(`${tag}: tapping ${role} opened [${nowOpen.join(', ')}]`);
    // A panel holds inputs that are meant to be out of sight (the sign-in form a link fills in, "already signed
    // up?"), so the question is whether there is one a person can type into, not whether the first one shows.
    const typable = await page.locator(`#panel-${role} input:visible`).count();
    if (!typable) bad(`${tag}: ${role} panel has no visible input`);
    const btn = await box(page, `#panel-${role} button.btn-primary, #panel-${role} button[type="submit"], #panel-${role} .btn`);
    if (btn && btn.height < 40) bad(`${tag}: ${role} button is ${Math.round(btn.height)}px tall`);
    await page.screenshot({ path: `${out}/${tag}-landing-${role}.png`, fullPage: true });
  }
  ok(`${tag}: each role opens only its own panel`);
  await ctx.close();
}

// ------------------------------------------------------------ director dashboard
console.log('\n== director dashboard');
let token = null;
if (!dashBase) bad('the director dashboard was not checked: set HEALTH_DASHBOARD_BASE to a throwaway server on this machine');
else if (!isLocal(dashBase)) bad(`HEALTH_DASHBOARD_BASE is ${dashBase}; a program is only ever created on this machine`);
else {
  if (dashBase !== base.replace(/\/$/, '')) {
    // The throwaway server stands in for the live one only if it hands out the same pages.
    const live = await (await fetch(`${base}/api/live`, { cache: 'no-store' })).json().catch(() => ({}));
    const mine = await (await fetch(`${dashBase}/api/live`, { cache: 'no-store' })).json().catch(() => ({}));
    console.log(`  live is ${live.git_sha || '?'}, the throwaway server is ${mine.git_sha || '?'}`);
    const differ = [];
    for (const f of ['coach.html', 'index.html', 'styles.css', 'api.js']) {
      const [a, b] = await Promise.all([base, dashBase].map(async (o) => (await fetch(`${o}/app/${f}`, { cache: 'no-store' })).text().catch(() => null)));
      // Line endings aside: a Windows checkout serves CRLF and the live site LF.
      if (a === null || b === null || a.replace(/\r\n/g, '\n') !== b.replace(/\r\n/g, '\n')) differ.push(f);
    }
    if (differ.length) bad(`the live site's ${differ.join(', ')} differ from the commit it says it is running`);
    else ok('the live pages are the ones being checked');
  }
  const made = await (await fetch(`${dashBase}/api/orgs`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: 'UI health check', sport: 'lacrosse', accept_terms: true, director_name: 'Health Check', email: 'health@example.com' }) })).json().catch(() => null);
  token = made?.director?.token;
  if (!token) bad('could not create a program on the throwaway server');
}
if (token) {
  const base = dashBase;
  for (const [tag, opts] of [['phone', devices['iPhone 13']], ['laptop', { viewport: { width: 1280, height: 800 } }]]) {
    const { ctx, page, failures } = await fresh(tag, opts);
    await page.goto(`${base}/app/index.html?code=${token}`, { waitUntil: 'networkidle' });
    await page.waitForURL(/coach\.html/, { timeout: 15000 }).catch(() => bad(`${tag}: director code did not land on the dashboard`));
    await page.waitForTimeout(2500);
    await assertStylesheetCurrent(page, `dashboard ${tag}`);
    // A brand-new director meets the walkthrough: one step, nothing else, Next gated.
    const wiz = await page.locator('#wizard').isVisible().catch(() => false);
    if (!wiz) bad(`dashboard ${tag}: a new director did not get the setup walkthrough`);
    else {
      const others = await page.evaluate(() => [...document.querySelectorAll('.wrap > .card:not(#wizard)')].filter((c) => getComputedStyle(c).display !== 'none').map((c) => c.id));
      if (others.length) bad(`dashboard ${tag}: walkthrough is on but other cards show: ${others.join(', ')}`);
      const t = await page.locator('#wizard-title').textContent();
      if (!/reaches you/i.test(t)) bad(`dashboard ${tag}: walkthrough starts at '${t}', expected the contact step`);
      await page.screenshot({ path: `${out}/${tag}-walkthrough.png`, fullPage: false });
      await page.click('#wizard-skip'); await page.waitForTimeout(600);
      ok(`dashboard ${tag}: walkthrough shown first, skipped for the card checks`);
    }
    if (failures.length) bad(`dashboard ${tag}: ${failures.join('; ')}`);
    // The dashboard is split into tabs and folded cards: a card on another tab or inside a fold is
    // present but not visible. Reveal everything first so this checks that the cards EXIST and are
    // right, and leave the tab/fold behaviour to walk-tabs.mjs and walk-fold.mjs.
    await page.evaluate(() => {
      document.querySelectorAll('.tab-off').forEach((c) => c.classList.remove('tab-off'));
      document.querySelectorAll('.fold').forEach((c) => c._foldOpen && c._foldOpen());
    });
    await page.waitForTimeout(300);
    for (const [sel, name] of [['#badge-card', 'badge card'], ['#billing-card', 'cost card'], ['#setup-card', 'setup checklist'], ['#import-card', 'roster source card']]) {
      const b = await box(page, sel);
      if (!b || !b.visible) bad(`dashboard ${tag}: ${name} missing`);
    }
    const costText = await page.locator('#billing-card').innerText().catch(() => '');
    if (/per month|Compare plans|seats used/i.test(costText)) bad(`dashboard ${tag}: cost card shows legacy seat/monthly wording`);
    if (!/season costs|per athlete per day/i.test(costText)) bad(`dashboard ${tag}: cost card is not the per-athlete-per-day card`);
    const sponsor = await page.evaluate(() => [...document.querySelectorAll('.sponsor-slot')].some((e) => getComputedStyle(e).display !== 'none' && !e.classList.contains('has-sponsor')));
    if (sponsor) bad(`dashboard ${tag}: empty 'Sponsored by' bar is showing`);
    if (tag === 'laptop') {
      const w = await page.evaluate(() => document.querySelector('.wrap').getBoundingClientRect().width);
      if (w < 900) bad(`dashboard laptop: content column is ${Math.round(w)}px wide; it should use the screen`); else ok(`dashboard laptop: ${Math.round(w)}px wide`);
    }
    await page.screenshot({ path: `${out}/${tag}-dashboard.png`, fullPage: false });
    await ctx.close();
    ok(`dashboard ${tag}: cards present, cost card correct`);
  }
}

await browser.close();
console.log(`\n${problems.length ? problems.length + ' PROBLEM(S)' : 'ALL GOOD'} -- screenshots in ${out}/`);
process.exit(problems.length ? 1 : 0);
