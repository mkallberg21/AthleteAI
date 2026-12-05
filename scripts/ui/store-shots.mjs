// App Store screenshots from a generated demo program (no real family in it).
//   node store-shots.mjs <base> <tokens.json> <out-dir>
// 430 x 932 points at 3x = 1290 x 2796 pixels, the 6.7 inch iPhone size.
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, tokenFile, out] = process.argv.slice(2);
const tokens = JSON.parse(readFileSync(tokenFile, 'utf8'));
mkdirSync(out, { recursive: true });
const b = await chromium.launch();

async function page(token, path) {
  const ctx = await b.newContext({
    viewport: { width: 430, height: 932 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true,
    userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148',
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
  await p.waitForTimeout(1200);
  return p;
}
const shot = async (p, name, selector) => {
  if (selector) {
    const el = p.locator(selector).first();
    if (await el.count()) {
      await el.evaluate((n) => { const y = n.getBoundingClientRect().top + window.scrollY - 70; window.scrollTo(0, Math.max(0, y)); });
      await p.waitForTimeout(400);
    } else {
      console.log('missing', selector);
    }
  }
  await p.screenshot({ path: `${out}/${name}.png` });
  console.log('wrote', name);
};

const kid = await page(tokens.athlete, '/app/capture.html');
await shot(kid, '1-athlete-home');
await shot(kid, '2-challenges', '#challenge-card');
await shot(kid, '3-streak-and-level', '#greeting');
await shot(kid, '4-badges', '#badges-card');
const parent = await page(tokens.parent, '/app/parent.html');
await shot(parent, '5-parent-home');
await b.close();
