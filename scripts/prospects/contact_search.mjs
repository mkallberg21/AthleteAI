// Find each prospect's own website through a search engine, then read the contacts the club publishes itself.
//   node scripts/prospects/contact_search.mjs <targets.json> <results.jsonl>   (BRAVE=1, PASS2=1, READERS, MAX_READS)
// Engines are tried in order; one that shows a block, a CAPTCHA or junk is dropped for the rest of the run and never
// retried (no CAPTCHA solving, no address rotation). Resumable: clubs already in results.jsonl are skipped.
import { chromium } from 'playwright';
import { readFileSync, appendFileSync, existsSync } from 'node:fs';

const [targetsPath, outPath] = process.argv.slice(2);
const targets = JSON.parse(readFileSync(targetsPath, 'utf8'));
const done = new Set(existsSync(outPath) ? readFileSync(outPath, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l).id) : []);
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const BLOCK = /unusual traffic|captcha|not a robot|are you a human|verify you are|automated (queries|requests)|too many requests|temporarily suspended|access denied|security verification/i;

const ENGINES = [
  { name: 'dogpile', url: (q) => `https://www.dogpile.com/serp?q=${encodeURIComponent(q)}`, sel: 'a[class*="outline-serp-title"]' },
  { name: 'swisscows', url: (q) => `https://swisscows.com/en/web?query=${encodeURIComponent(q)}`, sel: 'article a[href^="http"], .web-results a[href^="http"]' },
  { name: 'qwant', url: (q) => `https://www.qwant.com/?q=${encodeURIComponent(q)}&t=web`, sel: '[data-testid="webResult"] a[href^="http"]' },
];
const dead = new Set();

// Directories, rankings, social and platforms that are not the club's own site.
const NOT_CLUB = /(^|\.)(facebook|instagram|twitter|x|linkedin|youtube|tiktok|pinterest|wikipedia|yelp|mapquest|google|bing|yahoo|duckduckgo|dogpile|apple|amazon|reddit|usarank|aau-rankings|perfectgame|myhockeyrankings|eliteprospects|cheertheory|usclublax|laxnumbers|gotsport|ecnl|ecnlgirls|ecnlboys|mlssoccer|usyouthsoccer|usasoccer|usavolleyball|aesvolleyball|advancedeventsystems|usaswimming|usatf|usagym|usagymnastics|varsity|varsitybrands|maxpreps|hudl|ncsasports|zoominfo|rocketreach|bizapedia|opencorporates|buzzfile|dnb|bbb|manta|indeed|glassdoor|nextdoor|tripadvisor|eventbrite|teamsideline|bluesombrero|playmetrics|topdrawersoccer|youthsoccerrankings|soccerwire|prepvolleyball|volleyballmag|threestepsports|3stepsports|insidelacrosse|lacrossemagazine|usalacrosse|d1nation|dancepreps|studiorank|startpage|swisscows|qwant|ecosia|thecircuithoops|fivetool|mohockeyyd|futurebuildersusa|sportsrecruits|fieldlevel|teamsnap|leaguelineup|tourneymachine|exposureevents|basketballexposure|usssa|usfastpitch|playnsports|nfhs|ussportscamps|activekids|active|groupon|sportsengineplay|mapquest|healthgrades|crunchbase|blogspot|medium)\.[a-z.]+$/i;

function tokens(name) {
  return name.toLowerCase().replace(/&/g, ' ').replace(/[^a-z0-9 ]+/g, ' ').split(/\s+/)
    .filter((w) => w && !['the', 'club', 'lc', 'fc', 'sc', 'inc', 'llc', 'of', 'and', 'academy', 'association', 'youth', 'athletics', 'sports', 'team', 'program', 'lacrosse', 'soccer', 'hockey', 'volleyball', 'basketball', 'baseball', 'softball', 'football', 'cheer', 'gymnastics', 'swim', 'swimming', 'track', 'tennis', 'rugby', 'dance'].includes(w));
}
const SPORT_WORD = { track: 'track club', swimming: 'swim team', cheer: 'cheer', gymnastics: 'gymnastics', hockey: 'hockey', volleyball: 'volleyball club', basketball: 'basketball', soccer: 'soccer club', lacrosse: 'lacrosse', baseball: 'baseball', softball: 'softball', football: 'youth football', tennis: 'tennis academy', rugby: 'rugby club', dance: 'dance studio' };

