/**
 * Where the phone goes, read once from the drill's own setup words.
 *
 * The capture screen shows it before the camera starts and the calibration
 * bench uses it to decide whether a clip was filmed the way the drill asks.
 */
import assert from 'node:assert';
import { test } from 'node:test';
import { cameraAngle } from '../../offdays/web/static/counter.js';
import { SPECS } from './specs.mjs';

const at = (setup_hint) => cameraAngle({ setup_hint });

test('the wordings in use read the way they are meant', () => {
  assert.equal(at('Side-on to the phone so the knee bend is visible.'), 'side');
  assert.equal(at('Side-on, full body in frame at the top of the jump.'), 'side');
  assert.equal(at('Head-on to the phone with room to bound both directions.'), 'front');
  assert.equal(at('Phone low and square to you.'), 'front');
  assert.equal(at('Prop the phone up so it can see your hands and the floor. Any angle.'), 'any');
  assert.equal(at(''), 'any');
  assert.equal(cameraAngle(null), 'any');
});

test('side-on wins when a hint mentions both', () => {
  assert.equal(at('Side-on, not head-on.'), 'side');
});

test('the side plank is filmed side-on', () => {
  assert.equal(cameraAngle(SPECS.find((d) => d.key === 'gen_side_plank')), 'side');
});

test('every drill reads as one of the three', () => {
  for (const d of SPECS) assert.ok(['side', 'front', 'any'].includes(cameraAngle(d)), d.key);
});
