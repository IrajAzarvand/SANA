import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getNextInstanceCapacity,
  getVehicleSpriteRotation,
  getVehicleSpriteWidth,
  interpolateHeading,
} from '../../../sana-map/src/providers/vehicle3DMath.js';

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

test('white sedan sprite nose aligns to north, east, south and west GPS headings', () => {
  const expected = [315, 45, 135, 225];
  [0, 90, 180, 270].forEach((heading, index) => {
    const actualDegrees = (getVehicleSpriteRotation(heading) * 180 / Math.PI + 360) % 360;
    assert.ok(Math.abs(actualDegrees - expected[index]) < 1e-10);
  });
});

test('white sedan sprite rotation normalizes out-of-range GPS headings', () => {
  assert.ok(Math.abs(getVehicleSpriteRotation(360) - getVehicleSpriteRotation(0)) < 1e-12);
  assert.ok(Math.abs(getVehicleSpriteRotation(-90) - getVehicleSpriteRotation(270)) < 1e-12);
});

test('white sedan sprite preserves the source artwork aspect ratio', () => {
  const width = getVehicleSpriteWidth(4.36, 160, 55);
  assert.ok(Math.abs(width - 1.49875) < 1e-12);
  assert.ok(Math.abs((4.36 / width) - (160 / 55)) < 1e-12);
});
