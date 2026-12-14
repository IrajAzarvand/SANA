import test from 'node:test';
import assert from 'node:assert/strict';
import { buildReportRouteSegments, prepareReportHistoryPoints } from './reportRouteSegments.js';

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
    point(1, 0, 35, 51, 25),
    point(2, 1, 35.001, 51.001, 15),
    point(3, 2, 35.002, 51.002, 25),
  ]);

  assert.equal(segments.length, 2);
  assert.deepEqual(segments.map((segment) => segment.speedBand), ['0-20', '20-40']);
  assert.deepEqual(segments.map((segment) => segment.coordinates.length), [2, 2]);
});

test('history preparation preserves invalid telemetry as route breaks but excludes it from playback', () => {
  const prepared = prepareReportHistoryPoints([
    point(1, 0, 35, 51),
    point(2, 1, null, null),
    point(3, 2, 35.002, 51.002),
    point(4, 3, 35.003, 51.003),
  ]);

  assert.deepEqual(prepared.routePoints.map((item) => item.id), [1, 2, 3, 4]);
  assert.deepEqual(prepared.playbackPoints.map((item) => item.id), [1, 3, 4]);
  assert.deepEqual(
    buildReportRouteSegments(prepared.routePoints).map((segment) => segment.coordinates),
    [[[35.002, 51.002], [35.003, 51.003]]],
  );
});


test('sanitized invalid GPS break markers never enter playback points', () => {
  const prepared = prepareReportHistoryPoints([
    { ...point(10, 0, 35, 51), gps_valid: true },
    {
      id: 11,
      device_time: '2026-12-01T10:01:00Z',
      gps_valid: false,
      // Defensive coverage: an invalid flag must break geometry even if an
      // upstream source accidentally includes numeric coordinates.
      latitude: 35.001,
      longitude: 51.001,
    },
    { ...point(12, 2, 35.002, 51.002), gps_valid: true },
    { ...point(13, 3, 35.003, 51.003), gps_valid: true },
  ]);

  assert.deepEqual(prepared.routePoints.map((item) => item.id), [10, 11, 12, 13]);
  assert.deepEqual(prepared.playbackPoints.map((item) => item.id), [10, 12, 13]);
  assert.deepEqual(
    buildReportRouteSegments(prepared.routePoints).map((segment) => segment.coordinates),
    [[[35.002, 51.002], [35.003, 51.003]]],
  );
});