// PASS2=1: the second pass. Clubs whose site was found are read again, deeper (more pages, the usual contact paths
// even when not linked, more time for pages that draw themselves); clubs with no site found are searched once more,
// worded differently. Everything still comes only from the club's own site.
const PASS2 = !!process.env.PASS2;
const MAX_PAGES = PASS2 ? 9 : 5;
const COMMON = ['/contact', '/contact-us', '/about', '/about-us', '/staff', '/board', '/leadership', '/our-staff'];
function query(t) {
  const st = (t.states || '').split(',')[0].trim();
  if (PASS2) {
    const words = SPORT_WORD[t.sport] || t.sport;
    return `"${t.name.replace(/"/g, '')}" ${t.sport}${st && st.length === 2 ? ' ' + st : ''} ${/club|team|studio|academy/.test(words) ? '' : 'club'} official site`.replace(/\s+/g, ' ').trim();
  }
  const words = SPORT_WORD[t.sport] || t.sport;
  const has = t.name.toLowerCase().includes(words.split(' ')[0]);
  return `${t.name}${has ? '' : ' ' + words}${st && st.length === 2 ? ' ' + st : ''}`.replace(/\s+/g, ' ').trim();
}

function rawWords(name) {
  return name.toLowerCase().replace(/\(.*?\)/g, ' ').replace(/&/g, ' ').replace(/[^a-z0-9 ]+/g, ' ').split(/\s+/).filter(Boolean);
}
function nameTokens(name) {
  const tk = tokens(name);
  return tk.length ? tk : rawWords(name);   // "Cheer Athletics" is all generic words: use them all
}
function acronym(name) {
  const inParen = (name.match(/\(([^)]+)\)/) || [])[1];
  const words = rawWords(name).filter((w) => !['the', 'of', 'and'].includes(w));
  const a = words.map((w) => w[0]).join('');
  return a.length >= 3 ? a : '';
}
// How well a result's address matches the club. idx = its place among results that are not directories.
function score(t, href, title, idx) {
  let host;
  try { host = new URL(href).hostname.replace(/^www\./, ''); } catch { return -1; }
  if (NOT_CLUB.test(host) || /\.(edu|gov)$|k12\.|(rank|tournament|showcase|circuit|camps?)\w*\./.test(host)) return -1;
  const tk = nameTokens(t.name);
  if (!tk.length) return 0;
  const flat = host.replace(/[^a-z0-9]/g, '');
  // "Cheer Athletics – Plano" lives at cheerathletics.com: the generic words of the name, run together, count too.
  const phrase = rawWords(t.name).filter((w) => !tk.includes(w)).join('');
  const inHost = tk.filter((w) => (w.length >= 3 ? flat.includes(w) : flat.startsWith(w))).length
    || (phrase.length >= 8 && flat.includes(phrase) ? 1 : 0);
  const acr = acronym(t.name);
  const acrHit = acr && flat.startsWith(acr);
  const tl = (title || '').toLowerCase();
  const inTitle = tk.filter((w) => tl.includes(w)).length;
  const either = tk.filter((w) => flat.includes(w) || tl.includes(w)).length;
  // A name word in the address, and either two name words overall or a top-three result.
  // Or the club's initials opening the address (dvtfc.org for Diablo Valley Track & Field) near the top.
  const ok = (inHost && (either >= Math.min(2, tk.length) || idx < 3)) || (acrHit && idx < 5 && inTitle >= 1);
  if (!ok) return 0;
  let s = inHost * 3 + inTitle + (acrHit ? 2 : 0) - idx * 0.5;
  if (new URL(href).pathname.length <= 1) s += 1;
  return s;
}
export function _hostMatches(name, href) {
  try {
    const flat = new URL(href).hostname.replace(/^www\./, '').replace(/[^a-z0-9]/g, '');
    const acr = acronym(name);
    return nameTokens(name).some((w) => (w.length >= 3 ? flat.includes(w) : flat.startsWith(w))) || (acr && flat.startsWith(acr));
  } catch { return false; }
}

