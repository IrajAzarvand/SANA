import assert from 'node:assert/strict';
import test from 'node:test';
import { closeCounterClockwiseRing } from '../../../sana-map/src/providers/vehicleModelGeometry.js';

function signedArea(ring) {
  let twiceArea = 0;
  for (let index = 0; index < ring.length - 1; index += 1) {
    const current = ring[index];
    const next = ring[index + 1];
    twiceArea += current[0] * next[1] - next[0] * current[1];
  }
  return twiceArea / 2;
}

test('vehicle polygon helper closes and normalizes clockwise and counter-clockwise rings', () => {
  const counterClockwise = [[0, 0], [1, 0], [1, 1], [0, 1]];
  const clockwise = [[0, 0], [0, 1], [1, 1], [1, 0]];

  for (const source of [counterClockwise, clockwise]) {
    const result = closeCounterClockwiseRing(source);
    assert.deepEqual(result[0], result.at(-1), 'GeoJSON linear rings must be closed');
    assert.ok(signedArea(result) > 0, 'GeoJSON exterior rings must be counter-clockwise');
    assert.equal(source.length, 4, 'normalization must not mutate source shape definitions');
  }
});

test('vehicle polygon helper preserves already closed counter-clockwise rings', () => {
  const source = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]];
  assert.deepEqual(closeCounterClockwiseRing(source), source);
});
