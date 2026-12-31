import assert from 'node:assert/strict';
import test from 'node:test';

import { getLiveMapAnimationDuration, mergeLiveMapPositions } from './liveMapPositions.js';
import { animateLeafletMarker, decodeValhallaPolyline, getFollowedMarkerTransition, getRouteCoordinatesForPosition, interpolateAlongPath } from '../../../sana-map/src/markerAnimation.js';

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

test('a pending delayed point keeps the marker fixed while exposing the latest GPS state', () => {
  const previous = {
    ...freshPosition,
    position_is_matched: true,
    gps_update_status: 'receiving',
    playout_pending: false,
    display_delay_seconds: 12,
  };
  const pending = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: true,
    gps_fix_status: 'current',
    gps_update_status: 'receiving',
    playout_pending: true,
    display_delay_seconds: 12,
    device_time: null,
    last_seen: '2026-12-24T10:00:05Z',
    status: 'moving',
  };

  const [merged] = mergeLiveMapPositions([previous], [pending]);

  assert.equal(merged.latitude, previous.latitude);
  assert.equal(merged.longitude, previous.longitude);
  assert.equal(merged.device_time, previous.device_time);
  assert.equal(merged.position_is_matched, true);
  assert.equal(merged.has_position, true);
  assert.equal(merged.position_is_current, true);
  assert.equal(merged.gps_update_status, 'receiving');
  assert.equal(merged.playout_pending, true);
  assert.equal(merged.last_seen, pending.last_seen);
  assert.equal(merged.status, 'moving');
});

test('a missing Traccar position keeps the last marker and reports that no new fix arrived', () => {
  const missing = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: false,
    gps_fix_status: 'missing',
    gps_update_status: 'missing',
    playout_pending: false,
    device_time: null,
    last_seen: null,
    status: 'unknown',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [missing]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.has_position, true);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_update_status, 'missing');
  assert.equal(merged.status, 'unknown');
});

test('a late road match corrects the same delayed GPS fix with a short transition', () => {
  const raw = {
    ...freshPosition,
    position_is_matched: false,
    device_time: '2026-12-24T10:00:00Z',
  };
  const matched = {
    ...raw,
    latitude: 36.1001,
    longitude: 49.2001,
    position_is_matched: true,
    matched_at: '2026-12-24T10:00:15Z',
  };

  const [merged] = mergeLiveMapPositions([raw], [matched]);

  assert.equal(merged.position_is_matched, true);
  assert.equal(merged.latitude, matched.latitude);
  assert.equal(merged.longitude, matched.longitude);
  assert.equal(merged.animation_duration_ms, 1200);
});

test('a newer valid GPS fix advances the marker and uses the real fix-time gap', () => {
  const newer = {
    ...freshPosition,
    latitude: 36.2,
    longitude: 49.3,
    device_time: '2026-12-24T10:00:10Z',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [newer]);

  assert.equal(merged.latitude, newer.latitude);
  assert.equal(merged.longitude, newer.longitude);
  assert.equal(merged.device_time, newer.device_time);
  assert.equal(merged.animation_duration_ms, 10000);
});

test('long GPS gaps are capped to keep marker retargeting responsive', () => {
  const newer = {
    ...freshPosition,
    latitude: 36.2,
    longitude: 49.3,
    device_time: '2026-12-24T10:02:00Z',
  };
  const [merged] = mergeLiveMapPositions([freshPosition], [newer]);
  assert.equal(merged.animation_duration_ms, 30000);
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


test('report marker selects the road segment nearest its current target', () => {
  const oldSegment = {
    device_id: 33,
    coordinates: [[35.7, 51.4], [35.701, 51.401]],
  };
  const currentSegment = {
    device_id: 33,
    coordinates: [[35.8, 51.5], [35.801, 51.501], [35.802, 51.502]],
  };
  const selected = getRouteCoordinatesForPosition(
    [oldSegment, currentSegment],
    { device_id: 33, latitude: 35.8015, longitude: 51.5015 },
  );
  assert.equal(selected, currentSegment.coordinates);
});

test('route selection ignores segments belonging to another device', () => {
  const selected = getRouteCoordinatesForPosition(
    [{ device_id: 44, coordinates: [[35.7, 51.4], [35.701, 51.401]] }],
    { device_id: 33, latitude: 35.7005, longitude: 51.4005 },
  );
  assert.equal(selected, null);
});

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

test('followed marker uses the road only when both fixes fit the current road shape', () => {
  const path = [[35.7, 51.4], [35.701, 51.402], [35.702, 51.404]];
  assert.deepEqual(
    getFollowedMarkerTransition([35.7001, 51.4002], [35.7019, 51.4038], path, 10000),
    { mode: 'road', duration: 10000 },
  );
});

test('a small route mismatch uses a brief bounded transition without a road path', () => {
  const path = [[35.7, 51.4], [35.701, 51.402]];
  const plan = getFollowedMarkerTransition([35.7, 51.4], [35.7005, 51.4], path, 15000);
  assert.equal(plan.mode, 'short');
  assert.equal(plan.duration, 1200);
});

test('a large route mismatch snaps instead of animating along a long straight chord', () => {
  const path = [[35.7, 51.4], [35.701, 51.402]];
  assert.deepEqual(
    getFollowedMarkerTransition([35.7, 51.4], [35.704, 51.408], path, 15000),
    { mode: 'snap', duration: 0 },
  );
});

test('a missing route allows only a short correction and snaps larger GPS gaps', () => {
  assert.equal(getFollowedMarkerTransition([35.7, 51.4], [35.7005, 51.4005], null, 5000).mode, 'short');
  assert.equal(getFollowedMarkerTransition([35.7, 51.4], [35.704, 51.408], null, 5000).mode, 'snap');
});

test('marker interpolation follows the supplied road shape instead of a straight chord', () => {
  const path = [[35.7, 51.4], [35.7005, 51.401], [35.701, 51.402]];
  const halfway = interpolateAlongPath(path[0], path[2], path, 0.5);
  assert.ok(Math.abs(halfway[0] - path[1][0]) < 0.00001);
  assert.ok(Math.abs(halfway[1] - path[1][1]) < 0.00001);
});

test('marker keeps moving when both endpoints project to the same nearest road vertex', () => {
  const path = [[35.7, 51.4], [35.701, 51.402], [35.702, 51.404]];
  const from = [35.70045, 51.4009];
  const to = [35.70155, 51.4031];
  const halfway = interpolateAlongPath(from, to, path, 0.5);

  assert.ok(Math.abs(halfway[0] - path[1][0]) < 0.00002);
  assert.ok(Math.abs(halfway[1] - path[1][1]) < 0.00002);
});

test('marker interpolates between two points projected onto the same road segment', () => {
  const path = [[35.7, 51.4], [35.702, 51.404], [35.704, 51.408]];
  const from = [35.7005, 51.401];
  const to = [35.7015, 51.403];
  const halfway = interpolateAlongPath(from, to, path, 0.5);

  assert.ok(Math.abs(halfway[0] - 35.701) < 0.00002);
  assert.ok(Math.abs(halfway[1] - 51.402) < 0.00002);
});



test('followed marker animation uses the polling cadence as its fallback duration', () => {
  assert.equal(getLiveMapAnimationDuration(5, true), 5000);
  assert.equal(getLiveMapAnimationDuration(10, true), 10000);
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
