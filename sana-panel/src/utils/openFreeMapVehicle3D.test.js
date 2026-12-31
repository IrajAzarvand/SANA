import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getDirectionalArrowRotation,
  getDirectionalArrowScale,
  getNextInstanceCapacity,
  interpolateHeading,
} from '../../../sana-map/src/providers/vehicle3DMath.js';

test('directional arrow heading interpolation takes the shortest path across north', () => {
  assert.equal(interpolateHeading(350, 10, 0.5), 0);
  assert.equal(interpolateHeading(10, 350, 0.5), 0);
});

test('directional arrow heading interpolation clamps progress and normalizes angles', () => {
  assert.equal(interpolateHeading(725, -10, 0), 5);
  assert.equal(interpolateHeading(725, -10, 1), 350);
  assert.equal(interpolateHeading(0, 180, 0.5), 270);
});

test('directional arrow points north, east, south and west for cardinal GPS headings', () => {
  const expected = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  [0, 90, 180, 270].forEach((heading, index) => {
    const rotation = getDirectionalArrowRotation(heading);
    const x = Math.sin(rotation);
    const y = -Math.cos(rotation);
    assert.ok(Math.abs(x - expected[index][0]) < 1e-10);
    assert.ok(Math.abs(y - expected[index][1]) < 1e-10);
  });
});

test('directional arrow rotation normalizes out-of-range GPS headings', () => {
  assert.ok(Math.abs(getDirectionalArrowRotation(360) - getDirectionalArrowRotation(0)) < 1e-12);
  assert.ok(Math.abs(getDirectionalArrowRotation(-90) - getDirectionalArrowRotation(270)) < 1e-12);
});

test('directional arrow remains legible at the same screen size across zoom levels', () => {
  [10, 12, 14, 16, 18, 20].forEach((zoom) => {
    const scale = getDirectionalArrowScale(zoom, 1.64, 38);
    const renderedLength = scale * 1.64 * 512 * (2 ** zoom);
    assert.ok(Math.abs(renderedLength - 38) < 1e-10);
  });
});

test('directional arrow scale rejects invalid dimensions and targets', () => {
  assert.equal(getDirectionalArrowScale(14, 0, 38), 0);
  assert.equal(getDirectionalArrowScale(14, 1.64, 0), 0);
  assert.equal(getDirectionalArrowScale(Number.NaN, 1.64, 38), 0);
});

test('3D marker instance capacity grows geometrically beyond the initial allocation', () => {
  assert.equal(getNextInstanceCapacity(32, 32), 32);
  assert.equal(getNextInstanceCapacity(32, 33), 64);
  assert.equal(getNextInstanceCapacity(1000, 1001), 2000);
  assert.equal(getNextInstanceCapacity(2048, 5000), 8192);
});
