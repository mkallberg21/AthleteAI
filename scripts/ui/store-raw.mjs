// Raw store screenshots of one demo program, any size.
//   node scripts/ui/store-raw.mjs <base> <tokens.json> <out-dir> <width> <height>
// Writes athlete-top, athlete-drills, athlete-challenges, athlete-badges, parent-top.
// Stops if a real club's logo or name is on a page: the 0FFDAYS logo is the only one allowed in the store.
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, tokenFile, out, w, h] = process.argv.slice(2);
const tokens = JSON.parse(readFileSync(tokenFile, 'utf8'));
const viewport = { width: Number(w), height: Number(h) };
mkdirSync(out, { recursive: true });
const b = await chromium.launch();

async function open(token, path) {
  const ctx = await b.newContext({
    viewport, deviceScaleFactor: 3, isMobile: true, hasTouch: true,
    userAgent: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36',
  });
  const p = await ctx.newPage();
  await p.addInitScript((t) => {
    try {
      localStorage.setItem('offdays.token', t);
      localStorage.setItem('offdays.awizard', 'done');
      localStorage.setItem('offdays.pwizard', 'done');
    } catch (e) {}
  }, token);
  await p.goto(base + path, { waitUntil: 'networkidle' });
  await p.waitForTimeout(1500);
  const clubLogos = await p.locator('img[src*="/teams/"], img[src*="/uploads/"], img[src*="org-"]').count();
  const realClub = /Nashville|Mad Dog|Tennessee Soccer/i.test(await p.locator('body').innerText());
  if (clubLogos || realClub) { console.log(`STOP: a real club's logo or name is on ${path}`); process.exit(1); }
  return p;
}
async function shot(p, name, selector) {
  if (selector) {
    const el = p.locator(selector).first();
    if (!(await el.count())) { console.log('missing', selector); return; }
    await el.evaluate((n) => { const y = n.getBoundingClientRect().top + window.scrollY - 112; window.scrollTo(0, Math.max(0, y)); });
    await p.waitForTimeout(500);
  } else {
    await p.evaluate(() => window.scrollTo(0, 0));
  }
  await p.screenshot({ path: `${out}/${name}.png` });
  console.log('wrote', name);
}

const kid = await open(tokens.athlete, '/app/capture.html');
await shot(kid, 'athlete-top');
await shot(kid, 'athlete-drills', process.env.DRILLS_SEL || '#drill-list, #drills, .drill-grid, [data-drill]');
await shot(kid, 'athlete-challenges', '#challenge-card');
await shot(kid, 'athlete-badges', '#badges-card');
const sels = await kid.evaluate(() => [...document.querySelectorAll('section[id], div[id$="-card"], [id]')]
  .filter((n) => n.offsetHeight > 80).map((n) => `#${n.id}:${Math.round(n.getBoundingClientRect().top + scrollY)}`).slice(0, 40).join(' '));
console.log('ids', sels);
const parent = await open(tokens.parent, '/app/parent.html');
await shot(parent, 'parent-top');
await b.close();
