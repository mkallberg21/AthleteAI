// Composes captioned store screenshots and the Play feature graphic from raw app shots.
//   node scripts/ui/store-compose.mjs <raw-dir> <out-dir> <W> <H>
import { chromium } from 'playwright';
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const [raw, out, W, H] = process.argv.slice(2);
const w = Number(W), h = Number(H);
const S = fileURLToPath(new URL('../../offdays/web/static', import.meta.url));
mkdirSync(out, { recursive: true });
const b64 = (p) => readFileSync(p).toString('base64');
const font = (f) => `url(data:font/woff2;base64,${b64(`${S}/fonts/${f}`)}) format('woff2')`;
const FONTS = `@font-face{font-family:BC;font-weight:700;src:${font('barlow-condensed-700-latin.woff2')}}
@font-face{font-family:IN;font-weight:500;src:${font('inter-500-latin.woff2')}}`;
const LOGO = `data:image/png;base64,${b64(`${S}/offdays-lockup.png`)}`;

const SHOTS = [
  ['lacrosse', 'athlete-top', 'LACROSSE', 'Prop your phone up.<br>It counts your reps.'],
  ['soccer', 'athlete-top', 'SOCCER', 'Drills built<br>for your sport'],
  ['basketball', 'athlete-top', 'BASKETBALL', 'It even knows which<br>hand is working'],
  ['volleyball', 'athlete-top', 'VOLLEYBALL', 'Your coach sees<br>the work you put in'],
  ['softball', 'athlete-top', 'SOFTBALL', 'Training amounts<br>set for your age'],
  ['hockey', 'athlete-challenges', 'HOCKEY', 'Weekly challenges<br>and team goals'],
  ['cheer', 'athlete-top', 'CHEER, DANCE, GYMNASTICS', 'Every rep counted.<br>Never judged on looks.'],
  ['football', 'parent-top', 'FOR PARENTS', 'You decide.<br>Video stays on the phone.'],
];

const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
const p = await ctx.newPage();
const top = Math.round(Math.min(h * 0.225, w * 0.40));
const shotH = h - top - Math.round(h * 0.035);
for (const [i, [sport, name, tag, head]] of SHOTS.entries()) {
  const img = `data:image/png;base64,${b64(`${raw}/${sport}/${name}.png`)}`;
  await p.setContent(`<html><head><style>${FONTS}
  html,body{margin:0;width:${w}px;height:${h}px;overflow:hidden;background:radial-gradient(120% 70% at 50% 0%,#12325a 0%,#0b1a2c 45%,#0A0A0B 100%);}
  .cap{position:absolute;left:0;right:0;top:${Math.round(h * 0.035)}px;text-align:center;padding:0 ${Math.round(w * 0.07)}px;}
  .tag{display:inline-block;font:500 ${Math.round(w * 0.026)}px IN;letter-spacing:.14em;color:#7cc4ff;border:2px solid #1f5c99;border-radius:999px;padding:${Math.round(w * 0.009)}px ${Math.round(w * 0.03)}px;}
  h1{font:700 ${Math.round(w * 0.068)}px/1.05 BC;color:#fff;margin:${Math.round(h * 0.018)}px 0 0;}
  .ph{position:absolute;top:${top}px;left:50%;transform:translateX(-50%);height:${shotH}px;border-radius:${Math.round(w * 0.045)}px;
      border:${Math.max(4, Math.round(w * 0.008))}px solid #24364d;box-shadow:0 30px 80px rgba(0,0,0,.6);overflow:hidden;}
  .ph img{height:100%;display:block}
  </style></head><body><div class="cap"><span class="tag">${tag}</span><h1>${head}</h1></div>
  <div class="ph"><img src="${img}"></div></body></html>`);
  await p.waitForTimeout(150);
  await p.screenshot({ path: `${out}/${i + 1}-${sport}-${name}.png` });
}
if (process.env.FEATURE) {
  const fp = await b.newPage({ viewport: { width: 1024, height: 500 } });
  const sports = ['Lacrosse','Soccer','Basketball','Volleyball','Softball','Baseball','Hockey','Football','Cheer','Dance','Gymnastics','Swimming','Track & Field','Tennis','and more'];
  await fp.setContent(`<html><head><style>${FONTS}
  html,body{margin:0;width:1024px;height:500px;overflow:hidden;background:radial-gradient(90% 120% at 20% 0%,#12325a 0%,#0b1a2c 50%,#0A0A0B 100%);}
  .l{position:absolute;left:64px;top:70px;height:92px}
  h1{position:absolute;left:64px;top:190px;margin:0;font:700 74px/1 BC;color:#fff}
  p{position:absolute;left:64px;top:282px;margin:0;font:500 26px IN;color:#9fb3c8}
  .s{position:absolute;left:64px;right:64px;top:352px;display:flex;flex-wrap:wrap;gap:10px}
  .s span{font:500 19px IN;color:#7cc4ff;border:2px solid #1f5c99;border-radius:999px;padding:5px 14px}
  </style></head><body><img class="l" src="${LOGO}"><h1>Count your reps. Get credit.</h1>
  <p>Prop your phone up, pick a drill, and it counts. Your coach sees the work.</p>
  <div class="s">${sports.map((x) => `<span>${x}</span>`).join('')}</div></body></html>`);
  await fp.waitForTimeout(200);
  await fp.screenshot({ path: `${out}/feature-graphic-1024x500.png` });
}
await b.close();
console.log('composed', SHOTS.length);