// BRAVE=1: search through the Brave Search API (a paid key the owner bought, read from a file outside every repo and
// never printed). No other engine is used then. A refused key, no credit left, or repeated failures stop the run.
const BRAVE_KEY_FILE = process.env.BRAVE_KEY_FILE || `${process.env.USERPROFILE || process.env.HOME}/.offdays/brave_api_key.txt`;
const BRAVE_KEY = process.env.BRAVE ? readFileSync(BRAVE_KEY_FILE, 'utf8').trim() : '';
let braveFails = 0;
export let braveCalls = 0;
async function braveSearch(q) {
  for (let attempt = 0; attempt < 4; attempt++) {
    let r;
    try {
      r = await fetch(`https://api.search.brave.com/res/v1/web/search?q=${encodeURIComponent(q)}&count=10&country=us`,
        { headers: { Accept: 'application/json', 'X-Subscription-Token': BRAVE_KEY } });
    } catch { await sleep(3000); continue; }
    braveCalls += 1;
    if (r.status === 429) { await sleep(2000 * (attempt + 1)); continue; }
    if (r.status === 401 || r.status === 402 || r.status === 403) {
      dead.add('brave'); console.log(`ENGINE brave refused us (HTTP ${r.status}: key or credit): stopping`); return null;
    }
    if (!r.ok) { await sleep(2000); continue; }
    braveFails = 0;
    const body = await r.json().catch(() => ({}));
    const res = ((body.web && body.web.results) || []).map((x) => [x.url, (x.title || '').slice(0, 120)]);
    return { engine: 'brave', results: res };
  }
  if (++braveFails >= 5) { dead.add('brave'); console.log('ENGINE brave keeps failing: stopping'); }
  return null;
}

