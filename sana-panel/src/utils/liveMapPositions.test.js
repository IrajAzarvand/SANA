import assert from 'node:assert/strict';
import test from 'node:test';

import { getLiveMapAnimationDuration, mergeLiveMapPositions } from './liveMapPositions.js';
import { animateLeafletMarker, decodeValhallaPolyline, interpolateAlongPath } from '../../../sana-map/src/markerAnimation.js';

const freshPosition = {
  device_id: 33,
  latitude: 36.1,
  longitude: 49.2,
  has_position: true,
  position_is_current: true,
  gps_fix_status: 'current',
  device_time: '2026-12-24T10:00:00Z',
  connection_status: 'online',
  status: 'moving',
  speed: 42,
  attributes: { motion: true },
};

test('delayed historical fixes never move an existing live marker backwards', () => {
  const delayed = {
    ...freshPosition,
    latitude: 35.1,
    longitude: 48.1,
    device_time: '2026-12-12T10:00:00Z',
    last_seen: '2026-12-24T10:01:00Z',
    connection_status: 'online',
    status: 'unknown',
    gps_fix_status: 'stale',
    fix_age_seconds: 12 * 24 * 60 * 60,
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [delayed]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.device_time, freshPosition.device_time);
  assert.equal(merged.position_is_current, true);
  assert.equal(merged.connection_status, 'online');
  assert.equal(merged.last_seen, delayed.last_seen);
});

test('a newer invalid fix preserves the last usable coordinate and marks GPS invalid', () => {
  const invalid = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: false,
    gps_fix_status: 'invalid',
    device_time: '2026-12-24T10:01:00Z',
    status: 'unknown',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [invalid]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.has_position, true);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'invalid');
  assert.equal(merged.status, 'unknown');
  assert.equal(merged.device_time, invalid.device_time);
});

test('a newer valid GPS fix advances the marker', () => {
  const newer = {
    ...freshPosition,
    latitude: 36.2,
    longitude: 49.3,
    device_time: '2026-12-24T10:01:00Z',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [newer]);

  assert.equal(merged.latitude, newer.latitude);
  assert.equal(merged.longitude, newer.longitude);
  assert.equal(merged.device_time, newer.device_time);
});

test('an older response marks the retained fix stale once its age crosses the freshness window', () => {
  const previous = {
    ...freshPosition,
    device_time: '2026-12-24T09:55:00Z',
    fix_age_seconds: 0,
  };
  const older = {
    ...freshPosition,
    device_time: '2026-12-24T09:50:00Z',
    fix_age_seconds: 601,
    gps_fix_status: 'stale',
    position_is_current: false,
    status: 'unknown',
  };

  const [merged] = mergeLiveMapPositions([previous], [older]);

  assert.equal(merged.latitude, previous.latitude);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'stale');
  assert.equal(merged.status, 'unknown');
});

test('a delayed response cannot make a newer invalid fix current again', () => {
  const invalid = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: false,
    gps_fix_status: 'invalid',
    device_time: '2026-12-24T10:01:00Z',
    fix_age_seconds: 60,
    status: 'unknown',
  };
  const older = {
    ...freshPosition,
    latitude: 36.05,
    longitude: 49.15,
    device_time: '2026-12-24T10:00:30Z',
    fix_age_seconds: 90,
    status: 'moving',
  };

  const [afterInvalid] = mergeLiveMapPositions([freshPosition], [invalid]);
  const [merged] = mergeLiveMapPositions([afterInvalid], [older]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.device_time, invalid.device_time);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'invalid');
  assert.equal(merged.status, 'unknown');
  assert.equal(merged.speed, freshPosition.speed);
});

function encodePolyline6(points) {
  let previousLatitude = 0;
  let previousLongitude = 0;
  let encoded = '';
  const encodeValue = (value) => {
    let shifted = value < 0 ? ~(value << 1) : (value << 1);
    while (shifted >= 0x20) {
      encoded += String.fromCharCode((0x20 | (shifted & 0x1f)) + 63);
      shifted >>= 5;
    }
    encoded += String.fromCharCode(shifted + 63);
  };
  points.forEach(([latitude, longitude]) => {
    const scaledLatitude = Math.round(latitude * 1e6);
    const scaledLongitude = Math.round(longitude * 1e6);
    encodeValue(scaledLatitude - previousLatitude);
    encodeValue(scaledLongitude - previousLongitude);
    previousLatitude = scaledLatitude;
    previousLongitude = scaledLongitude;
  });
  return encoded;
}

test('Valhalla polyline6 geometry decodes to latitude-longitude coordinates', () => {
  const expected = [[35.7, 51.4], [35.701, 51.402], [35.702, 51.403]];
  const encoded = encodePolyline6(expected);
  const decoded = decodeValhallaPolyline(encoded);
  assert.equal(decoded.length, expected.length);
  decoded.forEach((point, index) => {
    assert.ok(Math.abs(point[0] - expected[index][0]) < 0.000001);
    assert.ok(Math.abs(point[1] - expected[index][1]) < 0.000001);
  });
});

test('marker interpolation follows the supplied road shape instead of a straight chord', () => {
  const path = [[35.7, 51.4], [35.7005, 51.401], [35.701, 51.402]];
  const halfway = interpolateAlongPath(path[0], path[2], path, 0.5);
  assert.ok(Math.abs(halfway[0] - path[1][0]) < 0.00001);
  assert.ok(Math.abs(halfway[1] - path[1][1]) < 0.00001);
});



test('followed marker animation spans the GPS update gap instead of stopping at the poll interval', () => {
  assert.equal(getLiveMapAnimationDuration(5, true), 15000);
  assert.equal(getLiveMapAnimationDuration(10, true), 15000);
  assert.equal(getLiveMapAnimationDuration(20, true), 20000);
});

test('unfollowed marker animation retains the configured refresh cadence', () => {
  assert.equal(getLiveMapAnimationDuration(5, false), 5000);
  assert.equal(getLiveMapAnimationDuration(10, false), 10000);
});


test('repeated identical GPS targets do not restart an in-flight Leaflet marker animation', () => {
  const originalRequest = globalThis.requestAnimationFrame;
  const originalCancel = globalThis.cancelAnimationFrame;
  let scheduled = 0;
  globalThis.requestAnimationFrame = () => { scheduled += 1; return scheduled; };
  globalThis.cancelAnimationFrame = () => {};
  try {
    let current = { lat: 35.7, lng: 51.4 };
    const marker = {
      getLatLng: () => current,
      setLatLng: ([lat, lng]) => { current = { lat, lng }; },
    };
    const target = [35.701, 51.402];
    const options = { routeCoordinates: [[35.7, 51.4], [35.7005, 51.401], target] };
    animateLeafletMarker(marker, target, 15000, options);
    animateLeafletMarker(marker, target, 15000, options);
    assert.equal(scheduled, 1);
  } finally {
    if (originalRequest === undefined) delete globalThis.requestAnimationFrame;
    else globalThis.requestAnimationFrame = originalRequest;
    if (originalCancel === undefined) delete globalThis.cancelAnimationFrame;
    else globalThis.cancelAnimationFrame = originalCancel;
  }
});
