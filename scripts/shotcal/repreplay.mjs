/**
 * Replay labeled training clips through the production POSE rep counter.
 *
 * For every clip in labels.csv: the landmarks `extract.py` produced are pushed,
 * frame by frame, into the same `RepCounter` `capture.html` builds for that
 * drill. Prints what the app would have recorded next to the label, plus the
 * signal's range per clip so a miscount can be traced to a threshold instead
 * of guessed at. Pose only: none of the general drills here carry a sound spec.
 *
 *   node scripts/shotcal/repreplay.mjs --specs specs.json --labels labels.csv \
 *        --in <extracted dir> [--out replayed.json] [--sweep]
 *
 * --sweep re-runs each drill with its two thresholds moved, one at a time, and
 * reports the setting that gets the most clips exactly right. It never writes a
 * threshold anywhere; offdays/calibration.py's floor (6 clips of real athletes
 * per drill) decides when a sweep result is allowed to become a change.
 *
 * Reads landmarks only. The clips themselves never enter this repository.
 */
import { readFileSync, existsSync, writeFileSync } from 'node:fs';
import { join, basename } from 'node:path';
import { RepCounter, computeSignal } from '../../offdays/web/static/counter.js';

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : fallback;
}
const specs = JSON.parse(readFileSync(arg('specs'), 'utf8'));
const byKey = new Map((Array.isArray(specs) ? specs : specs.drills).map((d) => [d.key, d]));
const inDir = arg('in');
const outPath = arg('out', null);
const sweep = process.argv.includes('--sweep');

/**
 * One CSV line into fields. Quoted fields may hold commas and doubled quotes:
 * the form notes are free text ("decent, could go lower on squat"), and a plain
 * split on commas shifted every later column, file name included.
 */
export function csvFields(line) {
  const out = [];
  let cur = '';
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quoted) {
      if (ch === '"' && line[i + 1] === '"') { cur += '"'; i += 1; }
      else if (ch === '"') quoted = false;
      else cur += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { out.push(cur); cur = ''; }
    else cur += ch;
  }
  out.push(cur);
  return out;
}

const [head, ...rows] = readFileSync(arg('labels'), 'utf8').trim().split(/\r?\n/);
const cols = csvFields(head);
const labels = rows.filter((r) => r.trim()).map((r) => {
  const v = csvFields(r);
  return Object.fromEntries(cols.map((c, i) => [c, v[i]]));
});

/**
 * The camera placement the drill's own setup hint asks for: 'side', 'front' or
 * 'any'. A clip filmed from somewhere else is still replayed, but it is not
 * evidence about a threshold: a knee angle seen from the front does not open
 * and close, whatever the number is set to.
 */
export function placement(hint = '') {
  const h = hint.toLowerCase();
  if (/side-on|side on/.test(h)) return 'side';
  if (/head-on|facing you|square in front|in front of|front-on/.test(h)) return 'front';
  return 'any';
}

function run(drill, frames) {
  const c = new RepCounter(drill);
  for (const f of frames) if (f.landmarks) c.push(f.landmarks, f.t_ms);
  return c;
}
function pct(a, p) {
  if (!a.length) return null;
  const s = [...a].sort((x, y) => x - y);
  return s[Math.min(s.length - 1, Math.floor(p * s.length))];
}
const r2 = (x) => (x === null || x === undefined ? null : Math.round(x * 100) / 100);

const results = [];
for (const L of labels) {
  const stem = basename(L.file).replace(/\.[^.]+$/, '');
  const lm = join(inDir, `${stem}.landmarks.json`);
  const drill = byKey.get(L.key);
  if (!drill) { results.push({ ...L, stem, status: 'no such drill in the catalog' }); continue; }
  if (!existsSync(lm)) { results.push({ ...L, stem, status: 'not extracted yet' }); continue; }
  const frames = JSON.parse(readFileSync(lm, 'utf8'));
  const c = run(drill, frames);
  const sig = frames.filter((f) => f.landmarks).map((f) => computeSignal(f.landmarks, drill)).filter((x) => Number.isFinite(x));
  const hold = drill.metric === 'hold';
  const truth = Number(L.reps);
  const got = hold ? Math.round(c.holdMs / 1000) : c.count;
  const wants = placement(drill.setup_hint);
  results.push({
    date: L.date, person: L.person, key: L.key, angle: L.angle, form: L.form, stem,
    placement: wants, supported: wants === 'any' || wants === L.angle,
    metric: hold ? 'seconds held' : 'reps',
    truth, got, error: got - truth,
    frames: frames.length, pose_frames: sig.length,
    too_fast: c.tooFast, too_slow: c.tooSlow,
    confidence: r2(c.meanConfidence),
    signal: { p05: r2(pct(sig, 0.05)), p50: r2(pct(sig, 0.5)), p95: r2(pct(sig, 0.95)) },
    thresholds: { down: drill.counter.down_threshold, up: drill.counter.up_threshold },
    status: 'replayed',
  });
}