async function search(ctx, q) {
  if (BRAVE_KEY) return dead.has('brave') ? null : braveSearch(q);
  for (const e of ENGINES) {
    if (dead.has(e.name)) continue;
    const p = await ctx.newPage();
    try {
      await p.goto(e.url(q), { waitUntil: 'domcontentloaded', timeout: 30000 });
      await p.waitForSelector(e.sel, { timeout: 8000 }).catch(() => {});
      if (!(await p.$(e.sel))) {  // the first page of a fresh session sometimes renders empty: one reload
        await p.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
        await p.waitForSelector(e.sel, { timeout: 8000 }).catch(() => {});
      }
      const txt = await p.innerText('body').catch(() => '');
      if (BLOCK.test(txt.slice(0, 3000))) { dead.add(e.name); console.log(`ENGINE ${e.name} blocked us: dropping it`); continue; }
      const res = await p.$$eval(e.sel, (as) => as.map((a) => [a.href, (a.innerText || '').trim().slice(0, 120)]));
      if (res.length) return { engine: e.name, results: res };
      // Nothing at all twice in a row from one engine counts as a block too.
      e.empty = (e.empty || 0) + 1;
      if (e.empty >= 3) { dead.add(e.name); console.log(`ENGINE ${e.name} returns nothing: dropping it`); }
    } catch (err) {
      e.errors = (e.errors || 0) + 1;
      if (e.errors >= 3) { dead.add(e.name); console.log(`ENGINE ${e.name} keeps failing: dropping it`); }
    } finally { await p.close(); }
  }
  return null;
}

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const PHONE = /(?:\+?1[\s.-]?)?\(?\b[2-9]\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b/g;
const JUNK_EMAIL = /(example\.|sentry|wixpress|godaddy|\.png|\.jpg|\.gif|\.webp|@2x|domain\.com|email\.com|yourname|name@|user@|test@|noreply|no-reply|privacy@|webmaster@|squarespace|sportngin|leagueapps|teamsnap|sportsengine)/i;
const TITLE = '(?:Executive|Club|Program|Technical|Managing|General|Athletic|Hockey|Soccer|Lacrosse|Volleyball|Basketball|Baseball|Softball|Gym|Studio|Cheer|Program|Founding)?\\s*(?:Director|President|Owner|Founder|Co-Founder)';
const NAME = "([A-Z][a-zA-Z'’.-]+(?:\\s(?:[A-Z]\\.\\s)?[A-Z][a-zA-Z'’-]+){1,2})";
const BEFORE = new RegExp(`${NAME}\\s*(?:[,|–—:-]|\\n)\\s*(?:\\n\\s*)?${TITLE}\\b`, 'g');
const AFTER = new RegExp(`\\b${TITLE}\\s*(?:[:|–—-]|\\n)\\s*(?:\\n\\s*)?${NAME}`, 'g');
const NOT_NAME = /\b(Sports|Co|Company|Group|Corp|Corporation|Dynamic|Foundation|Organization|Partners|Holdings|Enterprises|Services|Management|Media|Marketing|Development|Operations|Performance|Training|Athletic|Athletics|Contact|Us|Our|The|Club|Board|Directors?|Home|Team|Teams|Staff|About|Coaching|Coaches|Soccer|Hockey|Lacrosse|Volleyball|Basketball|Baseball|Softball|Football|Cheer|Gymnastics|Swim|Track|Dance|Tennis|Rugby|Academy|Program|Programs|Executive|Technical|Office|Email|Phone|Read|More|Meet|Welcome|Registration|Tryouts|News|Events|Elite|Youth|Girls|Boys|Field|Center|Association|League|Inc|Llc|North|South|East|West|United|Fc|Sc|Lc|Vice|Assistant|Head|Director|President|Owner|Founder|Bio|View|Learn|Click|Here|Join|Mission|Vision|Sponsors|Store|Shop|Calendar|Schedule|Copyright|Rights|Reserved|Privacy|Policy|Terms|Login|Sign|Facebook|Instagram)\b/;

function pickDirector(text) {
  const found = [];
  for (const re of [BEFORE, AFTER]) {
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text))) {
      const name = m[1].trim();
      if (NOT_NAME.test(name) || name.split(/\s+/).length < 2) continue;
      const role = (m[0].match(/(Executive|Club|Program|Technical|Managing|General|Athletic|Founding)?\s*(Director|President|Owner|Founder|Co-Founder)/) || [''])[0].trim();
      found.push({ name, role, rank: /Executive Director|Club Director|Program Director|Owner|President|Founder|^Director/.test(role) ? 0 : 1 });
    }
  }
  found.sort((a, b) => a.rank - b.rank);
  return found[0] || null;
}

function pickEmail(emails, host, director) {
  const list = [...new Set(emails.map((e) => e.toLowerCase().replace(/^mailto:/, '').split('?')[0]))].filter((e) => !JUNK_EMAIL.test(e) && e.length < 80);
  if (!list.length) return '';
  const base = host.replace(/^www\./, '').split('.').slice(-2).join('.');
  const last = director ? director.name.split(/\s+/).pop().toLowerCase() : '';
  const rank = (e) => (last && e.includes(last) ? 0 : /director|president|owner|exec/.test(e) ? 1 : e.endsWith('@' + base) && /^(info|contact|office|admin|hello|club)@/.test(e) ? 2 : e.endsWith('@' + base) ? 3 : 4);
  return list.sort((a, b) => rank(a) - rank(b))[0];
}

function cleanPhone(p) {
  const d = p.replace(/\D/g, '').replace(/^1(?=\d{10}$)/, '');
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : '';
}

