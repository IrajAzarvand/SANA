import assert from 'node:assert/strict';
import test from 'node:test';
import { getNextInstanceCapacity, interpolateHeading } from '../../../sana-map/src/providers/vehicle3DMath.js';

test('3D vehicle heading interpolation takes the shortest path across north', () => {
  assert.equal(interpolateHeading(350, 10, 0.5), 0);
  assert.equal(interpolateHeading(10, 350, 0.5), 0);
});

test('3D vehicle heading interpolation clamps progress and normalizes angles', () => {
  assert.equal(interpolateHeading(725, -10, 0), 5);
  assert.equal(interpolateHeading(725, -10, 1), 350);
  assert.equal(interpolateHeading(0, 180, 0.5), 270);
});

test('3D vehicle instance capacity grows geometrically beyond the initial allocation', () => {
  assert.equal(getNextInstanceCapacity(32, 32), 32);
  assert.equal(getNextInstanceCapacity(32, 33), 64);
  assert.equal(getNextInstanceCapacity(1000, 1001), 2000);
  assert.equal(getNextInstanceCapacity(2048, 5000), 8192);
});
