/**
 * Bounds count every landing, not every pair of landings.
 *
 * A lateral bound lands on the right leg, then the left. The ankle-against-ankle
 * signal swings to one end and then the other, and each end is a landing. The
 * default counter needs a full there-and-back to fire once, so on the first
 * labeled clips it counted 10 of 20 lateral bounds and 3 of 12 skater bounds:
 * exactly the shape of a counting rule, not of a threshold. `counts_both_ways`
 * makes each end a rep.
 */
import assert from 'node:assert';
import { test } from 'node:test';
import { RepCounter, LANDMARKS } from '../../offdays/web/static/counter.js';
import { SPECS } from './specs.mjs';

const IDX = Object.fromEntries(LANDMARKS.map((n, i) => [n, i]));
const TORSO = 0.25;
const spec = (key) => SPECS.find((d) => d.key === key);

/** Standing figure with the left ankle `v` torso lengths above the right. */
function frame(v) {
  const p = LANDMARKS.map(() => ({ x: 0.5, y: 0.5, z: 0, visibility: 0.95 }));
  p[IDX.left_shoulder] = { x: 0.45, y: 0.35, z: 0, visibility: 0.95 };
  p[IDX.right_shoulder] = { x: 0.55, y: 0.35, z: 0, visibility: 0.95 };
  p[IDX.left_hip] = { x: 0.46, y: 0.60, z: 0, visibility: 0.95 };
  p[IDX.right_hip] = { x: 0.54, y: 0.60, z: 0, visibility: 0.95 };
  p[IDX.left_ankle] = { x: 0.46, y: 0.95 - v * TORSO, z: 0, visibility: 0.95 };
  p[IDX.right_ankle] = { x: 0.54, y: 0.95, z: 0, visibility: 0.95 };
  p[IDX.nose] = { x: 0.50, y: 0.22, z: 0, visibility: 0.95 };
  return p;
}

/**
 * Drive `landings` landings, alternating sides, each `ms` long, reaching
 * +-`amp` at the end of the swing. Starts on the right leg, the way an athlete
 * steps into the first bound; that start is a position, not a landing.
 */
function bound(counter, { landings, amp, ms, t0 = 0, startSide = 1 }) {
  const fps = 30;
  const per = Math.round((ms / 1000) * fps);
  let t = t0;
  let side = startSide;
  for (let f = 0; f < per; f += 1) { counter.push(frame(side * amp), t); t += 1000 / fps; }
  for (let l = 0; l < landings; l += 1) {
    side = -side;
    for (let f = 0; f < per; f += 1) {
      // Swing from the other end to this one, then hold the landing.
      const k = Math.min(1, f / (per * 0.6));
      counter.push(frame(side * amp * (2 * k - 1)), t);
      t += 1000 / fps;
    }
  }
  return t;
}

for (const key of ['gen_lateral_bound', 'gen_skater_bound']) {
  const d = spec(key);

  test(`${key} counts both ways`, () => {
    assert.equal(d.counter.counts_both_ways, true);
  });

  test(`${key}: every landing is one rep`, () => {
    const c = new RepCounter(d);
    const amp = d.counter.up_threshold * 1.6;
    bound(c, { landings: 12, amp, ms: Math.max(900, d.counter.min_rep_ms * 1.4) });
    assert.equal(c.count, 12, `${key} counted ${c.count} of 12 landings`);
  });

  test(`${key}: the leg each landing is on is recorded, and alternates`, () => {
    const c = new RepCounter(d);
    const amp = d.counter.up_threshold * 1.6;
    bound(c, { landings: 10, amp, ms: Math.max(900, d.counter.min_rep_ms * 1.4) });
    const hands = c.reps.map((r) => r.hand);
    assert.deepEqual(c.handCounts(), { left: 5, right: 5 });
    for (let i = 1; i < hands.length; i += 1) assert.notEqual(hands[i], hands[i - 1]);
    // Started on the right, so the first landing is on the left.
    assert.equal(hands[0], 'left');
  });

  test(`${key}: a swing that never reaches the line on one side is not a landing there`, () => {
    // Bounding hard to the right and only shuffling back to the left: the
    // shuffles must not count, and nor may the right side count twice.
    const c = new RepCounter(d);
    const big = d.counter.up_threshold * 1.6;
    const small = d.counter.up_threshold * 0.5;
    const fps = 30; let t = 0;
    const per = Math.round(Math.max(0.9, d.counter.min_rep_ms / 700) * fps);
    for (let l = 0; l < 8; l += 1) {
      const target = l % 2 === 0 ? -small : big;
      for (let f = 0; f < per; f += 1) { c.push(frame(target), t); t += 1000 / fps; }
    }
    assert.equal(c.count, 0, `${key} counted ${c.count} with one side never landing`);
  });

  test(`${key}: a pause restarts the count without inventing a landing`, () => {
    const c = new RepCounter(d);
    const amp = d.counter.up_threshold * 1.6;
    const ms = Math.max(900, d.counter.min_rep_ms * 1.4);
    let t = bound(c, { landings: 4, amp, ms });
    // Stand on the last leg far longer than any landing takes.
    const still = c.reps.at(-1).hand === 'left' ? -amp : amp;
    for (let f = 0; f < 30 * (d.counter.max_rep_ms / 1000 + 2); f += 1) { c.push(frame(still), t); t += 1000 / 30; }
    bound(c, { landings: 4, amp, ms, t0: t, startSide: still > 0 ? 1 : -1 });
    assert.equal(c.count, 8);
  });
}

test('a drill that does not count both ways still needs the full cycle', () => {
  // The same signal, one-way machine: one rep per there-and-back. Guards the
  // default from being changed under every other drill.
  const d = spec('gen_lateral_bound');
  const oneWay = { ...d, counter: { ...d.counter, counts_both_ways: false } };
  const c = new RepCounter(oneWay);
  bound(c, { landings: 12, amp: d.counter.up_threshold * 1.6, ms: 900 });
  assert.equal(c.count, 6);
});

test('only the bounds count both ways', () => {
  const both = SPECS.filter((d) => d.counter && d.counter.counts_both_ways).map((d) => d.key).sort();
  assert.deepEqual(both, ['gen_lateral_bound', 'gen_skater_bound']);
});