async function readSite(ctx, home) {
  const pages = [];
  const p = await ctx.newPage();
  p.on('dialog', (d) => { d.dismiss().catch(() => {}); });
  const seen = new Set();
  async function visit(url) {
    if (seen.has(url) || pages.length >= MAX_PAGES) return null;
    seen.add(url);
    try {
      const r = await p.goto(url, { waitUntil: 'domcontentloaded', timeout: PASS2 ? 30000 : 20000 });
      if (!r || r.status() >= 400) return null;
      await p.waitForTimeout(PASS2 ? 2500 : 1200);
      const data = await p.evaluate(() => ({
        text: document.body ? document.body.innerText : '',
        mailto: [...document.querySelectorAll('a[href^="mailto:"]')].map((a) => a.getAttribute('href')),
        tel: [...document.querySelectorAll('a[href^="tel:"]')].map((a) => a.getAttribute('href')),
        links: [...document.querySelectorAll('a[href]')].map((a) => [a.href, (a.innerText || '').trim().toLowerCase()]),
      }));
      pages.push({ url: p.url(), ...data });
      return data;
    } catch { return null; }
  }
  const first = await visit(home);
  if (first) {
    const host = new URL(pages[0].url).hostname;
    const subs = first.links.filter(([h, t]) => {
      try { return new URL(h).hostname === host && /contact|about|staff|director|board|leadership|our-team|our team|who we are|administration|front office|coaches/.test(h.toLowerCase() + ' ' + t); } catch { return false; }
    }).map(([h]) => h.split('#')[0]);
    const order = [...new Set(subs)].sort((a, b) => (/contact|staff|director|board|leadership/.test(a) ? 0 : 1) - (/contact|staff|director|board|leadership/.test(b) ? 0 : 1));
    for (const u of order.slice(0, MAX_PAGES - 1)) await visit(u);
    if (PASS2) {
      const origin = new URL(pages[0].url).origin;
      for (const path of COMMON) await visit(origin + path);
    }
  }
  await p.close();
  return pages;
}

process.on('unhandledRejection', (e) => console.log(`skipped a site error: ${String(e && e.message || e).slice(0, 120)}`));
process.on('uncaughtException', (e) => console.log(`skipped a site error: ${String(e && e.message || e).slice(0, 120)}`));
const browser = await chromium.launch();
const ctx = await browser.newContext({ locale: 'en-US', userAgent: UA, viewport: { width: 1280, height: 900 } });
await ctx.route('**/*', (r) => (['image', 'media', 'font'].includes(r.request().resourceType()) ? r.abort() : r.continue()));

// Searches go one at a time, 4 to 7 s apart (same pace as before). Club sites are read three at a time: they are
// different hosts, each gets at most five pages.
const queue = [];
const MAX_READS = Number(process.env.MAX_READS) || 0;
const READERS = Math.max(1, Math.min(8, Number(process.env.READERS) || 3));
let stopping = false;
let searching = true;
let n = 0;

function siteOf(href) {
  try {
    const u = new URL(href);
    const labels = u.hostname.replace(/^www\./, '').split('.');
    const platform = /(sportngin|sportsengine|leagueapps|teamsnapsites|teamsnap|wixsite|squarespace|weebly|godaddysites|webflow|jerseywatch|demosphere|stacksports|bluesombrero|goalline|siplay|ezfacility)\./.test(u.hostname);
    const hostOut = !platform && labels.length > 2 ? labels.slice(-2).join('.') : u.hostname;
    return `${u.protocol}//${hostOut}/`;
  } catch { return href; }
}

