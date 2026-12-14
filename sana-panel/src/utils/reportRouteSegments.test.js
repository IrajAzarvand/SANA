import test from 'node:test';
import assert from 'node:assert/strict';
import { buildReportRouteSegments } from './reportRouteSegments.js';

function point(id, minute, latitude, longitude, speed = 30) {
  return {
    id,
    device_time: `2026-12-01T10:${String(minute).padStart(2, '0')}:00Z`,
    latitude,
    longitude,
    speed,
  };
}

test('joins contiguous realistic points in the same speed band', () => {
  const segments = buildReportRouteSegments([
    point(1, 0, 35, 51),
    point(2, 1, 35.001, 51.001),
    point(3, 2, 35.002, 51.002),
  ]);

  assert.equal(segments.length, 1);
  assert.equal(segments[0].speedBand, '20-40');
  assert.equal(segments[0].coordinates.length, 3);
});

test('breaks route geometry across telemetry gaps longer than ten minutes', () => {
  const segments = buildReportRouteSegments([
    point(1, 0, 35, 51),
    point(2, 1, 35.001, 51.001),
    point(3, 20, 35.002, 51.002),
    point(4, 21, 35.003, 51.003),
  ]);

  assert.equal(segments.length, 2);
  assert.deepEqual(segments.map((segment) => segment.coordinates.length), [2, 2]);
});

test('breaks route geometry across physically impossible jumps', () => {
  const segments = buildReportRouteSegments([
    point(1, 0, 35, 51),
    point(2, 1, 35, 52),
    point(3, 2, 35, 52.001),
  ]);

  assert.equal(segments.length, 1);
  assert.deepEqual(segments[0].coordinates, [[35, 52], [35, 52.001]]);
});

test('does not bridge across a point with invalid coordinates', () => {
  const segments = buildReportRouteSegments([
    point(1, 0, 35, 51),
    point(2, 1, null, null),
    point(3, 2, 35.002, 51.002),
    point(4, 3, 35.003, 51.003),
  ]);

  assert.equal(segments.length, 1);
  assert.deepEqual(segments[0].coordinates, [[35.002, 51.002], [35.003, 51.003]]);
});

test('starts a new segment when the speed color band changes', () => {
  const segments = buildReportRouteSegments([
    point(1, 0, 35, 51, 15),
    point(2, 1, 35.001, 51.001, 25),
    point(3, 2, 35.002, 51.002, 25),
  ]);

  assert.equal(segments.length, 2);
  assert.deepEqual(segments.map((segment) => segment.speedBand), ['20-40', '20-40']);
  assert.deepEqual(segments.map((segment) => segment.coordinates.length), [2, 2]);
});
