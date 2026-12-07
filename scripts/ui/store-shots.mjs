// App Store screenshots from a generated demo program (no real family in it).
// Seed it with a made-up club and no club logo: python scripts/seed_demo.py --db <file> --club "Riverside Lacrosse".
// The only logo allowed in a store screenshot is the 0FFDAYS one; this script stops if a club's logo is on a page.
//   node store-shots.mjs <base> <tokens.json> <out-dir>
// Two sets, in the sizes Apple's screenshot specifications page accepts (re-check it on the day you submit):
//   medium/  402 x 874 points at 3x = 1206 x 2622 pixels. "iPhone with Dynamic Island (medium display)": the required set.
//   large/   430 x 932 points at 3x = 1290 x 2796 pixels. "iPhone with Dynamic Island (large display)".
// PNG with no transparency (Apple refuses an alpha channel).
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';

const [base, tokenFile, out] = process.argv.slice(2);
const tokens = JSON.parse(readFileSync(tokenFile, 'utf8'));
const SIZES = { medium: { width: 402, height: 874 }, large: { width: 430, height: 932 } };
const b = await chromium.launch();
for (const [size, viewport] of Object.entries(SIZES)) {
const dir = `${out}/${size}`;
mkdirSync(dir, { recursive: true });

async function page(token, path) {
  const ctx = await b.newContext({
    viewport, deviceScaleFactor: 3, isMobile: true, hasTouch: true,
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
  const clubLogos = await p.locator('img[src*="/teams/"], img[src*="/uploads/"], img[src*="org-"]').count();
  const realClub = /Nashville|Mad Dog/i.test(await p.locator('body').innerText());
  if (clubLogos || realClub) { console.log(`STOP: a real club's logo or name is on ${path}`); process.exit(1); }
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
  await p.screenshot({ path: `${dir}/${name}.png`, omitBackground: false });
  console.log('wrote', size, name);
};

const kid = await page(tokens.athlete, '/app/capture.html');
await shot(kid, '1-athlete-home');
await shot(kid, '2-challenges', '#challenge-card');
await shot(kid, '3-streak-and-level', '#greeting');
await shot(kid, '4-badges', '#badges-card');
const parent = await page(tokens.parent, '/app/parent.html');
await shot(parent, '5-parent-home');
await kid.context().close();
await parent.context().close();
}
await b.close();