async function searcher() {
  for (const t of targets) {
    if (stopping) break;
    if (done.has(t.id)) continue;
    if (PASS2 && t.website) { queue.push({ t, out: { id: t.id, name: t.name, sport: t.sport, states: t.states, engine: 'reread', confidence: 'listed', website: t.website } }); continue; }
    if (t.website && _hostMatches(t.name, t.website)) { queue.push({ t, out: { id: t.id, name: t.name, sport: t.sport, states: t.states, engine: 'known site', confidence: 'listed', website: t.website } }); continue; }
    if (process.env.NO_SEARCH) continue;   // sites-only pass: an engine has blocked us, so no searching at all
    if (BRAVE_KEY ? dead.has('brave') : dead.size === ENGINES.length) { console.log('EVERY ENGINE HAS BLOCKED US: stopping'); break; }
    while (queue.length > 12 && !stopping) await sleep(500);
    const q = query(t);
    const out = { id: t.id, name: t.name, sport: t.sport, states: t.states, query: q };
    const found = await search(ctx, q);
    if (!found && BRAVE_KEY && dead.has('brave')) break;   // stopped: leave this club for a later run
    if (!found) { out.status = 'no_search'; out.at = new Date().toISOString(); appendFileSync(outPath, JSON.stringify(out) + '\n'); }
    else {
      out.engine = found.engine;
      let idx = 0;
      const ranked = found.results.map(([h, title]) => {
        const s = score(t, h, title, idx);
        if (s >= 0) idx += 1;            // directories and social pages do not count toward a result's place
        return { h, title, s };
      }).filter((r) => r.s > 0).sort((a, b) => b.s - a.s);
      if (!ranked.length) {
        out.status = 'no_club_site'; out.top = found.results.slice(0, 3).map((r) => r[0]); out.at = new Date().toISOString();
        appendFileSync(outPath, JSON.stringify(out) + '\n');
      } else {
        const site = ranked[0].h;
        out.confidence = (() => { try { const f = new URL(site).hostname.replace(/[^a-z0-9]/g, ''); return nameTokens(t.name).every((w) => f.includes(w)) ? 'high' : 'medium'; } catch { return 'medium'; } })();
        out.website = siteOf(site);
        queue.push({ t, out });
      }
    }
    await sleep(BRAVE_KEY ? 1100 : (4000 + Math.random() * 3000) * (Number(process.env.PACE) || 1));   // PACE=2 is half speed: 8 to 14 s apart
  }
  searching = false;
}

async function reader() {
  for (;;) {
    if (stopping) return;
    const job = queue.shift();
    if (!job) { if (!searching) return; await sleep(300); continue; }
    const { t, out } = job;
    const pages = (await Promise.race([readSite(ctx, out.website), sleep(240000).then(() => null)])) || [];
    const text = pages.map((p) => p.text).join('\n');
    const director = pickDirector(text);
    const host = (() => { try { return new URL(pages[0]?.url || out.website).hostname; } catch { return ''; } })();
    const email = pickEmail([...pages.flatMap((p) => p.mailto), ...(text.match(EMAIL) || [])], host, director);
    const tel = pages.flatMap((p) => p.tel).map((h) => { try { return cleanPhone(decodeURIComponent(h.replace(/^tel:/, ''))); } catch { return ''; } }).find(Boolean)
      || (text.match(PHONE) || []).map(cleanPhone).find(Boolean) || '';
    Object.assign(out, { status: pages.length ? 'read' : 'site_unreachable', director: director?.name || '', director_role: director?.role || '', email, phone: tel,
      sources: pages.map((p) => p.url), at: new Date().toISOString() });
    appendFileSync(outPath, JSON.stringify(out) + '\n');
    n += 1;
    if (MAX_READS && n >= MAX_READS) { stopping = true; }
    if (n % 25 === 0) console.log(`${new Date().toISOString()} ${n} read; last ${t.sport} ${t.name} | ${out.director} | ${email}`);
  }
}

await Promise.all([searcher(), ...Array.from({ length: READERS }, reader)]);
// Closing the browser once hung for an hour (a site's dialog). Give it 20 s, then leave anyway: the bat starts fresh.
await Promise.race([browser.close().catch(() => {}), sleep(20000)]);
if (stopping) { console.log(`paused after ${n} clubs for a fresh browser`); process.exit(3); }
process.exit(0);
console.log('finished; engines dropped:', [...dead].join(', ') || 'none', BRAVE_KEY ? `| brave requests: ${braveCalls}` : '');
