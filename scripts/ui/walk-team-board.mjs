// Team leaderboard: the director turns it on for one team, its players see it, parents only when the director says.
//   node walk-team-board.mjs <base> <out-dir> <tokens.json>   (scratch server that seeds one program)
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, out, tokFile] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const tok = JSON.parse(readFileSync(tokFile, 'utf-8'));
let bad = 0;
const check = (ok, what, extra = '') => { console.log(`${ok ? 'ok   ' : 'FAIL '}${what} ${extra}`); if (!ok) bad += 1; };

const b = await chromium.launch();
async function open(token, path, size, prep) {
  const page = await (await b.newContext({ viewport: size })).newPage();
  const errs = [];
  page.on('pageerror', (e) => errs.push(e.message));
  await page.addInitScript(([t, extra]) => { try { localStorage.setItem('offdays.token', t); localStorage.setItem('offdays.awizard', 'done'); localStorage.setItem('offdays.dwizard', 'done'); if (extra) localStorage.setItem('offdays.tab.v2', extra); } catch (e) {} }, [token, prep || null]);
  await page.goto(base + path, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);
  await page.locator('#pwizard-skip').click({ timeout: 2000 }).catch(() => {});
  await page.waitForTimeout(800);
  return { page, errs };
}
const phone = { width: 402, height: 874 };

// Before: nothing for the player or the parent.
let { page, errs } = await open(tok.riley, '/app/capture.html', phone);
check(await page.locator('#team-board-card').isHidden(), 'player: no board while it is off');
await page.close();

// The director turns it on for 2031 Red, players only.
({ page, errs } = await open(tok.director, '/app/coach.html', { width: 1280, height: 900 }, 'settings'));
if (await page.locator('#wizard-skip').isVisible().catch(() => false)) { await page.click('#wizard-skip'); await page.waitForTimeout(600); }
await page.click('#tabbar [data-tab="settings"]');
await page.waitForTimeout(400);
const card = page.locator('#team-board-card');
if (!(await card.evaluate((c) => c.classList.contains('open')))) await card.locator('h2').first().click().catch(() => {});
await page.waitForSelector(`[data-tb-players="${tok.red}"]`, { state: 'visible', timeout: 15000 });
check(await page.locator(`[data-tb-parents="${tok.red}"]`).isDisabled(), 'director: parents box waits for players');
await page.locator(`[data-tb-players="${tok.red}"]`).check();
await page.waitForFunction(() => /Saved\. On for players\./.test(document.getElementById('tb-status').textContent));
check(true, 'director: saved for players');
await card.scrollIntoViewIfNeeded();
await card.screenshot({ path: `${out}/director-card.png` });
check(errs.length === 0, 'director: no script errors', errs.join(' | '));

// The player sees it: three who trained, themselves as "You", Drew (no XP) left off.
const player = await open(tok.riley, '/app/capture.html', phone);
await player.page.waitForSelector('#team-board-card:not(.hidden)', { timeout: 10000 });
const ptext = await player.page.locator('#team-board-card').innerText();
check(/You/.test(ptext) && (ptext.match(/XP/g) || []).length >= 4, 'player: the board shows', ptext.replace(/\s+/g, ' ').slice(0, 160));
check(!/Drew|D\. \(#3\)/.test(ptext), 'player: a teammate with no XP is left off');
check(!/Avery Stone|Casey Lane/.test(ptext), 'player: names follow the parent choice (none agreed)');
await player.page.locator('#team-board-card').scrollIntoViewIfNeeded();
await player.page.locator('#team-board-card').screenshot({ path: `${out}/player-board.png` });
check(player.errs.length === 0, 'player: no script errors', player.errs.join(' | '));

// The parent sees nothing until the director says so.
let parent = await open(tok.parent, '/app/parent.html', phone);
check(!/Team leaderboard/.test(await parent.page.locator('body').innerText()), 'parent: nothing while players only');
await parent.page.close();
await page.locator(`[data-tb-parents="${tok.red}"]`).check();
await page.waitForFunction(() => /players and parents/.test(document.getElementById('tb-status').textContent));
parent = await open(tok.parent, '/app/parent.html', phone);
await parent.page.waitForSelector('[data-board]:not(.hidden)', { timeout: 10000 });
const btext = await parent.page.locator('[data-board]').first().innerText();
check(/Team leaderboard: 2031 Red/.test(btext) && /Riley Park/.test(btext), 'parent: shows once the director allows it, their child by name', btext.replace(/\s+/g, ' ').slice(0, 160));
await parent.page.locator('[data-board]').first().screenshot({ path: `${out}/parent-board.png` });
check(parent.errs.length === 0, 'parent: no script errors', parent.errs.join(' | '));

await b.close();
console.log(bad ? `${bad} FAILED` : 'all good');
process.exit(bad ? 1 : 0);