const done = results.filter((r) => r.status === 'replayed');
console.log('drill                 angle  person  label   app  err  pose%  conf  signal p5/p50/p95      thresholds   dropped(fast/slow)  placement');
for (const r of results) {
  if (r.status !== 'replayed') { console.log(`${r.key.padEnd(21)} ${String(r.angle).padEnd(6)} ${r.person}     ${r.status}`); continue; }
  const unit = r.metric === 'reps' ? '' : 's';
  console.log(`${r.key.padEnd(21)} ${r.angle.padEnd(6)} ${r.person}     ${(r.truth + unit).padStart(5)} ${(r.got + unit).padStart(5)} ${String(r.error >= 0 ? '+' + r.error : r.error).padStart(4)}  `
    + `${String(Math.round((100 * r.pose_frames) / Math.max(1, r.frames))).padStart(4)}%  ${String(r.confidence).padStart(4)}  `
    + `${[r.signal.p05, r.signal.p50, r.signal.p95].join(' / ').padEnd(22)} ${(r.thresholds.down + '/' + r.thresholds.up).padEnd(12)} ${(r.too_fast + '/' + r.too_slow).padEnd(18)}  `
    + (r.supported ? 'as the drill asks' : `not the drill's angle (asks ${r.placement})`));
}
const exact = done.filter((r) => r.error === 0).length;
const close = done.filter((r) => Math.abs(r.error) <= Math.max(1, Math.round(0.1 * r.truth))).length;
console.log(`\n${done.length} clips replayed: ${exact} exact, ${close} within 10% (or 1).`);
const ok = done.filter((r) => r.supported);
const okExact = ok.filter((r) => r.error === 0).length;
const okClose = ok.filter((r) => Math.abs(r.error) <= Math.max(1, Math.round(0.1 * r.truth))).length;
console.log(`${ok.length} of them filmed from the angle the drill asks for: ${okExact} exact, ${okClose} within 10% (or 1).`);

let sweeps = [];
if (sweep) {
  const drills = [...new Set(done.filter((r) => r.supported).map((r) => r.key))];
  for (const key of drills) {
    const base = byKey.get(key);
    const clips = done.filter((r) => r.key === key && r.supported).map((r) => ({ r, frames: JSON.parse(readFileSync(join(inDir, `${r.stem}.landmarks.json`), 'utf8')) }));
    const { down_threshold: d0, up_threshold: u0 } = base.counter;
    const span = Math.abs(u0 - d0);
    const tries = [];
    for (const which of ['down_threshold', 'up_threshold']) {
      for (const f of [-0.3, -0.2, -0.1, -0.05, 0, 0.05, 0.1, 0.2, 0.3]) {
        const v = Math.round((base.counter[which] + f * span) * 1000) / 1000;
        const spec = { ...base, counter: { ...base.counter, [which]: v } };
        let ex = 0; let abs = 0;
        for (const { r, frames } of clips) {
          const c = run(spec, frames);
          const got = base.metric === 'hold' ? Math.round(c.holdMs / 1000) : c.count;
          if (got === r.truth) ex += 1;
          abs += Math.abs(got - r.truth);
        }
        tries.push({ which, value: v, exact: ex, abs_err: abs, shipped: f === 0 });
      }
    }
    const shipped = tries.find((t) => t.shipped);
    const best = [...tries].sort((a, b) => b.exact - a.exact || a.abs_err - b.abs_err)[0];
    const floor = clips.length >= 6;
    sweeps.push({ key, clips: clips.length, floor_met: floor, shipped: { down: d0, up: u0, exact: shipped.exact, abs_err: shipped.abs_err }, best });
    const better = best.exact > shipped.exact || best.abs_err < shipped.abs_err;
    console.log(`sweep ${key.padEnd(20)} ${clips.length} clip(s): shipped ${shipped.exact} exact, |err| ${shipped.abs_err}`
      + (better ? `  | best ${best.which}=${best.value}: ${best.exact} exact, |err| ${best.abs_err}` : '  | no single-threshold move does better')
      + (floor ? '' : `  (under the 6-clip floor: a lead, not a change)`));
  }
}

if (outPath) writeFileSync(outPath, JSON.stringify({ results, sweeps }, null, 1));
