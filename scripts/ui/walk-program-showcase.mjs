// Terms at sign-up, the director website switch, the operator take down, and the public banner list. As a person would.
import { chromium, devices } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const base = process.argv[2] || 'http://127.0.0.1:8017';
const out = process.argv[3] || '.';
const OPKEY = 'k'.repeat(32);
const TOKEN_KEY = 'offdays.token', ORG_KEY = 'offdays.org';
fs.mkdirSync(out, { recursive: true });
let bad = 0;
const check = (ok, what) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); if (!ok) bad++; };

// A real small PNG with a recognisable colour, so the operator's thumbnail is visible in the screenshot.
import zlib from 'node:zlib';
function makePng(w, h) {
  // A real, valid PNG: a blue badge with a white stripe, built from raw pixels.
  const rows = [];
  for (let y = 0; y < h; y++) {
    const row = Buffer.alloc(1 + w * 3);
    for (let x = 0; x < w; x++) {
      const stripe = y > h * 0.4 && y < h * 0.6;
      row[1 + x * 3] = stripe ? 255 : 0; row[2 + x * 3] = stripe ? 255 : 139; row[3 + x * 3] = stripe ? 255 : 253;
    }
    rows.push(row);
  }
  const crcT = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(Buffer.concat(rows))), chunk('IEND', Buffer.alloc(0))]);
}
const PNG = makePng(160, 80);
const png = path.join(out, 'badge.png');
fs.writeFileSync(png, PNG);

const browser = await chromium.launch();
const pub = async () => (await (await fetch(base + '/api/programs/showcase')).json()).programs;

for (const [tag, ctx] of [['laptop', { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 900 } }], ['phone', { ...devices['iPhone 13'] }]]) {
  const stamp = `${tag} ${Date.now()}`;
  const name = `Wall ${stamp}`;
  const page = await (await browser.newContext(ctx)).newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));

  // 1. Sign-up: the box is there, unticked, and the program is not made without it.
  await page.goto(`${base}/app/index.html`);
  await page.locator('.role-btn[data-role="director"]').click();
  await page.locator('#panel-director').waitFor({ state: 'visible' });
  await page.fill('#org-name', name);
  await page.fill('#org-director', 'Dana Pierce');
  check(await page.locator('#org-terms').isVisible(), `${tag}: the terms box is on the sign-up form`);
  check(!(await page.locator('#org-terms').isChecked()), `${tag}: it starts unticked`);
  check(await page.locator('.terms-check a[href="terms.html"]').count() === 1, `${tag}: it links to the terms`);
  await page.fill('#org-email', 'dana@example.com');
  await page.locator('#create-org').click();
  check(/terms/i.test(await page.locator('#oerr').innerText()), `${tag}: leaving it empty is refused with a plain message`);

  // 2. Sign-up itself now verifies the email first, so the program is made through the API (terms accepted) and the
  // director is signed in with its token.
  const made = await (await fetch(base + '/api/orgs', { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ name, sport: 'lacrosse', director_name: 'Dana Pierce', accept_terms: true }) })).json();
  check(!!made.director?.token, `${tag}: the program is created with the terms accepted`);
  await page.evaluate(([k, t, ok, o]) => { localStorage.setItem(k, t); localStorage.setItem(ok, String(o)); },
    [TOKEN_KEY, made.director.token, ORG_KEY, made.org_id]);
  await page.goto(`${base}/app/coach.html`);

  // 3. Upload a badge through the dashboard: it goes on the website banner at once, nobody approves it.
  const dashboardHasBadgeCard = await page.locator('#badge-card').count();
  check(dashboardHasBadgeCard === 1, `${tag}: the badge card exists`);
  await page.locator('#wizard-skip').click({ timeout: 1500 }).catch(() => {});
  await page.locator('button[data-tab="settings"]').click();
  await page.locator('#badge-card').waitFor({ state: 'visible' });
  await page.setInputFiles('#badge-file', png);
  await page.waitForFunction(() => /is in the banner/i.test(document.getElementById('show-note')?.textContent || ''), null, { timeout: 15000 }).catch(() => {});
  check(await page.locator('#show-site').isChecked(), `${tag}: "Show my program on the website" is on, from the terms`);
  check(/is in the banner/i.test(await page.locator('#show-note').innerText()), `${tag}: it says the badge is in the banner`);
  check((await pub()).some((p) => p.name === name), `${tag}: it is public straight away, with no approval`);
  const mine = (await pub()).find((p) => p.name === name);
  check(mine && Object.keys(mine).sort().join() === 'logo,name,sport', `${tag}: the public list shows only name, sport and logo`);
  await page.locator('#badge-card').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, `${tag}-director-live.png`) });

  // 4. The director turns it off; it is gone at once. Turning it on again brings it back.
  await page.locator('#show-site').uncheck();
  await page.waitForFunction(() => /not shown/i.test(document.getElementById('show-note').textContent), null, { timeout: 10000 }).catch(() => {});
  check(!(await pub()).some((p) => p.name === name), `${tag}: turning it off removes it from the public list at once`);
  check(/not shown/i.test(await page.locator('#show-note').innerText()), `${tag}: and says so`);
  await page.locator('#show-site').check();
  await page.waitForFunction(() => /banner/i.test(document.getElementById('show-note').textContent), null, { timeout: 10000 }).catch(() => {});
  check((await pub()).some((p) => p.name === name), `${tag}: turning it back on shows it again`);

  // 5. The operator sees it on the banner list with no Approve button, and can take it down and put it back.
  const op = await (await browser.newContext(ctx)).newPage();
  await op.goto(`${base}/admin`);
  await op.fill('#key', OPKEY);
  await op.locator('#enter').click();
  await op.locator('[data-page="money"]').click({ timeout: 5000 }).catch(() => {});
  await op.locator('#wall-card').waitFor({ state: 'visible' });
  await op.waitForFunction((n) => document.getElementById('wall').innerText.includes(n), name, { timeout: 15000 });
  const row = op.locator('#wall .prog', { hasText: name });
  check(await row.locator('img').count() === 1, `${tag}: the operator sees the image`);
  check(/On the website/.test(await row.innerText()) && await row.getByRole('button', { name: 'Approve' }).count() === 0,
    `${tag}: listed as on the website, nothing to approve`);
  await op.locator('#wall-card').screenshot({ path: path.join(out, `${tag}-operator.png`) });
  await row.getByRole('button', { name: 'Take down' }).click();
  await op.waitForFunction((n) => /Taken down/.test(document.getElementById('wall').innerText), name, { timeout: 10000 }).catch(() => {});
  check(!(await pub()).some((p) => p.name === name), `${tag}: the operator taking it down removes it`);
  await op.locator('#wall .prog', { hasText: name }).getByRole('button', { name: 'Put back' }).click();
  await op.waitForTimeout(800);
  check((await pub()).some((p) => p.name === name), `${tag}: putting it back shows it again`);

  check(errors.length === 0, `${tag}: no script errors${errors.length ? ' ' + errors[0] : ''}`);
}
await browser.close();
console.log(bad ? `\n${bad} FAILED` : '\nall good');
process.exit(bad ? 1 : 0);
